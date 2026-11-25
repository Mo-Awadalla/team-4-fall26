import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from rest_framework.exceptions import NotAuthenticated, PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from board.models import Report
from board.reporting import file_report
from communities.models import Channel, Community, Message

pytestmark = pytest.mark.django_db


def report_request(user, data=None, *, guest=None):
    payload = {"reason": "Private reason"} if data is None else data
    raw = APIRequestFactory().post("/reports", payload, format="json")
    raw.user = user
    raw.session = {} if guest is None else {"community_guest_id": guest}
    force_authenticate(raw, user=user)
    return Request(raw, parsers=[JSONParser()])


def submit(request, target, **evidence):
    locked = Message.objects.select_for_update(of=("self",)).get(pk=target.pk)
    return file_report(
        request,
        kind=Report.TargetKind.CHANNEL_MESSAGE,
        target_id=locked.pk,
        title="Original channel",
        body=evidence.get("body", "Original message evidence"),
        author_name="Original author",
        author_kind="account",
        author_user_id=evidence.get("author_user_id"),
    )


@pytest.fixture
def target():
    community = Community.objects.create(name="Reporting test")
    channel = Channel.objects.create(community=community, name="general")
    return Message.objects.create(
        channel=channel, content="Locked message", guest_id="owner", author_name="Owner"
    )


def test_bare_chat_users_have_stable_reporter_identity_without_fake_guest_stamps(target):
    users = get_user_model().objects
    reporter = users.create_user(username="chat-only-reporter")
    author = users.create_user(username="chat-only-author")
    first = submit(report_request(reporter), target, author_user_id=author.pk)
    assert first.status_code == 201
    report = Report.objects.get()
    assert report.reporter_user_id == reporter.pk
    assert report.reporter_kind == Report.ReporterKind.USER
    assert report.reporter_account_id is None
    assert report.reporter_guest_id == ""
    assert report.target_author_user_id == author.pk
    assert report.target_author_kind == "account"
    reporter.username = "renamed-reporter"
    reporter.save(update_fields=["username"])
    Account.objects.create(user=reporter, account_type="student", username="CompletedReporter")
    again = submit(report_request(reporter, {"reason": "Replacement"}), target, body="Replaced")
    assert again.status_code == 200
    assert again.data == {"reported": True}
    assert Report.objects.count() == 1
    report.refresh_from_db()
    assert report.reporter_name == "chat-only-reporter"
    assert report.reason == "Private reason"
    assert report.target_body == "Original message evidence"
    author.delete()
    reporter.delete()
    report.refresh_from_db()
    assert report.target_author_user_id is None
    assert report.reporter_user_id is None
    assert report.reporter_kind == Report.ReporterKind.USER
    assert report.target_body == "Original message evidence"


def test_unfinished_chat_account_can_report_but_is_not_stamped_as_a_board_guest(target):
    user = get_user_model().objects.create_user(username="unfinished-reporter")
    Account.objects.create(user=user)
    assert submit(report_request(user, guest="existing-guest-cookie"), target).status_code == 201
    report = Report.objects.get()
    assert report.reporter_user_id == user.pk
    assert report.reporter_kind == "user"
    assert report.reporter_guest_id == ""
    assert report.reporter_account_id is None


def test_guest_report_intake_requires_an_established_session_and_never_creates_one(target):
    request = report_request(AnonymousUser())
    with pytest.raises(NotAuthenticated):
        submit(request, target)
    assert request.session == {}
    assert not Report.objects.exists()
    established = report_request(AnonymousUser(), guest="a" * 32)
    assert submit(established, target).status_code == 201
    report = Report.objects.get()
    assert report.reporter_guest_id == "a" * 32
    assert report.reporter_user_id is None
    assert report.reporter_kind == "guest"


def test_suspended_reporter_cannot_reuse_a_guest_cookie(target):
    user = get_user_model().objects.create_user(username="suspended-reporter", is_active=False)
    request = report_request(user, guest="a" * 32)
    with pytest.raises(PermissionDenied):
        submit(request, target)
    assert not Report.objects.exists()


@pytest.mark.parametrize(
    "data",
    [
        {"reason": ""},
        {"reason": "\u200b"},
        {"reason": "x" * 2001},
        {"reason": 5},
        {"reason": "Reason", "reporter_user": 99},
    ],
)
def test_shared_report_intake_validates_reason_only_and_rejects_client_identity(target, data):
    user = get_user_model().objects.create_user(username="strict-reporter")
    with pytest.raises(ValidationError):
        submit(report_request(user, data), target)
    assert not Report.objects.exists()


def test_deleted_message_author_keeps_evidence_without_a_broken_user_reference(target):
    users = get_user_model().objects
    author = users.create_user(username="deleted-message-author")
    author_id = author.pk
    author.delete()
    reporter = users.create_user(username="reporting-after-author-deletion")
    assert submit(report_request(reporter), target, author_user_id=author_id).status_code == 201
    report = Report.objects.get()
    assert report.target_author_user_id is None
    assert report.target_author_name == "Original author"
    assert report.target_body == "Original message evidence"
