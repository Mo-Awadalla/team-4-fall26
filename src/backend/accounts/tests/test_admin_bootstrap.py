import pytest
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.hashers import make_password
from django.urls import reverse

from handler import manage

USERNAME = "studyspot-bootstrap-admin"
PASSWORD = "Fictional bootstrap credential for local tests"


def bootstrap(password_hash: str):
    return manage({"command": "bootstrap_admin", "password_hash": password_hash})


@pytest.mark.django_db
def test_bootstrap_is_off_unless_the_operator_enables_it(monkeypatch):
    monkeypatch.delenv("DJANGO_ADMIN_BOOTSTRAP", raising=False)

    assert bootstrap(make_password(PASSWORD))["statusCode"] == 403
    assert not get_user_model().objects.filter(is_superuser=True).exists()


@pytest.mark.django_db
def test_bootstrap_creates_an_admin_and_a_repeat_does_not_replace_its_password(monkeypatch, client):
    monkeypatch.setenv("DJANGO_ADMIN_BOOTSTRAP", "true")

    assert bootstrap(make_password(PASSWORD))["statusCode"] == 201
    replacement = "A different fictional credential for local tests"
    assert bootstrap(make_password(replacement))["statusCode"] == 409
    assert authenticate(username=USERNAME, password=replacement) is None
    assert client.login(username=USERNAME, password=PASSWORD)
    assert client.get(reverse("admin:index")).status_code == 200
    assert get_user_model().objects.filter(is_superuser=True).count() == 1


@pytest.mark.django_db
def test_bootstrap_does_not_promote_an_existing_user(monkeypatch):
    monkeypatch.setenv("DJANGO_ADMIN_BOOTSTRAP", "true")
    user = get_user_model().objects.create_user(username=USERNAME, password=PASSWORD)

    assert bootstrap(make_password("Unrelated fictional password"))["statusCode"] == 409
    user.refresh_from_db()
    assert not user.is_staff and not user.is_superuser
    assert user.check_password(PASSWORD)


@pytest.mark.django_db
def test_bootstrap_refuses_when_an_inactive_superuser_already_exists(monkeypatch):
    monkeypatch.setenv("DJANGO_ADMIN_BOOTSTRAP", "true")
    get_user_model().objects.create_superuser(username="inactive-admin", is_active=False)

    assert bootstrap(make_password(PASSWORD))["statusCode"] == 409
    assert not get_user_model().objects.filter(username=USERNAME).exists()


@pytest.mark.django_db
def test_bootstrap_rejects_plaintext_without_echoing_it(monkeypatch):
    monkeypatch.setenv("DJANGO_ADMIN_BOOTSTRAP", "true")

    response = bootstrap(PASSWORD)
    assert response["statusCode"] == 400
    assert PASSWORD not in response["body"]
    assert not get_user_model().objects.filter(is_superuser=True).exists()
