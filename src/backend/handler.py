"""AWS Lambda entry points for the StudySpot backend.

Two handlers ship in one deployment package, so the API and the data it serves
can never be built from different revisions:

``handler.api``
    The Django application behind the CloudFront ``/api/*`` behavior. Mangum
    translates the Lambda function URL's event into the ASGI call Django
    expects.

``handler.manage``
    Runs a Django management command, invoked on demand. It exists because the
    database sits in a private subnet: ``manage.py migrate`` from a laptop
    cannot reach it, so migrations and data loads have to run inside the VPC.

Both import the same ASGI application; neither owns any behavior of its own.
"""

from __future__ import annotations

import json
import logging
import os
import re
from base64 import b64decode, b64encode
from io import StringIO
from typing import Any

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "studyspot.settings")

import django  # noqa: E402
from mangum import Mangum  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.auth.hashers import PBKDF2PasswordHasher  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.db import DatabaseError, connection, transaction  # noqa: E402

from studyspot.asgi import application  # noqa: E402

logger = logging.getLogger()
logger.setLevel(logging.INFO)

#: The generic path accepts fixed commands and options, not caller-supplied arguments.
ALLOWED_COMMANDS = {
    "migrate": {"no_input": True},
    "load_spots": {},
    "collectstatic": {"no_input": True},
    "showmigrations": {},
}
BOOTSTRAP_USERNAME = "studyspot-bootstrap-admin"


def _bootstrap_admin(event: dict[str, Any]) -> dict[str, Any]:
    def response(status: int, message: str) -> dict[str, Any]:
        return {
            "statusCode": status,
            "body": json.dumps({"command": "bootstrap_admin", "output": message}),
        }

    if os.environ.get("DJANGO_ADMIN_BOOTSTRAP") != "true":
        return response(403, "Administrator bootstrap is disabled.")
    encoded = event.get("password_hash")
    hasher = PBKDF2PasswordHasher()
    if not isinstance(encoded, str) or not (
        match := re.fullmatch(
            rf"{hasher.algorithm}\${hasher.iterations}\$[A-Za-z0-9]{{22,60}}\$([A-Za-z0-9+/]{{43}}=)",
            encoded,
        )
    ):
        return response(400, "Use the bootstrap recipe to generate the password hash.")
    digest = match[1]
    if b64encode(b64decode(digest)).decode("ascii") != digest:
        return response(400, "Use the bootstrap recipe to generate the password hash.")

    users = get_user_model()._default_manager
    table = connection.ops.quote_name(users.model._meta.db_table)
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE")
            if users.filter(is_superuser=True).exists():
                return response(409, "A superuser already exists. No account changed.")
            _, created = users.get_or_create(
                username=BOOTSTRAP_USERNAME,
                defaults={
                    "password": encoded,
                    "is_active": True,
                    "is_staff": True,
                    "is_superuser": True,
                },
            )
            if not created:
                return response(409, "Bootstrap username already in use. No account changed.")
    except DatabaseError:
        logger.error("Administrator bootstrap database write failed.")
        return response(500, "Administrator bootstrap database write failed.")
    return response(201, f"Created Django administrator {BOOTSTRAP_USERNAME}.")


# lifespan="off": Django's ASGI application does not implement the lifespan
# protocol, and Mangum's "auto" would log a startup failure on every cold start.
api = Mangum(application, lifespan="off")


def manage(event: dict[str, Any] | None = None, context: Any = None) -> dict[str, Any]:
    """Run one allowed management command.

    .. code-block:: shell

        aws lambda invoke \\
          --function-name studyspot-staging-manage \\
          --payload '{"command": "migrate"}' \\
          --cli-binary-format raw-in-base64-out /dev/stdout

    Defaults to ``migrate`` so that an empty payload does the thing a fresh
    deployment always needs first.
    """
    event = event or {}
    command = event.get("command", "migrate")
    if command == "bootstrap_admin":
        return _bootstrap_admin(event)

    if command not in ALLOWED_COMMANDS:
        allowed = ", ".join(sorted(ALLOWED_COMMANDS))
        return {
            "statusCode": 400,
            "body": json.dumps({"error": f"Unknown command {command!r}. Allowed: {allowed}."}),
        }

    output = StringIO()
    try:
        call_command(command, stdout=output, stderr=output, **ALLOWED_COMMANDS[command])
    except Exception as error:
        # Logged in full, returned in summary: a database error's text carries
        # the host and sometimes the failing statement.
        logger.exception("Management command %s failed", command)
        return {
            "statusCode": 500,
            "body": json.dumps(
                {"command": command, "error": type(error).__name__, "output": output.getvalue()}
            ),
        }

    result = output.getvalue()
    logger.info("Management command %s finished: %s", command, result)
    return {"statusCode": 200, "body": json.dumps({"command": command, "output": result})}
