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
        if result.returncode or json.loads(result.stdout).get("FunctionError"):
            raise SystemExit("The management Lambda invocation failed. No success was confirmed.")
        response = json.loads(response_path.read_text(encoding="utf-8"))

    status = response.get("statusCode")
    if status != 201:
        raise SystemExit(f"Administrator bootstrap did not create an account (status {status}).")
    print(json.loads(response["body"])["output"])


if __name__ == "__main__":
    main(sys.argv[1])
