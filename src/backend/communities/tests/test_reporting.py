from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Account, AccountType
from board.models import Report
from communities.models import (
    Channel,
    Community,
    DirectConversation,
    DirectMessage,
    DirectReaction,
    Message,
    Poll,
    Reaction,
    Vote,
)
from communities.moderation import remove_message

pytestmark = pytest.mark.django_db


@pytest.fixture
def channel_chat(existing_guest_community):
    owner, community_id = existing_guest_community
    channel_id = owner.get(f"/communities/{community_id}").data["channels"][0]["id"]
    member = APIClient()
    assert member.post(f"/communities/{community_id}/join").status_code == 200
    return owner, member, community_id, channel_id


@pytest.fixture
def direct_chat(channel_chat):
    owner, member, community_id, channel_id = channel_chat
    messages = f"/communities/{community_id}/channels/{channel_id}/messages"
    message_id = member.post(messages, {"content": "Start a conversation"}).data["id"]
    conversation_id = owner.post(f"{messages}/{message_id}/dm").data["id"]
    return owner, member, community_id, conversation_id


def test_channel_report_snapshots_only_selected_message_and_survives_edit_and_removal(channel_chat):
    owner, member, community_id, channel_id = channel_chat
    path = f"/communities/{community_id}/channels/{channel_id}/messages"
    member.post(path, {"content": "Unrelated private study plans"})
    selected = member.post(path, {"content": "Selected harmful text"}).data
    Message.objects.filter(pk=selected["id"]).update(
        file_name="private-notes.pdf", file_bytes=b"secret attachment", mentions=["private-name"]
    )
    endpoint = f"{path}/{selected['id']}/reports"
    response = owner.post(endpoint, {"reason": "Harassment"}, format="json")
    assert response.status_code == 201
    assert {"private", "no-store"} <= set(response["Cache-Control"].split(", "))
    report = Report.objects.get()
    assert report.target_kind == Report.TargetKind.CHANNEL_MESSAGE
    assert report.target_id == selected["id"]
    assert report.target_title == ""
    assert report.target_body == "Selected harmful text"
    assert report.target_author_name == selected["author_name"]
    assert report.target_author_kind == "guest"
    assert report.target_author_user_id is None
    assert member.patch(f"{path}/{selected['id']}", {"content": "Edited text"}).status_code == 200
    assert owner.post(endpoint, {"reason": "Different reason"}, format="json").status_code == 200
    report.refresh_from_db()
    assert report.reason == "Harassment"
    assert report.target_body == "Selected harmful text"
    remove_message(Message.objects.get(pk=selected["id"]))
    report.refresh_from_db()
    assert report.target_body == "Selected harmful text"
    assert owner.post(endpoint, {"reason": "Again"}, format="json").status_code == 404
    assert Report.objects.count() == 1


def test_channel_report_requires_current_scope_before_target_lookup(channel_chat):
    owner, member, community_id, channel_id = channel_chat
    path = f"/communities/{community_id}/channels/{channel_id}/messages"
    message_id = member.post(path, {"content": "Selected text"}).data["id"]
    other = Channel.objects.create(community_id=community_id, name="Other", position=5)
    wrong_channel = f"/communities/{community_id}/channels/{other.pk}/messages/{message_id}/reports"
    assert owner.post(wrong_channel, {"reason": "Abuse"}, format="json").status_code == 404
    private = Channel.objects.create(
        community_id=community_id, name="Staff", private=True, position=6
    )
    secret = Message.objects.create(channel=private, author_name="Owner", content="Private")
    private_report = (
        f"/communities/{community_id}/channels/{private.pk}/messages/{secret.pk}/reports"
    )
    response = member.post(private_report, {"reason": "Abuse"}, format="json")
    assert response.status_code == 404
    assert "no-store" in response["Cache-Control"]
    locked = Channel.objects.create(
        community_id=community_id, name="Locked", password_hash="set", position=7
    )
    locked_message = Message.objects.create(
        channel=locked, author_name="Owner", content="Locked text"
    )
    locked_report = (
        f"/communities/{community_id}/channels/{locked.pk}/messages/{locked_message.pk}/reports"
    )
    assert member.post(locked_report, {"reason": "Abuse"}, format="json").status_code == 403
    assert member.post(f"/communities/{community_id}/leave").status_code == 200
    assert (
        member.post(f"{path}/{message_id}/reports", {"reason": "Abuse"}, format="json").status_code
        == 403
    )
    assert Report.objects.count() == 0


def test_direct_report_discloses_only_selected_text_and_denies_nonparticipants_even_staff(
    direct_chat,
):
    owner, member, community_id, conversation_id = direct_chat
    path = f"/dms/{conversation_id}/messages"
    owner.post(path, {"content": "Surrounding conversation"})
    selected = member.post(path, {"content": "Selected DM"}).data
    DirectMessage.objects.filter(pk=selected["id"]).update(
        file_name="secret.png", file_bytes=b"attachment bytes", mentions=["another-person"]
    )
    endpoint = f"{path}/{selected['id']}/reports"
    outsider = APIClient()
    assert outsider.post(f"/communities/{community_id}/join").status_code == 200
    assert outsider.post(endpoint, {"reason": "Abuse"}, format="json").status_code == 404
    staff = get_user_model().objects.create_user(username="staff", is_staff=True, is_superuser=True)
    staff_client = APIClient()
    staff_client.force_authenticate(staff)
    assert staff_client.post(endpoint, {"reason": "Abuse"}, format="json").status_code == 404
    response = owner.post(endpoint, {"reason": "Harassment"}, format="json")
    assert response.status_code == 201
    assert "no-store" in response["Cache-Control"]
    report = Report.objects.get()
    assert report.target_kind == Report.TargetKind.DIRECT_MESSAGE
    assert report.target_body == "Selected DM"
    assert report.target_title == ""
    assert report.target_author_name == selected["author_name"]
    assert report.target_author_kind == "guest"
    assert report.target_author_user_id is None
    assert member.delete(f"{path}/{selected['id']}").status_code == 204
    report.refresh_from_db()
    assert report.target_body == "Selected DM"
    assert owner.post(endpoint, {"reason": "Again"}, format="json").status_code == 404


def test_direct_report_rejects_message_from_another_conversation(direct_chat, channel_chat):
    owner, member, community_id, first_id = direct_chat
    channel_id = channel_chat[3]
    third = APIClient()
    third.post(f"/communities/{community_id}/join")
    channel_path = f"/communities/{community_id}/channels/{channel_id}/messages"
    public_id = third.post(channel_path, {"content": "Another sender"}).data["id"]
    second_id = owner.post(f"{channel_path}/{public_id}/dm").data["id"]
    selected = third.post(f"/dms/{second_id}/messages", {"content": "Other conversation"}).data[
        "id"
    ]
    response = member.post(
        f"/dms/{first_id}/messages/{selected}/reports", {"reason": "Abuse"}, format="json"
    )
    assert response.status_code == 404
    assert Report.objects.count() == 0


@pytest.mark.parametrize("account_type", ["", AccountType.STUDENT, AccountType.BUSINESS])
def test_chat_report_records_real_account_author_and_allows_bare_authenticated_reporters(
    channel_chat, account_type
):
    owner, _, community_id, channel_id = channel_chat
    user = get_user_model().objects.create_user(username="chat-author")
    if account_type:
        Account.objects.create(
            user=user,
            account_type=account_type,
            username="chat-author",
            business_name="Chat business" if account_type == AccountType.BUSINESS else "",
        )
    client = APIClient()
    client.force_authenticate(user)
    client.post(f"/communities/{community_id}/join")
    path = f"/communities/{community_id}/channels/{channel_id}/messages"
    selected = client.post(path, {"content": "Account message"}).data["id"]
    assert (
        owner.post(f"{path}/{selected}/reports", {"reason": "Abuse"}, format="json").status_code
        == 201
    )
    report = Report.objects.get()
    assert report.target_author_user_id == user.pk
    assert report.target_author_kind == (account_type or "account")
    conversation_id = owner.post(f"{path}/{selected}/dm").data["id"]
    sent = owner.post(f"/dms/{conversation_id}/messages", {"content": "Guest message"}).data["id"]
    response = client.post(
        f"/dms/{conversation_id}/messages/{sent}/reports", {"reason": "Abuse"}, format="json"
    )
    assert response.status_code == 201
    account_message_id = client.post(
        f"/dms/{conversation_id}/messages", {"content": "Account DM"}
    ).data["id"]
    assert (
        owner.post(
            f"/dms/{conversation_id}/messages/{account_message_id}/reports",
            {"reason": "Account abuse"},
            format="json",
        ).status_code
        == 201
    )
    account_report = Report.objects.get(
        target_kind=Report.TargetKind.DIRECT_MESSAGE, target_id=account_message_id
    )
    assert account_report.target_author_user_id == user.pk
    assert account_report.target_author_kind == (account_type or "account")


@pytest.mark.parametrize(
    "sender_key", ["u:not-an-id", "u:-4", "u:999999999999999999999", "u:99999999"]
)
def test_direct_report_handles_invalid_or_deleted_sender_identity(direct_chat, sender_key):
    owner, _, _, conversation_id = direct_chat
    message = DirectMessage.objects.create(
        conversation_id=conversation_id,
        sender_key=sender_key,
        author_name="Former sender",
        content="Text",
    )
    response = owner.post(
        f"/dms/{conversation_id}/messages/{message.pk}/reports", {"reason": "Abuse"}, format="json"
    )
    assert response.status_code == 201
    report = Report.objects.get()
    assert report.target_author_user_id is None
    assert report.target_author_kind == "account"


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize("service_removal", [False, True])
def test_removal_clears_rich_content_and_prevents_editing_or_reactions(
    channel_chat, direct_chat, direct, service_removal
):
    owner, _, community_id, channel_id = channel_chat
    if direct:
        path = f"/dms/{direct_chat[3]}/messages"
        model = DirectMessage
    else:
        path = f"/communities/{community_id}/channels/{channel_id}/messages"
        model = Message
    selected = owner.post(path, {"content": "Searchable harmful text"}).data["id"]
    poll = Poll.objects.create(options=["Secret choice", "Other choice"])
    Vote.objects.create(poll=poll, actor="g:existing-guest", choice=0)
    model.objects.filter(pk=selected).update(
        pinned_at=timezone.now(),
        file_name="secret.txt",
        file_bytes=b"secret bytes",
        mentions=["private"],
        poll=poll,
    )
    if direct:
        DirectReaction.objects.create(message_id=selected, actor="g:existing-guest", emoji="👍")
    else:
        Reaction.objects.create(message_id=selected, guest_id="existing-guest", emoji="👍")
    if service_removal:
        remove_message(model.objects.get(pk=selected))
    else:
        assert owner.delete(f"{path}/{selected}").status_code == 204
    removed = model.objects.get(pk=selected)
    deleted_at = removed.deleted_at
    remove_message(removed)
    removed.refresh_from_db()
    assert removed.deleted_at == deleted_at
    assert removed.content == removed.file_name == ""
    assert removed.file_bytes is None
    assert removed.pinned_at is None
    assert removed.mentions == []
    assert removed.poll_id is None
    assert removed.reactions.count() == 0
    assert not Poll.objects.filter(pk=poll.pk).exists()
    assert owner.get(f"{path}/{selected}?attachment=1").status_code == 404
    assert owner.patch(f"{path}/{selected}", {"content": "Resurrected"}).status_code == 404
    assert owner.put(f"{path}/{selected}/vote", {"choice": 0}).status_code == 404
    response = (
        owner.put(f"{path}/{selected}/reactions", {"emoji": "👍", "active": True})
        if direct
        else owner.post(f"{path}/{selected}/reactions", {"emoji": "👍"})
    )
    assert response.status_code == 404
    listed = owner.get(path).data["items"]
    assert next(item for item in listed if item["id"] == selected)["content"] == ""
    search = (
        f"{path}/search?q=harmful"
        if direct
        else f"/communities/{community_id}/messages/search?q=harmful"
    )
    assert owner.get(search).data["items"] == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("direct", [False, True])
def test_edit_waiting_on_permanent_removal_cannot_restore_content(settings, direct):
    settings.CHAT_GUEST_ACCESS = False
    author = get_user_model().objects.create_user(username="racing-author")
    if direct:
        other = get_user_model().objects.create_user(username="other-participant")
        conversation = DirectConversation.objects.create(
            pair_key="race-conversation",
            first_key=f"u:{author.pk}",
            second_key=f"u:{other.pk}",
            first_name="Author",
            second_name="Other",
        )
        message = DirectMessage.objects.create(
            conversation=conversation,
            sender_key=f"u:{author.pk}",
            author_name="Author",
            content="Before removal",
        )
        path = f"/dms/{conversation.pk}/messages/{message.pk}"
    else:
        community = Community.objects.create(name="Race group", owner=author)
        channel = Channel.objects.create(community=community, name="general")
        message = Message.objects.create(
            channel=channel, author=author, author_name="Author", content="Before removal"
        )
        path = f"/communities/{community.pk}/channels/{channel.pk}/messages/{message.pk}"
    writer_pid: Queue[int] = Queue()

    def edit_message():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                writer_pid.put(cursor.fetchone()[0])
            client = APIClient()
            client.force_authenticate(author)
            return client.patch(path, {"content": "Restored content"}, format="json").status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            locked = type(message).objects.select_for_update(of=("self",)).get(pk=message.pk)
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                moderator_pid = cursor.fetchone()[0]
            future = pool.submit(edit_message)
            pid = writer_pid.get(timeout=5)
            deadline = monotonic() + 5
            blocked = False
            while monotonic() < deadline:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT %s = ANY(pg_blocking_pids(%s))", [moderator_pid, pid])
                    blocked = cursor.fetchone()[0]
                if blocked:
                    break
                sleep(0.01)
            assert blocked, "The author edit did not reach the locked message."
            remove_message(locked)
        assert future.result(timeout=5) == 404
    message.refresh_from_db()
    assert message.content == ""
    assert message.deleted_at is not None
