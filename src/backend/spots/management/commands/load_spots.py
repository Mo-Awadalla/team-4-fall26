"""Copy the normalized dataset into the serving database.

``data/spots.json`` is the source of truth for imported spots. Business-owned
listings are independent and are never replaced by a dataset refresh.

.. code-block:: shell

    just load-data

On AWS this runs inside a Lambda function, because the database sits in a
private subnet and nothing outside the VPC can reach it. See
``handler.manage``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from spots.models import Borough, ListingStatus, StudySpot

#: Written into the deployment package by infra/scripts/build-lambda.sh.
BUNDLED_DATASET = Path(settings.BASE_DIR) / "data" / "spots.json"

#: ``src/backend/spots/management/commands/load_spots.py`` -> repository root.
REPOSITORY_DATASET = Path(__file__).resolve().parents[5] / "data" / "spots.json"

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

#: Written in batches so that a 2,000-row snapshot is a handful of statements
#: rather than one statement with 2,000 parameter groups.
BATCH_SIZE = 500


def default_dataset() -> Path:
    """The snapshot to load when none is named.

    Prefers the copy inside the deployment package, because on Lambda the
    repository layout above it does not exist.
    """
    return BUNDLED_DATASET if BUNDLED_DATASET.exists() else REPOSITORY_DATASET


def normalize_borough(value: Any) -> Any:
    """Accept any casing or internal spacing of a borough name.

    The importer writes canonical names, but the previous contract accepted
    ``brooklyn`` and ``  Staten   Island ``, and a snapshot produced by an older
    importer should still load.
    """
    if not isinstance(value, str):
        return value
    wanted = " ".join(value.split()).casefold()
    for borough in Borough.values:
        if borough.casefold() == wanted:
            return borough
    return value


def to_spot(record: Any, index: int) -> StudySpot:
    """Build a validated model instance from one snapshot record."""
    if not isinstance(record, dict):
        raise CommandError(f"Record {index} is not a JSON object.")

    unknown = sorted(set(record) - CONTRACT_FIELDS)
    if unknown:
        # The shared contract is what three consumers agree on. A field the
        # model does not know about means the importer and the API have drifted,
        # and silently dropping it would hide that.
        raise CommandError(
            f"Record {index} has fields outside the shared contract: {', '.join(unknown)}."
        )

    spot = StudySpot(
        id=record.get("id"),
        name=record.get("name"),
        category=record.get("category"),
        listing_status=ListingStatus.APPROVED,
        address=record.get("address"),
        neighborhood=record.get("neighborhood"),
        borough=normalize_borough(record.get("borough")),
        latitude=record.get("latitude"),
        longitude=record.get("longitude"),
        # Absent for every snapshot produced before the field existed.
        university=record.get("university"),
        operator=record.get("operator"),
        free_public_wifi=record.get("free_public_wifi", False),
        no_purchase_needed=record.get("no_purchase_needed", False),
        subway_station=record.get("subway_station"),
        subway_routes=record.get("subway_routes"),
        subway_metres=record.get("subway_metres"),
        subway_step_free=record.get("subway_step_free"),
        nearby_spots=record.get("nearby_spots", 0),
        outdoor_seating=record.get("outdoor_seating", False),
        # No default, unlike every boolean above. These three are null for
        # *unrecorded* rather than for *not applicable*, so a snapshot written
        # before they existed has to load as unknown and not as false: `False`
        # would be this loader asserting that nobody can sit inside anywhere.
        indoor_seating=record.get("indoor_seating"),
        venue_wifi=record.get("venue_wifi"),
        opening_hours=record.get("opening_hours"),
    )

    try:
        # validate_constraints is excluded: the CheckConstraints are enforced by
        # the database on write, and checking them here would issue a query per
        # row.
        spot.full_clean(validate_unique=False, validate_constraints=False)
    except ValidationError as error:
        raise CommandError(
            f"Record {index} ({record.get('id')!r}) is invalid: {error.messages}"
        ) from error

    return spot


class Command(BaseCommand):
    help = "Replace the imported spots with the contents of a normalized snapshot."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--dataset",
            type=Path,
            default=None,
            help="Normalized dataset to load. Defaults to the bundled snapshot.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dataset: Path = options["dataset"] or default_dataset()

        if not dataset.exists():
            raise CommandError(f"No dataset at {dataset}.")

        records = json.loads(dataset.read_text("utf-8"))
        if not isinstance(records, list):
            raise CommandError(f"{dataset} must contain a JSON array of study spots.")

        spots = []
        identifiers = set()
        for index, record in enumerate(records):
            spot = to_spot(record, index)
            if spot.pk in identifiers:
                raise CommandError(f"Record {index} repeats study spot identifier {spot.pk!r}.")
            identifiers.add(spot.pk)
            spots.append(spot)

        update_fields = [
            field.name
            for field in StudySpot._meta.concrete_fields
            if not field.primary_key and not field.generated and field.name != "owner"
        ]
        with transaction.atomic():
            # Saves acquire ROW SHARE before writing favourites. EXCLUSIVE makes
            # deletion and its cascade observe every save that preceded this refresh.
            with connection.cursor() as cursor:
                table = connection.ops.quote_name(StudySpot._meta.db_table)
                cursor.execute(f"LOCK TABLE {table} IN EXCLUSIVE MODE")
            if StudySpot.objects.filter(owner__isnull=False, pk__in=identifiers).exists():
                raise CommandError("Snapshot identifiers collide with business-owned study spots.")
            StudySpot.objects.filter(owner__isnull=True).exclude(pk__in=identifiers).delete()
            StudySpot.objects.bulk_create(
                spots,
                batch_size=BATCH_SIZE,
                update_conflicts=True,
                unique_fields=["id"],
                update_fields=update_fields,
            )

        # `len(spots)` rather than a table count: the delete above leaves owned
        # listings in place, and counting the table would fold them into a
        # number that reports what this snapshot loaded.
        written = len(spots)
        self.stdout.write(self.style.SUCCESS(f"loaded {written} spots from {dataset}"))
