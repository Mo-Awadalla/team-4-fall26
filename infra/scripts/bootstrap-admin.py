"""Prompt for an administrator password and invoke the management Lambda."""

import json
import os
import subprocess
import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.contrib.auth.hashers import PBKDF2PasswordHasher
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError


def parse_object(text: str) -> dict[str, object]:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


def main(function_name: str) -> None:
    if not function_name or not sys.stdin.isatty():
        raise SystemExit("Run this command in a terminal with an initialized Terraform deployment.")

    history = subprocess.run(
        ["aws", "configure", "get", "cli_history"], capture_output=True, text=True, check=False
    )
    if history.returncode not in (0, 1) or history.stdout.strip().lower() == "enabled":
        raise SystemExit("Disable AWS CLI history before running administrator bootstrap.")

    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass("New administrator password: ")
            confirmation = getpass("Confirm administrator password: ")
        except GetPassWarning as exc:
            raise SystemExit("Cannot read the password without echo.") from exc
    if password != confirmation:
        raise SystemExit("Passwords do not match.")

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "studyspot.settings")
    django.setup()
    try:
        validate_password(password)
    except ValidationError as exc:
        raise SystemExit(" ".join(exc.messages)) from exc
    hasher = PBKDF2PasswordHasher()
    payload = json.dumps(
        {"command": "bootstrap_admin", "password_hash": hasher.encode(password, hasher.salt())}
    )

    with TemporaryDirectory() as directory:
        response_path = Path(directory) / "response.json"
        result = subprocess.run(
            [
                "aws",
                "lambda",
                "invoke",
                "--function-name",
                function_name,
                "--payload",
                "fileb:///dev/stdin",
                "--output",
                "json",
                "--no-cli-pager",
                "--no-cli-auto-prompt",
                str(response_path),
            ],
            input=payload,
            capture_output=True,
            text=True,
            check=False,
        )
        unconfirmed = "The management Lambda invocation failed. No success was confirmed."
        if result.returncode:
            raise SystemExit(unconfirmed)
        try:
            invocation = parse_object(result.stdout)
            if invocation.get("StatusCode") != 200 or "FunctionError" in invocation:
                raise SystemExit(unconfirmed)
            response = parse_object(response_path.read_text(encoding="utf-8"))
            status = response.get("statusCode")
            if type(status) is not int:
                raise ValueError("Expected a numeric Lambda response status.")
            if status != 201:
                raise SystemExit(
                    f"Administrator bootstrap did not create an account (status {status})."
                )
            body = response.get("body")
            if not isinstance(body, str):
                raise ValueError("Expected an encoded Lambda response body.")
            output = parse_object(body).get("output")
            if not isinstance(output, str) or not output:
                raise ValueError("Expected a confirmation message.")
        except (OSError, ValueError):
            raise SystemExit(unconfirmed) from None

    print(output)


if __name__ == "__main__":
    main(sys.argv[1])
