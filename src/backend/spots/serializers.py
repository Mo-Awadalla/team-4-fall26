"""Request and response serializers for the study-spot routes.

These belong to the HTTP layer rather than to ``models.py``: paging and query
validation are the route's concern, while the model is what the API, the loader,
and the search projection all agree on.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.db.models import Avg
from rest_framework import serializers

from .models import (
    DEFAULT_LIMIT,
    LISTING_CATEGORIES,
    MAX_FILTER_LENGTH,
    MAX_LIMIT,
    MAX_OFFSET,
    Borough,
    Review,
    ReviewReply,
    StudySpot,
)


class StudySpotSerializer(serializers.ModelSerializer):
    """The shared study-spot summary.

    The field list is explicit rather than ``__all__``: this response shape is
    the shared contract, and a column added to the model should not silently
    become part of the public API.
    """

    class Meta:
        model = StudySpot
        fields = [
            "id",
            "name",
            "category",
            "address",
            "neighborhood",
            "borough",
            "latitude",
            "longitude",
            "university",
            "operator",
            "free_public_wifi",
            "no_purchase_needed",
            "subway_station",
            "subway_routes",
            "subway_metres",
            "subway_step_free",
            "nearby_spots",
            "outdoor_seating",
            "indoor_seating",
            "venue_wifi",
            "opening_hours",
        ]


class OwnedListingSerializer(StudySpotSerializer):
    class Meta(StudySpotSerializer.Meta):
        fields = [*StudySpotSerializer.Meta.fields, "listing_status"]


class NearbySpotSerializer(StudySpotSerializer):
    """The summary plus how far the spot is from the point the caller gave.

    A separate serializer rather than a nullable field on the summary, so that
    a request without a point gets exactly the contract it always has.
    ``distance_metres`` is straight-line, like ``subway_metres``, and rounded
    to the metre; it reads the annotation ``SpotListView`` adds.
    """

    distance_metres = serializers.IntegerField(read_only=True)

    class Meta(StudySpotSerializer.Meta):
        fields = [*StudySpotSerializer.Meta.fields, "distance_metres"]


@dataclass(frozen=True)
class Coordinates:
    """A validated point on the globe, in decimal degrees."""

    latitude: float
    longitude: float


def neighborhood_centre(name: str) -> Coordinates | None:
    """The mean coordinates of every spot in neighborhood ``name``, or None if it has none.

    Matched the way the ``neighborhood`` filter matches: case-insensitive and
    exact, so "Greenwich" does not stand in for "Greenwich Village".

    A mean of points rather than a geographic centre. It leans towards
    wherever spots cluster, and for a neighborhood split by water it can fall
    in the water. Longitude can be averaged directly because no neighborhood in
    the city straddles the antimeridian.
    """
    centre = (
        StudySpot.objects.public()
        .filter(neighborhood__iexact=name)
        .aggregate(latitude=Avg("latitude"), longitude=Avg("longitude"))
    )
    # Both columns are NOT NULL, so the means are absent together: exactly
    # when no row matched.
    if centre["latitude"] is None or centre["longitude"] is None:
        return None
    return Coordinates(latitude=centre["latitude"], longitude=centre["longitude"])


class BoroughField(serializers.CharField):
    """A borough name in any casing or internal spacing.

    ``?borough=brooklyn`` and ``?borough=  Staten   Island `` both resolve, which
    is the behaviour the published contract describes.
    """

    def to_internal_value(self, data: Any) -> str:
        value = super().to_internal_value(data)
        wanted = " ".join(value.split()).casefold()
        for borough in Borough.values:
            if borough.casefold() == wanted:
                return borough
        raise serializers.ValidationError(
            f"Must be one of the five boroughs: {', '.join(Borough.values)}."
        )


class ListingSerializer(serializers.ModelSerializer):
    """What a business owner may write about their own listing.

    Only facts the owner knows first-hand. The identifier, the owner, and the
    fields the importer derives from city data -- the nearest subway station,
    the nearby-spot count, the city Wi-Fi hotspot and the sidewalk licence --
    are not writable here, and a body that names one is rejected rather than
    quietly ignored.
    """

    borough = BoroughField()
    category = serializers.ChoiceField(
        choices=LISTING_CATEGORIES,
        error_messages={
            "invalid_choice": (
                "Not a category a business listing can use. Allowed: "
                f"{', '.join(LISTING_CATEGORIES)}."
            )
        },
    )

    class Meta:
        model = StudySpot
        fields = [
            "name",
            "category",
            "address",
            "neighborhood",
            "borough",
            "latitude",
            "longitude",
            "no_purchase_needed",
            "indoor_seating",
            "venue_wifi",
            "opening_hours",
        ]
        # These columns are null when there is no value. Allowing "" as well
        # would give "no value" two spellings.
        extra_kwargs = {
            name: {"allow_blank": False} for name in ("address", "neighborhood", "opening_hours")
        }

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        unknown = sorted(set(data) - set(self.fields))
        if unknown:
            raise serializers.ValidationError(
                {name: "This field cannot be set on a listing." for name in unknown}
            )
        return super().to_internal_value(data)


def filter_field(help_text: str) -> serializers.CharField:
    """A trimmed, non-blank, bounded filter value."""
    return serializers.CharField(
        required=False,
        trim_whitespace=True,
        min_length=1,
        max_length=MAX_FILTER_LENGTH,
        help_text=help_text,
    )


def borough_field() -> BoroughField:
    """The borough filter, which every spot endpoint accepts identically."""
    return BoroughField(
        required=False,
        trim_whitespace=True,
        min_length=1,
        max_length=MAX_FILTER_LENGTH,
        help_text="Case-insensitive exact match on one of the five boroughs.",
    )


def cost_field() -> serializers.BooleanField:
    """The no-purchase filter.

    ``false`` is a filter in its own right -- places that do expect a purchase,
    which is every cafe -- rather than the absence of one.
    """
    return serializers.BooleanField(
        required=False,
        allow_null=True,
        default=None,
        help_text=(
            "Restrict to places where sitting down costs nothing, or to those where "
            "it does not. About money rather than entry: a campus building is free "
            "and still wants the university's credentials."
        ),
    )


def wifi_field() -> serializers.BooleanField:
    """The Wi-Fi filter. ``false`` is a filter in its own right, not its absence."""
    return serializers.BooleanField(
        required=False,
        allow_null=True,
        default=None,
        help_text="Restrict to spots with, or without, free public Wi-Fi nearby.",
    )


def indoor_seating_field() -> serializers.BooleanField:
    """The indoor-seating filter, over a field with three states rather than two.

    Which changes what ``false`` means here, compared with the two filters
    above. ``?free_public_wifi=false`` is "places with no city hotspot nearby",
    which is most of the snapshot. ``?indoor_seating=false`` is "places somebody
    has recorded as having nowhere to sit inside", which is 13 spots -- not
    "places not known to have indoor seating", which would be 3,647 and would
    be claiming something about every one of them.

    Both values therefore exclude the unrecorded majority. That is the only
    reading that does not assert what nobody has written down, and it is why
    this filter exists while ``venue_wifi`` and ``opening_hours`` have none.
    """
    return serializers.BooleanField(
        required=False,
        allow_null=True,
        default=None,
        help_text=(
            "Restrict to spots recorded as having somewhere to sit inside, or to those "
            "recorded as having nowhere. Either value excludes the spots nobody has "
            "recorded, which is most of them: this filter narrows to a recorded answer "
            "rather than to the absence of one."
        ),
    )


def limit_field() -> serializers.IntegerField:
    return serializers.IntegerField(
        required=False,
        default=DEFAULT_LIMIT,
        min_value=1,
        max_value=MAX_LIMIT,
        help_text=f"Page size, 1 to {MAX_LIMIT}.",
    )


def offset_field() -> serializers.IntegerField:
    return serializers.IntegerField(
        required=False,
        default=0,
        min_value=0,
        max_value=MAX_OFFSET,
        help_text=f"Rows to skip before this page, 0 to {MAX_OFFSET}.",
    )


class StrictQuerySerializer(serializers.Serializer):
    """A query string in which every parameter must be known and non-empty.

    Shared by all three spot endpoints rather than written out in each: they
    have to agree on this, and three copies of it would be three chances to
    drift apart.
    """

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        """Reject parameters this endpoint does not define, and blank values.

        A misspelled filter that is silently ignored returns a plausible page of
        the wrong results, which is worse than an error. The FastAPI
        implementation forbade extra fields for the same reason.
        """
        unknown = sorted(set(data) - set(self.fields))
        if unknown:
            raise serializers.ValidationError(
                {name: "Unknown query parameter." for name in unknown}
            )

        # ``?name=`` has to be rejected explicitly. A QueryDict is HTML input as
        # far as DRF is concerned, and for an optional field that does not allow
        # blanks, DRF reads an empty value as "not supplied" and drops it. The
        # published contract treats a present-but-empty parameter as a bad
        # request, and silently widening a search because its value was lost is
        # the same failure as ignoring a misspelled one.
        blank = sorted(
            name
            for name in self.fields
            if name in data and isinstance(data[name], str) and not data[name].strip()
        )
        if blank:
            raise serializers.ValidationError(
                {name: "This field may not be blank." for name in blank}
            )

        return super().to_internal_value(data)


class SpotQuerySerializer(StrictQuerySerializer):
    """Query parameters for ``GET /spots``. Unknown parameters are rejected."""

    name = filter_field("Case-insensitive substring match on the spot name.")
    neighborhood = filter_field("Case-insensitive exact match on the neighborhood name.")
    category = filter_field(
        "Case-insensitive exact match on the category. The vocabulary belongs to the "
        "importer rather than to this endpoint, so the values a snapshot actually "
        "contains are what GET /spots/facets reports."
    )
    free_public_wifi = wifi_field()
    no_purchase_needed = cost_field()
    indoor_seating = indoor_seating_field()
    borough = borough_field()
    university = filter_field(
        "Case-insensitive exact match on the institution a spot belongs to. Only "
        "records the importer takes from a curated campus list carry one, so "
        "every other spot is excluded when this filter is used."
    )

    near_lat = serializers.FloatField(
        required=False,
        min_value=-90.0,
        max_value=90.0,
        help_text="Latitude to order by distance from. Requires near_lng.",
    )
    near_lng = serializers.FloatField(
        required=False,
        min_value=-180.0,
        max_value=180.0,
        help_text="Longitude to order by distance from. Requires near_lat.",
    )
    near_neighborhood = filter_field(
        "Order by distance from the mean position of this neighborhood's spots. "
        "Matched like the neighborhood filter, case-insensitive and exact. Only "
        "the order changes: spots in other neighborhoods are still returned. "
        "Cannot be combined with near_lat and near_lng."
    )

    limit = limit_field()
    offset = offset_field()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Replace the near parameters with one ``near`` value.

        ``near`` is a :class:`Coordinates` or None. A neighborhood is resolved
        to its centre here, so the view handles a single kind of point. Every
        unusable combination is rejected rather than ignored, for the same
        reason unknown parameters are: a request that silently fell back to
        alphabetical order would look like it worked.

        Presence is tested with ``is not None`` because 0 is a real latitude and
        a real longitude, and a truthiness test would treat it as absent.
        """
        latitude = attrs.pop("near_lat", None)
        longitude = attrs.pop("near_lng", None)
        neighborhood = attrs.pop("near_neighborhood", None)

        if neighborhood is not None:
            if latitude is not None or longitude is not None:
                raise serializers.ValidationError(
                    {
                        "near_neighborhood": (
                            "Supply either near_neighborhood or near_lat and near_lng, not both."
                        )
                    }
                )
            centre = neighborhood_centre(neighborhood)
            if centre is None:
                raise serializers.ValidationError(
                    {
                        "near_neighborhood": f"No study spots are in a neighborhood named {neighborhood!r}."
                    }
                )
            attrs["near"] = centre
            return attrs

        if latitude is not None and longitude is not None:
            attrs["near"] = Coordinates(latitude=latitude, longitude=longitude)
            return attrs
        if latitude is None and longitude is None:
            attrs["near"] = None
            return attrs

        missing = "near_lng" if longitude is None else "near_lat"
        raise serializers.ValidationError(
            {missing: "near_lat and near_lng must be supplied together."}
        )


class SpotSearchQuerySerializer(StrictQuerySerializer):
    """Query parameters for ``GET /spots/search``. Unknown parameters are rejected."""

    q = serializers.CharField(
        trim_whitespace=True,
        min_length=1,
        max_length=MAX_FILTER_LENGTH,
        help_text="Free text matched against the spot name and neighborhood.",
    )

    # The same filters the listing endpoint takes. They narrow the candidates
    # before ranking, so "library" restricted to the Bronx ranks the Bronx
    # libraries rather than ranking everything and hiding most of it.
    neighborhood = filter_field("Case-insensitive exact match on the neighborhood name.")
    borough = borough_field()
    category = filter_field("Case-insensitive exact match on the category.")
    university = filter_field("Case-insensitive exact match on the campus.")
    free_public_wifi = wifi_field()
    no_purchase_needed = cost_field()
    indoor_seating = indoor_seating_field()

    limit = limit_field()
    offset = offset_field()


class SpotFacetsQuerySerializer(StrictQuerySerializer):
    """Query parameters for ``GET /spots/facets``.

    Every filter either listing endpoint accepts, plus ``q``, all optional. The
    endpoint reports what the filters can be set to *given the request already
    in force*, so it has to be told what that request is. With nothing supplied
    it describes the whole snapshot, which is what an unfiltered page needs.

    There is no ``limit`` or ``offset``: a facet list is as long as the number
    of distinct values, not as long as a page.
    """

    q = serializers.CharField(
        required=False,
        trim_whitespace=True,
        min_length=1,
        max_length=MAX_FILTER_LENGTH,
        help_text="The same free text GET /spots/search ranks by.",
    )

    name = filter_field("Case-insensitive substring match on the spot name.")
    neighborhood = filter_field("Case-insensitive exact match on the neighborhood name.")
    borough = borough_field()
    category = filter_field("Case-insensitive exact match on the category.")
    university = filter_field("Case-insensitive exact match on the campus.")
    free_public_wifi = wifi_field()
    no_purchase_needed = cost_field()
    indoor_seating = indoor_seating_field()


class ReviewWriteSerializer(serializers.ModelSerializer):
    """What a student may write when reviewing a spot.

    Every score is a whole number from 1 to 5 where 5 is best; for ``noise``
    that means very quiet. The spot comes from the URL and the author from the
    caller, so a body naming either -- or any other field -- is rejected rather
    than quietly ignored.
    """

    class Meta:
        model = Review
        fields = ["rating", "noise", "wifi", "seating", "outlets", "body"]

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, Mapping):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError(
                    {name: "This field cannot be set on a review." for name in unknown}
                )
        return super().to_internal_value(data)


class ReviewReplyWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReviewReply
        fields = ["body"]

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, Mapping):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError(
                    {name: "This field cannot be set on a reply." for name in unknown}
                )
        return super().to_internal_value(data)


class ReviewReplySerializer(serializers.ModelSerializer):
    class Meta:
        model = ReviewReply
        fields = ["body", "created_at", "updated_at"]


class ReviewSerializer(serializers.ModelSerializer):
    """A published review.

    The author is identified by username alone, or null when the account has
    none; the account's email address is never part of a review.
    """

    spot = serializers.CharField(source="spot_id", read_only=True)
    author = serializers.SerializerMethodField()
    reply = ReviewReplySerializer(read_only=True, allow_null=True)

    class Meta:
        model = Review
        fields = [
            "id",
            "spot",
            "author",
            "rating",
            "noise",
            "wifi",
            "seating",
            "outlets",
            "body",
            "created_at",
            "updated_at",
            "hidden_at",
            "reply",
        ]

    def get_author(self, review: Review) -> dict[str, str | None]:
        return {"username": review.author.username or None}


class ReviewQuerySerializer(StrictQuerySerializer):
    """Query parameters for ``GET /spots/{id}/reviews``. Unknown parameters are rejected."""

    limit = limit_field()
    offset = offset_field()
