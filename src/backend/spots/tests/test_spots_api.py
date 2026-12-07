"""Contract tests for the study-spot routes.

The published contract in ``docs/source/api.md`` is what the frontend, the
importer, and any future search index agree on, so these tests assert the shape
of the response and not just its contents. They are the check that the move from
FastAPI to Django did not quietly change the API.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.urls import reverse

from spots.models import StudySpot

#: A small dataset chosen to exercise every filter, including the awkward values
#: real NYC Open Data contains: accented names, SQL wildcard characters, and a
#: spot whose neighborhood the source never supplied.
RECORDS: list[dict[str, Any]] = [
    {
        "id": "facdb:bobst",
        "name": "Bobst Library",
        "category": "academic_library",
        "no_purchase_needed": True,
        "address": "70 Washington Square S, New York, NY 10012",
        "neighborhood": "Greenwich Village",
        "borough": "Manhattan",
        "latitude": 40.7295,
        "longitude": -73.9973,
        "university": "New York University",
    },
    {
        "id": "facdb:butler",
        "name": "Butler Library",
        "category": "academic_library",
        "no_purchase_needed": True,
        "address": "535 West 114 Street, New York, NY 10027",
        "neighborhood": "Morningside Heights",
        "borough": "Manhattan",
        "latitude": 40.8063,
        "longitude": -73.9634,
        "university": "Columbia University",
    },
    {
        "id": "facdb:allerton",
        "name": "Allerton Library",
        "category": "public_library",
        "no_purchase_needed": True,
        "address": "2740 Barnes Avenue",
        "neighborhood": None,
        "borough": "Bronx",
        "latitude": 40.8668,
        "longitude": -73.8632,
        "university": None,
    },
    {
        "id": "dohmh:grumpy",
        "name": "Café Grumpy",
        "category": "cafe",
        "no_purchase_needed": False,
        "address": "224 West 20 Street, New York, NY 10011",
        "neighborhood": "Chelsea-Hudson Yards",
        "borough": "Manhattan",
        "latitude": 40.7442,
        "longitude": -74.0,
        "university": None,
        # An OpenStreetMap contributor recorded somewhere to sit inside.
        "indoor_seating": True,
        "venue_wifi": True,
        "opening_hours": "Mo-Fr 07:00-19:00; Sa-Su 08:00-18:00",
    },
    {
        "id": "dohmh:hundred",
        "name": "100% Coffee",
        "category": "cafe",
        "no_purchase_needed": False,
        "address": "1 Manhattan Avenue, Brooklyn, NY 11222",
        "neighborhood": "Greenpoint",
        "borough": "Brooklyn",
        "latitude": 40.7304,
        "longitude": -73.9543,
        "university": None,
        # And one recorded that there is nowhere, which is a different answer
        # from the three records above, where nobody has said.
        "indoor_seating": False,
        "venue_wifi": False,
        "opening_hours": None,
    },
]

#: What the API publishes, which is one field more than ``data/spots.json``
#: stores: `no_purchase_needed` is derived from the category rather than held in
#: a column, so the snapshot keeps what the city supplied and the contract says
#: what follows from it.
CONTRACT_FIELDS = {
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
}


@pytest.fixture
def spots(db: None) -> list[StudySpot]:
    """The fixture dataset, written through the model."""
    return StudySpot.objects.bulk_create(StudySpot(**record) for record in RECORDS)


class TestLiveness:
    def test_reports_ok(self, client: Any) -> None:
        response = client.get("/health/live")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_does_not_touch_the_database(self, client: Any) -> None:
        # No `db` fixture, so any query would fail. Liveness answers whether the
        # process is alive, which a database cannot make false.
        assert client.get("/health/live").status_code == 200


class TestListEnvelope:
    def test_returns_the_published_envelope(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots").json()
        assert set(body) == {"items", "pagination"}
        assert set(body["pagination"]) == {"limit", "offset", "count", "total", "has_more"}

    def test_items_carry_exactly_the_contract_fields(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots").json()
        assert set(body["items"][0]) == CONTRACT_FIELDS

    def test_defaults_to_twenty_per_page(self, client: Any, spots: list[StudySpot]) -> None:
        pagination = client.get("/spots").json()["pagination"]
        assert pagination["limit"] == 20
        assert pagination["offset"] == 0
        assert pagination["total"] == len(RECORDS)
        assert pagination["has_more"] is False

    def test_reports_the_total_beyond_the_page(self, client: Any, spots: list[StudySpot]) -> None:
        pagination = client.get("/spots?limit=2").json()["pagination"]
        assert pagination["count"] == 2
        assert pagination["total"] == len(RECORDS)
        assert pagination["has_more"] is True

    def test_offset_moves_the_window(self, client: Any, spots: list[StudySpot]) -> None:
        first = client.get("/spots?limit=2").json()["items"]
        second = client.get("/spots?limit=2&offset=2").json()["items"]
        assert {spot["id"] for spot in first}.isdisjoint({spot["id"] for spot in second})

    def test_the_order_is_stable_across_requests(self, client: Any, spots: list[StudySpot]) -> None:
        # Deliberately not compared against Python's sorted(): that is codepoint
        # order, while Postgres orders by the database collation, and the two
        # disagree about punctuation and digits. What the contract promises is
        # that the order does not move, not what the order is.
        first = [spot["id"] for spot in client.get("/spots?limit=100").json()["items"]]
        second = [spot["id"] for spot in client.get("/spots?limit=100").json()["items"]]
        assert first == second

    def test_paging_covers_every_row_exactly_once(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # The property that matters, and the reason the ordering carries the
        # primary key as a tiebreaker: no row is repeated across pages and none
        # is skipped.
        seen: list[str] = []
        for offset in range(0, len(RECORDS) + 2, 2):
            page = client.get(f"/spots?limit=2&offset={offset}").json()["items"]
            seen.extend(spot["id"] for spot in page)

        assert sorted(seen) == sorted(record["id"] for record in RECORDS)
        assert len(seen) == len(set(seen))


class TestFilters:
    def test_filters_by_name_substring(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots?name=library").json()
        assert body["pagination"]["total"] == 3

    def test_name_filter_is_case_insensitive(self, client: Any, spots: list[StudySpot]) -> None:
        assert client.get("/spots?name=LIBRARY").json()["pagination"]["total"] == 3

    def test_name_filter_matches_accented_characters(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots?name=café").json()
        assert [spot["id"] for spot in body["items"]] == ["dohmh:grumpy"]

    @pytest.mark.parametrize("query", ["%", "_", "100%"])
    def test_like_wildcards_are_matched_literally(
        self, client: Any, spots: list[StudySpot], query: str
    ) -> None:
        # Django escapes LIKE metacharacters in an icontains value, so "%" is a
        # search for a percent sign rather than for everything.
        body = client.get(f"/spots?name={query}").json()
        expected = [record["id"] for record in RECORDS if query in record["name"]]
        assert sorted(spot["id"] for spot in body["items"]) == sorted(expected)

    def test_filters_by_neighborhood(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots?neighborhood=greenpoint").json()
        assert [spot["id"] for spot in body["items"]] == ["dohmh:hundred"]

    def test_filters_by_borough(self, client: Any, spots: list[StudySpot]) -> None:
        assert client.get("/spots?borough=Bronx").json()["pagination"]["total"] == 1

    @pytest.mark.parametrize("borough", ["brooklyn", "BROOKLYN", "  Brooklyn  "])
    def test_borough_ignores_casing_and_spacing(
        self, client: Any, spots: list[StudySpot], borough: str
    ) -> None:
        body = client.get("/spots", {"borough": borough}).json()
        assert [spot["id"] for spot in body["items"]] == ["dohmh:hundred"]

    def test_filters_by_university(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots?university=new york university").json()
        assert [spot["id"] for spot in body["items"]] == ["facdb:bobst"]

    def test_a_university_filter_excludes_records_without_one(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        total = client.get("/spots?university=New York University").json()["pagination"]["total"]
        assert total == 1

    def test_filters_combine(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots?borough=Manhattan&name=library").json()
        assert body["pagination"]["total"] == 2


class TestValidation:
    @pytest.mark.parametrize(
        "query",
        [
            "limit=0",
            "limit=101",
            "limit=abc",
            "offset=-1",
            "offset=100001",
            "offset=99999999999999999999",
            "name=",
            "borough=Yonkers",
        ],
    )
    def test_a_bad_parameter_is_422(self, client: Any, spots: list[StudySpot], query: str) -> None:
        response = client.get(f"/spots?{query}")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"

    def test_the_largest_offset_is_an_empty_page(self, client: Any, spots: list[StudySpot]) -> None:
        response = client.get("/spots?offset=100000")
        assert response.status_code == 200
        assert response.json()["items"] == []

    def test_an_unknown_parameter_is_rejected(self, client: Any, spots: list[StudySpot]) -> None:
        # A misspelled filter that was ignored would return a plausible page of
        # the wrong results.
        response = client.get("/spots?neighbourhood=Greenpoint")
        assert response.status_code == 422
        details = response.json()["error"]["details"]
        assert [detail["field"] for detail in details] == ["query.neighbourhood"]

    def test_errors_use_the_shared_envelope(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots?limit=0").json()
        assert set(body) == {"error"}
        assert set(body["error"]) == {"code", "message", "details"}


class TestDetail:
    def test_fetches_one_spot(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots/facdb:bobst").json()
        assert body["name"] == "Bobst Library"
        assert set(body) == CONTRACT_FIELDS

    def test_an_identifier_keeps_its_dataset_prefix(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # The colon in "facdb:bobst" has to survive URL routing.
        assert client.get("/spots/dohmh:grumpy").json()["id"] == "dohmh:grumpy"

    def test_an_unknown_identifier_is_404(self, client: Any, spots: list[StudySpot]) -> None:
        response = client.get("/spots/facdb:nothing")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


class TestRouting:
    def test_the_routes_reverse_without_a_trailing_slash(self) -> None:
        # The published contract is /spots, and APPEND_SLASH is off, so a
        # trailing slash added here would become a 404 rather than a redirect.
        assert reverse("spot-list") == "/spots"
        assert reverse("spot-detail", kwargs={"spot_id": "facdb:bobst"}) == "/spots/facdb:bobst"


class TestCost:
    """The filter for "can I work here without buying something?".

    Not a column and not a category: it is true of every library and of the
    campus buildings, and false only of cafes, so no single category answers it.
    """

    def test_it_keeps_only_the_places_that_cost_nothing(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots?no_purchase_needed=true").json()
        returned = {spot["id"] for spot in body["items"]}

        assert returned == {"facdb:bobst", "facdb:butler", "facdb:allerton"}
        assert body["pagination"]["total"] == 3

    def test_false_is_a_filter_rather_than_its_absence(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # The cafes, and only the cafes.
        body = client.get("/spots?no_purchase_needed=false").json()
        assert {spot["category"] for spot in body["items"]} == {"cafe"}

    def test_omitting_it_narrows_nothing(self, client: Any, spots: list[StudySpot]) -> None:
        assert client.get("/spots").json()["pagination"]["total"] == len(RECORDS)

    def test_it_combines_with_the_other_filters(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots?no_purchase_needed=true&borough=Bronx").json()
        assert [spot["id"] for spot in body["items"]] == ["facdb:allerton"]

    def test_it_applies_to_the_search_endpoint_too(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # Filters narrow the candidates before ranking on both endpoints.
        body = client.get("/spots/search?q=library&no_purchase_needed=false").json()
        assert body["pagination"]["total"] == 0

    def test_a_category_outside_the_list_is_not_claimed_free(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # The set is an allowlist so that a category added upstream is not
        # silently published as costing nothing.
        StudySpot.objects.create(
            id="facdb:newkind",
            name="Something Upstream Added",
            category="coworking_space",
            address=None,
            neighborhood=None,
            borough="Manhattan",
            latitude=40.75,
            longitude=-73.99,
            university=None,
        )

        free = client.get("/spots?no_purchase_needed=true").json()
        assert "facdb:newkind" not in {spot["id"] for spot in free["items"]}


#: Campuses whose names contain one another, which is the case a plain
#: substring match gets wrong. Both are real values from the snapshot.
CAMPUS_RECORDS: list[dict[str, Any]] = [
    {
        "id": "campus:nyu",
        "name": "A Place At NYU",
        "category": "university_building",
        "borough": "Manhattan",
        "latitude": 40.7295,
        "longitude": -73.9973,
        "university": "New York University",
    },
    {
        "id": "campus:liu",
        "name": "A Place At LIU",
        "category": "cafe",
        "borough": "Brooklyn",
        "latitude": 40.6917,
        "longitude": -73.9822,
        "university": "LIU-New York University Campus",
    },
    {
        "id": "campus:none",
        "name": "A Place Near Nothing",
        "category": "cafe",
        "borough": "Queens",
        "latitude": 40.7282,
        "longitude": -73.7949,
        "university": None,
    },
]


class TestTheCampusFilter:
    """The one filter a reader types instead of picking.

    Exact matching alone answered a half-typed campus with zero results, which
    reads as "there are none" rather than "keep typing".
    """

    @pytest.fixture
    def campuses(self, db: None) -> list[StudySpot]:
        return StudySpot.objects.bulk_create(StudySpot(**record) for record in CAMPUS_RECORDS)

    def ids(self, client: Any, value: str) -> list[str]:
        body = client.get("/spots", {"university": value}).json()
        return sorted(spot["id"] for spot in body["items"])

    def test_a_whole_name_means_that_campus_alone(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        # The case a plain `icontains` gets wrong: "New York University" is a
        # substring of "LIU-New York University Campus", so a reader who picked
        # the first from the list would have been given both.
        assert self.ids(client, "New York University") == ["campus:nyu"]

    def test_a_whole_name_is_still_case_insensitive(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        assert self.ids(client, "new york university") == ["campus:nyu"]

    def test_a_partial_name_narrows_instead_of_returning_nothing(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        # Previously zero, which is indistinguishable from having no data.
        assert self.ids(client, "New York") == ["campus:liu", "campus:nyu"]

    def test_a_fragment_of_one_name_finds_only_it(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        assert self.ids(client, "LIU") == ["campus:liu"]

    def test_an_initialism_finds_what_it_stands_for(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        # "NYU" is a substring of nothing, so only the expansion reaches it.
        assert self.ids(client, "NYU") == ["campus:nyu"]

    def test_a_campus_nobody_has_still_matches_nothing(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        assert self.ids(client, "Hogwarts") == []

    def test_rows_without_a_campus_are_never_included(
        self, client: Any, campuses: list[StudySpot]
    ) -> None:
        # Documented behaviour: filtering on the column excludes NULLs.
        assert "campus:none" not in self.ids(client, "New York")


class TestIndoorSeatingFilter:
    """A filter over a column with three states rather than two.

    Which makes it behave differently from the two boolean filters beside it,
    and the difference is the whole of what these tests hold. `?free_public_wifi
    =false` means "no city hotspot nearby", which is most of the snapshot.
    `?indoor_seating=false` means "somebody recorded that there is nowhere to
    sit inside" -- 13 spots citywide -- and *not* "not known to have indoor
    seating", which would be thousands and would claim something about every
    one of them.

    So both values exclude the unrecorded majority. An equality test is what
    gets this right for free: SQL does not satisfy `= TRUE` or `= FALSE` for
    NULL.
    """

    def test_true_returns_only_the_spots_recorded_as_having_it(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots", {"indoor_seating": "true"}).json()

        assert [item["id"] for item in body["items"]] == ["dohmh:grumpy"]

    def test_false_returns_only_the_spots_recorded_as_lacking_it(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots", {"indoor_seating": "false"}).json()

        assert [item["id"] for item in body["items"]] == ["dohmh:hundred"]

    def test_false_does_not_return_the_spots_nobody_has_recorded(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # The mistake this filter is written to avoid. Three of the five records
        # have no recorded answer, and a `false` that swept them in would be
        # asserting something about every library in the city.
        body = client.get("/spots", {"indoor_seating": "false"}).json()

        assert body["pagination"]["total"] == 1

    def test_omitting_it_narrows_nothing(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots").json()

        assert body["pagination"]["total"] == len(RECORDS)

    def test_it_combines_with_the_other_filters(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots", {"indoor_seating": "true", "borough": "Brooklyn"}).json()

        # Café Grumpy is the only spot with a recorded yes and it is in
        # Manhattan, so the two filters together match nothing.
        assert body["items"] == []

    def test_the_search_endpoint_takes_it_too(self, client: Any, spots: list[StudySpot]) -> None:
        # All three endpoints have to accept the same filters, or a search
        # silently widens when a filter the listing honours is dropped.
        body = client.get("/spots/search", {"q": "coffee", "indoor_seating": "false"}).json()

        assert [item["id"] for item in body["items"]] == ["dohmh:hundred"]

    def test_the_facet_counts_the_recorded_yes_rather_than_the_not_no(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots/facets").json()

        # One of five, not four of five. The number tells a reader whether the
        # checkbox is worth ticking, so padding it with the unrecorded majority
        # would make it a guess.
        assert body["indoor_seating"] == 1

    def test_the_facet_narrows_under_the_other_filters(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        body = client.get("/spots/facets", {"borough": "Brooklyn"}).json()

        assert body["indoor_seating"] == 0

    def test_a_value_that_is_not_a_boolean_is_rejected(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # 422 rather than 400: this API answers a well-formed request carrying
        # an unusable value with Unprocessable Entity, which every other filter
        # test here relies on too.
        assert client.get("/spots", {"indoor_seating": "sometimes"}).status_code == 422


#: Bobst Library's own coordinates, so the nearest spot is at distance zero.
BOBST = {"near_lat": "40.7295", "near_lng": "-73.9973"}


class TestNearMe:
    """``GET /spots?near_lat=&near_lng=`` -- nearest first, with a distance.

    The expected metres come from an independent haversine on a 6,371 km
    sphere, worked out once outside the API, rather than from the expression
    under test.
    """

    def test_orders_nearest_first(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots", BOBST).json()

        assert [item["id"] for item in body["items"]] == [
            "facdb:bobst",
            "dohmh:grumpy",
            "dohmh:hundred",
            "facdb:butler",
            "facdb:allerton",
        ]

    def test_each_item_carries_its_distance_in_whole_metres(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        items = client.get("/spots", BOBST).json()["items"]
        distances = {item["id"]: item["distance_metres"] for item in items}

        assert distances["facdb:bobst"] == 0
        # Bobst to Butler is 9,004 m by the reference calculation. A metre of
        # slack, because the database and Python may round the last digit
        # differently.
        assert abs(distances["facdb:butler"] - 9004) <= 1
        assert all(isinstance(distance, int) for distance in distances.values())

    def test_items_are_the_contract_plus_the_distance(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        item = client.get("/spots", BOBST).json()["items"][0]

        assert set(item) == CONTRACT_FIELDS | {"distance_metres"}

    def test_without_a_point_the_items_have_no_distance(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # The field exists only when it means something, so callers that never
        # ask for it see the contract unchanged.
        items = client.get("/spots").json()["items"]

        assert all("distance_metres" not in item for item in items)

    def test_combines_with_the_filters(self, client: Any, spots: list[StudySpot]) -> None:
        body = client.get("/spots", {**BOBST, "no_purchase_needed": "true"}).json()

        assert [item["id"] for item in body["items"]] == [
            "facdb:bobst",
            "facdb:butler",
            "facdb:allerton",
        ]
        assert body["pagination"]["total"] == 3

    def test_paging_follows_the_distance_order(self, client: Any, spots: list[StudySpot]) -> None:
        everything = [item["id"] for item in client.get("/spots", BOBST).json()["items"]]

        paged: list[str] = []
        for offset in range(0, len(RECORDS), 2):
            page = client.get("/spots", {**BOBST, "limit": 2, "offset": offset}).json()
            paged.extend(item["id"] for item in page["items"])

        assert paged == everything

    def test_zero_is_a_coordinate_rather_than_its_absence(self, client: Any, db: None) -> None:
        # Null Island, where both coordinates are 0. Read as "not supplied", 0
        # would fall back to alphabetical order, where "A Place..." comes first.
        StudySpot.objects.create(
            id="test:null-island",
            name="Zero Zero",
            category="cafe",
            borough="Manhattan",
            latitude=0.0,
            longitude=0.0,
        )
        StudySpot.objects.create(
            id="test:elsewhere",
            name="A Place Elsewhere",
            category="cafe",
            borough="Manhattan",
            latitude=40.75,
            longitude=-73.99,
        )

        items = client.get("/spots", {"near_lat": "0", "near_lng": "0"}).json()["items"]

        assert [item["id"] for item in items] == ["test:null-island", "test:elsewhere"]
        assert items[0]["distance_metres"] == 0

    def test_the_antipode_does_not_fail(self, client: Any, spots: list[StudySpot]) -> None:
        # The far side of the world from Bobst, where rounding can push the
        # haversine term just past 1 and asin() would raise.
        response = client.get("/spots", {"near_lat": "-40.7295", "near_lng": "106.0027"})

        assert response.status_code == 200
        items = response.json()["items"]
        assert items[-1]["id"] == "facdb:bobst"
        assert abs(items[-1]["distance_metres"] - 20_015_087) <= 1

    @pytest.mark.parametrize(
        ("query", "field"),
        [
            # 0 alone has to count as supplied, or half a point would pass.
            ({"near_lat": "0"}, "query.near_lng"),
            ({"near_lng": "0"}, "query.near_lat"),
            ({"near_lat": "40.7295"}, "query.near_lng"),
        ],
    )
    def test_half_a_point_is_rejected(
        self, client: Any, spots: list[StudySpot], query: dict[str, str], field: str
    ) -> None:
        response = client.get("/spots", query)

        assert response.status_code == 422
        details = response.json()["error"]["details"]
        assert [detail["field"] for detail in details] == [field]

    @pytest.mark.parametrize(
        "query",
        [
            {"near_lat": "90.1", "near_lng": "0"},
            {"near_lat": "-90.1", "near_lng": "0"},
            {"near_lat": "0", "near_lng": "180.1"},
            {"near_lat": "0", "near_lng": "-180.1"},
            {"near_lat": "nan", "near_lng": "0"},
            {"near_lat": "0", "near_lng": "inf"},
            {"near_lat": "north", "near_lng": "0"},
            {"near_lat": "", "near_lng": "0"},
        ],
    )
    def test_a_point_off_the_globe_is_rejected(
        self, client: Any, spots: list[StudySpot], query: dict[str, str]
    ) -> None:
        response = client.get("/spots", query)

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"

    @pytest.mark.parametrize(
        "query", [{"near_lat": "90", "near_lng": "180"}, {"near_lat": "-90", "near_lng": "-180"}]
    )
    def test_the_edges_of_the_globe_are_accepted(
        self, client: Any, spots: list[StudySpot], query: dict[str, str]
    ) -> None:
        assert client.get("/spots", query).status_code == 200


class TestNearNeighborhood:
    """``GET /spots?near_neighborhood=`` -- nearest first from a neighborhood's centre.

    The centre is the mean position of the neighborhood's spots, and it only
    sets the order: nothing outside the neighborhood is dropped.
    """

    def ids(self, client: Any, query: dict[str, str]) -> list[str]:
        return [item["id"] for item in client.get("/spots", query).json()["items"]]

    def test_the_centre_is_the_mean_of_the_neighborhood_s_spots(
        self, client: Any, db: None
    ) -> None:
        # Two spots in the neighborhood, and a third outside it placed exactly
        # at their midpoint. Only a centre computed as the mean puts that third
        # spot at distance zero.
        StudySpot.objects.bulk_create(
            [
                StudySpot(
                    id="test:west",
                    name="West",
                    category="cafe",
                    neighborhood="Test Hood",
                    borough="Manhattan",
                    latitude=40.70,
                    longitude=-74.00,
                ),
                StudySpot(
                    id="test:east",
                    name="East",
                    category="cafe",
                    neighborhood="Test Hood",
                    borough="Manhattan",
                    latitude=40.72,
                    longitude=-73.98,
                ),
                StudySpot(
                    id="test:middle",
                    name="Middle",
                    category="cafe",
                    neighborhood="Elsewhere",
                    borough="Manhattan",
                    latitude=40.71,
                    longitude=-73.99,
                ),
            ]
        )

        items = client.get("/spots", {"near_neighborhood": "Test Hood"}).json()["items"]

        assert items[0]["id"] == "test:middle"
        assert items[0]["distance_metres"] == 0

    def test_spots_in_other_neighborhoods_are_kept_and_ranked_after(
        self, client: Any, spots: list[StudySpot]
    ) -> None:
        # Greenwich Village holds Bobst alone, so its centre is Bobst and the
        # order matches ordering from Bobst's own coordinates.
        body = client.get("/spots", {"near_neighborhood": "Greenwich Village"}).json()

        assert body["pagination"]["total"] == len(RECORDS)
        assert [item["id"] for item in body["items"]] == self.ids(client, BOBST)
        assert body["items"][0]["neighborhood"] == "Greenwich Village"
        assert {item["neighborhood"] for item in body["items"][1:]} >= {
            "Chelsea-Hudson Yards",
            "Greenpoint",
            "Morningside Heights",
        }

    def test_items_carry_the_distance(self, client: Any, spots: list[StudySpot]) -> None:
        item = client.get("/spots", {"near_neighborhood": "Greenwich Village"}).json()["items"][0]

        assert set(item) == CONTRACT_FIELDS | {"distance_metres"}
        assert item["distance_metres"] == 0

    @pytest.mark.parametrize(
        "name", ["greenwich village", "GREENWICH VILLAGE", "  Greenwich Village  "]
    )
    def test_the_name_is_matched_like_the_neighborhood_filter(
        self, client: Any, spots: list[StudySpot], name: str
    ) -> None:
        assert self.ids(client, {"near_neighborhood": name}) == self.ids(client, BOBST)

    def test_the_centre_ignores_the_filters(self, client: Any, spots: list[StudySpot]) -> None:
        # Filtering out Bobst, the only spot in Greenwich Village, still orders
        # from Greenwich Village: the centre is a place, not a result.
        query = {"near_neighborhood": "Greenwich Village", "no_purchase_needed": "false"}

        assert self.ids(client, query) == ["dohmh:grumpy", "dohmh:hundred"]

    @pytest.mark.parametrize("name", ["Atlantis", "Greenwich"])
    def test_a_neighborhood_with_no_spots_is_rejected(
        self, client: Any, spots: list[StudySpot], name: str
    ) -> None:
        # "Greenwich" is a substring of a real name, and still not a match: the
        # rule is exact, as it is for the neighborhood filter.
        response = client.get("/spots", {"near_neighborhood": name})

        assert response.status_code == 422
        assert response.json()["error"]["details"] == [
            {
                "field": "query.near_neighborhood",
                "message": f"No study spots are in a neighborhood named {name!r}.",
                "type": "invalid",
            }
        ]

    @pytest.mark.parametrize(
        "point",
        [{"near_lat": "40.7"}, {"near_lng": "-73.9"}, {"near_lat": "0", "near_lng": "0"}],
    )
    def test_it_cannot_be_combined_with_a_point(
        self, client: Any, spots: list[StudySpot], point: dict[str, str]
    ) -> None:
        response = client.get("/spots", {"near_neighborhood": "Greenwich Village", **point})

        assert response.status_code == 422
        assert response.json()["error"]["details"] == [
            {
                "field": "query.near_neighborhood",
                "message": "Supply either near_neighborhood or near_lat and near_lng, not both.",
                "type": "invalid",
            }
        ]

    def test_a_blank_name_is_rejected(self, client: Any, spots: list[StudySpot]) -> None:
        assert client.get("/spots?near_neighborhood=").status_code == 422
