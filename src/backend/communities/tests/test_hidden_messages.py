import base64
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.test import APIClient

from board.models import Report
from communities import dm_views, message_views
from communities.models import (
    Channel,
    Community,
    DirectConversation,
    DirectMessage,
    DirectReaction,
    Membership,
    Message,
    Poll,
    Reaction,
    Vote,
)
from communities.moderation import remove_message

pytestmark = pytest.mark.django_db


@pytest.fixture(params=[False, True], ids=["channel", "direct"])
def moderated_room(request, existing_guest_community):
    owner, community_id = existing_guest_community
    member = APIClient()
    assert member.post(f"/communities/{community_id}/join").status_code == 200
    channel_id = owner.get(f"/communities/{community_id}").data["channels"][0]["id"]
    base = f"/communities/{community_id}/channels/{channel_id}"
    if request.param:
        target = member.post(base + "/messages", {"content": "Start a conversation"}).data["id"]
        conversation_id = owner.post(f"{base}/messages/{target}/dm").data["id"]
        return owner, member, f"/dms/{conversation_id}", DirectMessage
    return owner, member, base, Message


def test_hidden_message_masks_every_read_and_restores_original_rich_content(moderated_room):
    owner, member, base, model = moderated_room
    messages = base + "/messages"
    root = owner.post(messages, {"content": "Root discussion"}).data["id"]
    selected = owner.post(
        messages,
        {"content": "Confidential astronomy", "options": ["Secret option", "Other option"]},
        format="json",
    ).data["id"]
    quoted = member.post(messages, {"content": "Quoted reply", "reply_to": selected}).data["id"]
    threaded = owner.post(
        messages, {"content": "Confidential thread reply", "thread": root, "reply_to": selected}
    ).data["id"]
    target = f"{messages}/{selected}"
    if model is DirectMessage:
        assert owner.put(target + "/pin", {"pinned": True}).status_code == 200
        assert member.put(target + "/reactions", {"emoji": "👍", "active": True}).status_code == 200
    else:
        assert owner.post(target + "/pin").status_code == 200
        assert member.post(target + "/reactions", {"emoji": "👍"}).status_code == 200
    assert member.put(target + "/vote", {"choice": 0}).status_code == 200
    model.objects.filter(pk=selected).update(
        file_name="secret.txt", file_bytes=b"Original attachment", mentions=["private"]
    )
    original = model.objects.filter(pk=selected).values().get()
    visible = member.get(target).data
    hidden_at = timezone.now()
    model.objects.filter(pk__in=[root, selected, threaded]).update(hidden_at=hidden_at)

    for result in (
        member.get(target).data,
        next(item for item in member.get(messages).data["items"] if item["id"] == selected),
        member.post(messages + "/snapshot", {"ids": [selected]}, format="json").data["items"][0],
    ):
        assert result["id"] == selected
        assert result["content"] == result["file_name"] == ""
        assert result["poll"] is None
        assert result["reactions"] == []
        assert result["pinned_at"] is None
        assert result["deleted_at"] == result["hidden_at"] == hidden_at
    listed = {item["id"]: item for item in member.get(messages).data["items"]}
    assert listed[root]["content"] == ""
    assert listed[quoted]["reply_to"] == selected
    assert listed[quoted]["content"] == "Quoted reply"
    [thread_item] = member.get(messages, {"thread": root}).data["items"]
    assert thread_item["id"] == threaded
    assert thread_item["thread_root"] == root
    assert thread_item["reply_to"] == selected
    assert thread_item["content"] == ""
    assert member.get(target + "?attachment=1").status_code == 404
    assert member.get(base + "/pins").data["items"] == []
    search = base.split("/channels/")[0] + "/messages/search"
    for filters in (
        {"q": "confidential"},
        {"sender": visible["author_name"]},
        {"date": original["created_at"].date().isoformat()},
    ):
        found = member.get(search, filters).data["items"]
        assert not {root, selected, threaded}.intersection(item["id"] for item in found)

    saved = model.objects.filter(pk=selected).values().get()
    assert saved == {**original, "hidden_at": hidden_at}
    model.objects.filter(pk__in=[root, selected, threaded]).update(hidden_at=None)
    assert member.get(target).data == visible
    assert (
        base64.b64decode(member.get(target + "?attachment=1").data["data"])
        == original["file_bytes"]
    )
    assert [item["id"] for item in member.get(base + "/pins").data["items"]] == [selected]
    assert model.objects.filter(pk=selected).values().get() == original


def test_hidden_message_rejects_mutations_and_new_targets_without_destroying_data(moderated_room):
    owner, member, base, model = moderated_room
    messages = base + "/messages"
    selected = owner.post(messages, {"content": "Keep original"}).data["id"]
    poll = Poll.objects.create(options=["Secret", "Other"])
    Vote.objects.create(poll=poll, actor="g:existing-guest", choice=0)
    model.objects.filter(pk=selected).update(poll=poll, file_name="secret", file_bytes=b"bytes")
    target = f"{messages}/{selected}"
    if model is DirectMessage:
        member.put(target + "/reactions", {"emoji": "👍", "active": True})
    else:
        member.post(target + "/reactions", {"emoji": "👍"})
    model.objects.filter(pk=selected).update(hidden_at=timezone.now())
    before = model.objects.filter(pk=selected).values().get()
    assert owner.patch(target, {"content": "Changed"}).status_code == 404
    assert owner.delete(target).status_code == 404
    assert member.post(target + "/reports", {"reason": "Abuse"}).status_code == 404
    assert owner.put(target + "/vote", {"choice": 1}).status_code == 404
    for field in ("reply_to", "thread"):
        assert member.post(messages, {"content": "New reply", field: selected}).status_code == 404
    if model is DirectMessage:
        for active in (True, False):
            assert (
                member.put(target + "/reactions", {"emoji": "👍", "active": active}).status_code
                == 404
            )
        for pinned in (True, False):
            assert owner.put(target + "/pin", {"pinned": pinned}).status_code == 404
    else:
        assert member.post(target + "/reactions", {"emoji": "👍"}).status_code == 404
        assert member.delete(target + "/reactions/👍").status_code == 404
        assert owner.post(target + "/pin").status_code == 404
        assert owner.delete(target + "/pin").status_code == 404
        assert member.delete(target).status_code == 403
        assert member.post(target + "/dm").status_code == 404
    assert model.objects.filter(pk=selected).values().get() == before
    assert model.objects.get(pk=selected).reactions.count() == 1
    assert Vote.objects.get(poll=poll).choice == 0
    assert Report.objects.count() == 0
    assert model.objects.filter(reply_to_id=selected).count() == 0
    assert model.objects.filter(thread_root_id=selected).count() == 0


def test_hidden_messages_leave_notifications_and_direct_unread_counts(moderated_room):
    owner, member, base, model = moderated_room
    messages = base + "/messages"
    hidden = owner.post(messages, {"content": "Hidden notification"}).data["id"]
    visible = owner.post(messages, {"content": "Visible notification"}).data["id"]
    room_field = "conversation_id" if model is DirectMessage else "channel_id"
    room_id = int(base.rsplit("/", 1)[1])

    def inbox():
        return {
            item["id"]
            for item in member.get("/chat/notifications").data["items"]
            if item.get(room_field) == room_id
        }

    assert inbox() == {hidden, visible}
    model.objects.filter(pk=hidden).update(hidden_at=timezone.now())
    assert inbox() == {visible}
    if model is DirectMessage:
        [conversation] = member.get("/dms").data["items"]
        assert conversation["unread_count"] == 1
        assert member.get(base).data["unread_count"] == 1
    model.objects.filter(pk=hidden).update(hidden_at=None)
    assert inbox() == {hidden, visible}
    if model is DirectMessage:
        assert member.get(base).data["unread_count"] == 2


def test_attachment_rechecks_visibility_after_initial_message_lookup(moderated_room):
    owner, member, base, model = moderated_room
    selected = owner.post(base + "/messages", {"content": "Attachment"}).data["id"]
    model.objects.filter(pk=selected).update(file_name="secret", file_bytes=b"Do not disclose")
    stale = model.objects.get(pk=selected)
    assert "file_bytes" in stale.get_deferred_fields()
    original_download = message_views.download

    def hide_then_download(message):
        model.objects.filter(pk=message.pk).update(hidden_at=timezone.now())
        return original_download(message)

    module = dm_views if model is DirectMessage else message_views
    with patch.object(module, "download", side_effect=hide_then_download):
        response = member.get(f"{base}/messages/{selected}?attachment=1")
    assert response.status_code == 404
    assert "Do not disclose" not in str(response.data)
    with pytest.raises(NotFound):
        original_download(stale)


def test_stale_permanent_delete_cannot_destroy_hidden_originals(moderated_room):
    owner, _, base, model = moderated_room
    selected = owner.post(base + "/messages", {"content": "Keep original"}).data["id"]
    stale = model.objects.get(pk=selected)
    model.objects.filter(pk=selected).update(hidden_at=timezone.now())
    before = model.objects.filter(pk=selected).values().get()
    with pytest.raises(NotFound):
        remove_message(stale)
    assert model.objects.filter(pk=selected).values().get() == before
    model.objects.filter(pk=selected).update(hidden_at=None)
    remove_message(stale)
    deleted_at = model.objects.get(pk=selected).deleted_at
    assert deleted_at is not None
    remove_message(stale)
    removed = owner.get(f"{base}/messages/{selected}").data
    assert removed["deleted_at"] == deleted_at
    assert removed["hidden_at"] is None
    assert removed["content"] == ""


def test_hidden_placeholders_and_attachments_still_require_room_access(moderated_room):
    owner, member, base, model = moderated_room
    selected = owner.post(base + "/messages", {"content": "Private original"}).data["id"]
    model.objects.filter(pk=selected).update(
        hidden_at=timezone.now(), file_name="secret", file_bytes=b"Private bytes"
    )
    staff = get_user_model().objects.create_user(username="outside-staff", is_staff=True)
    staff_client = APIClient()
    staff_client.force_authenticate(staff)
    for outsider in (APIClient(), staff_client):
        for suffix in ("", f"/{selected}", f"/{selected}?attachment=1", f"?thread={selected}"):
            assert outsider.get(base + "/messages" + suffix).status_code in {403, 404}
        assert outsider.post(
            base + "/messages/snapshot", {"ids": [selected]}, format="json"
        ).status_code in {403, 404}
    if model is Message:
        assert member.post(base.split("/channels/")[0] + "/leave").status_code == 200
        assert member.get(f"{base}/messages/{selected}").status_code == 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("direct", "operation"),
    [
        (direct, operation)
        for direct in (False, True)
        for operation in (
            "edit",
            "delete",
            "report",
            "vote",
            "react",
            "unreact",
            "reply",
            "thread",
            "pin",
            "unpin",
            "dm",
        )
        if not (direct and operation == "dm")
    ],
)
def test_writes_waiting_on_staff_hide_cannot_modify_hidden_messages(settings, direct, operation):
    settings.CHAT_GUEST_ACCESS = False
    author = get_user_model().objects.create_user(username="racing-author")
    other = get_user_model().objects.create_user(username="other-participant")
    if direct:
        conversation = DirectConversation.objects.create(
            pair_key="hidden-race-conversation",
            first_key=f"u:{author.pk}",
            second_key=f"u:{other.pk}",
            first_name="Author",
            second_name="Other",
        )
        message = DirectMessage.objects.create(
            conversation=conversation,
            sender_key=f"u:{author.pk}",
            author_name="Author",
            content="Original text",
        )
        base = f"/dms/{conversation.pk}"
        DirectReaction.objects.create(message=message, actor=f"u:{author.pk}", emoji="👍")
    else:
        community = Community.objects.create(name="Race group", owner=author)
        Membership.objects.create(community=community, user=other)
        channel = Channel.objects.create(community=community, name="general")
        message = Message.objects.create(
            channel=channel, author=author, author_name="Author", content="Original text"
        )
        base = f"/communities/{community.pk}/channels/{channel.pk}"
        Reaction.objects.create(message=message, user=author, emoji="👍")
    poll = Poll.objects.create(options=["Original", "Other"])
    type(message).objects.filter(pk=message.pk).update(poll=poll, pinned_at=timezone.now())
    messages = base + "/messages"
    target = f"{messages}/{message.pk}"
    writer_pid: Queue[int] = Queue()

    def write_message():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                writer_pid.put(cursor.fetchone()[0])
            client = APIClient()
            client.force_authenticate(other if operation == "dm" else author)
            match operation:
                case "edit":
                    response = client.patch(target, {"content": "Changed"}, format="json")
                case "delete":
                    response = client.delete(target)
                case "report":
                    response = client.post(target + "/reports", {"reason": "Abuse"}, format="json")
                case "vote":
                    response = client.put(target + "/vote", {"choice": 1}, format="json")
                case "react" | "unreact":
                    if direct:
                        response = client.put(
                            target + "/reactions",
                            {"emoji": "👍", "active": operation == "react"},
                            format="json",
                        )
                    elif operation == "react":
                        response = client.post(
                            target + "/reactions", {"emoji": "👍"}, format="json"
                        )
                    else:
                        response = client.delete(target + "/reactions/👍")
                case "reply" | "thread":
                    field = "reply_to" if operation == "reply" else "thread"
                    response = client.post(
                        messages, {"content": "New reply", field: message.pk}, format="json"
                    )
                case "pin" | "unpin":
                    if direct:
                        response = client.put(
                            target + "/pin", {"pinned": operation == "pin"}, format="json"
                        )
                    elif operation == "pin":
                        response = client.post(target + "/pin")
                    else:
                        response = client.delete(target + "/pin")
                case "dm":
                    response = client.post(target + "/dm")
                case _:
                    raise AssertionError(operation)
            return response.status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            locked = type(message).objects.select_for_update(of=("self",)).get(pk=message.pk)
            before = type(message).objects.filter(pk=message.pk).values().get()
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                moderator_pid = cursor.fetchone()[0]
            future = pool.submit(write_message)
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
            assert blocked, "The write did not reach the locked message."
            locked.hidden_at = timezone.now()
            locked.save(update_fields=["hidden_at"])
        assert future.result(timeout=5) == 404
    assert type(message).objects.filter(pk=message.pk).values().get() == {
        **before,
        "hidden_at": locked.hidden_at,
    }
    assert message.reactions.count() == 1
    assert not Vote.objects.filter(poll=poll).exists()
    assert not Report.objects.exists()
    assert not type(message).objects.filter(reply_to=message).exists()
    assert not type(message).objects.filter(thread_root=message).exists()
