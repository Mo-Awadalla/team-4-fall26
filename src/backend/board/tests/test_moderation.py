import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from board.models import Comment, Post, Report
from communities.models import Channel, Community, DirectConversation, DirectMessage, Message, Poll
from spots.models import Review

pytestmark = pytest.mark.django_db


def moderator(*permissions):
    user = get_user_model().objects.create_user(username="moderation-staff", is_staff=True)
    for name in permissions:
        app, codename = name.split(".")
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label=app, codename=codename)
        )
    client = APIClient()
    client.force_login(user)
    return client, user


def action(client, model, name, *ids, include_reviewed=False):
    url = reverse(f"admin:board_{model}_changelist")
    if include_reviewed:
        url += "?review_state=all"
    response = client.post(
        url,
        {"action": name, "_selected_action": [str(pk) for pk in ids]},
    )
    assert response.status_code == 302
    return response


def evidence(kind, target_id, *, body="Original evidence", **fields):
    return Report.objects.create(
        target_kind=kind,
        target_id=target_id,
        target_body=body,
        target_author_kind="guest",
        target_author_name="Original author",
        reporter_kind="guest",
        reporter_guest_id="moderation-reporter",
        reporter_name="Reporter",
        reason="Private reason",
        **fields,
    )


def test_hidden_posts_disappear_from_all_board_reads_and_writes(guest_client, draft):
    owner = guest_client()
    post = owner.post("/board/posts", draft, format="json").data
    comment = owner.post(f"/board/posts/{post['id']}/comments", {"body": "Reply"}).data
    owner.post(f"/board/posts/{post['id']}/reports", {"reason": "Retain this evidence"})
    visible = owner.post("/board/posts", {**draft, "tags": [draft["tags"][0]]}, format="json").data
    staff, _ = moderator("board.change_post", "board.view_post")
    action(staff, "post", "pin_selected", post["id"])
    action(staff, "post", "hide_selected", post["id"])

    assert [item["id"] for item in owner.get("/board/posts").data["items"]] == [visible["id"]]
    assert owner.get("/board/posts", {"university": "New York University"}).data["items"] == []
    assert owner.get("/board/tags", {"kind": "university"}).data["items"] == []
    assert owner.get("/board/tags", {"kind": "subject"}).data["items"][0]["post_count"] == 1
    assert owner.get(f"/board/posts/{post['id']}").status_code == 404
    assert owner.get(f"/board/posts/{post['id']}/comments").status_code == 404
    assert owner.patch(f"/board/posts/{post['id']}", {"body": "Changed"}).status_code == 404
    assert owner.delete(f"/board/posts/{post['id']}").status_code == 404
    assert owner.post(f"/board/posts/{post['id']}/comments", {"body": "New"}).status_code == 404
    assert owner.post(f"/board/posts/{post['id']}/reports", {"reason": "New"}).status_code == 404
    assert owner.patch(f"/board/comments/{comment['id']}", {"body": "New"}).status_code == 404
    assert owner.delete(f"/board/comments/{comment['id']}").status_code == 404
    assert (
        owner.post(f"/board/comments/{comment['id']}/reports", {"reason": "New"}).status_code == 404
    )
    assert Report.objects.get().target_body == draft["body"]

    action(staff, "post", "restore_selected", post["id"])
    restored = owner.get(f"/board/posts/{post['id']}")
    assert restored.status_code == 200
    assert restored.data["comment_count"] == 1
    assert restored.data["is_pinned"] is False
    assert owner.get(f"/board/posts/{post['id']}/comments").data["items"][0]["id"] == comment["id"]


def test_hidden_comments_are_omitted_from_counts_pages_reports_and_mutations(guest_client, draft):
    owner = guest_client()
    post = owner.post("/board/posts", draft, format="json").data
    comments = [
        owner.post(f"/board/posts/{post['id']}/comments", {"body": f"Reply {index}"}).data
        for index in range(3)
    ]
    staff, _ = moderator("board.change_comment", "board.view_comment")
    action(staff, "comment", "hide_selected", comments[1]["id"])
    assert owner.get(f"/board/posts/{post['id']}").data["comment_count"] == 2
    assert owner.get("/board/posts").data["items"][0]["comment_count"] == 2
    page = owner.get(
        f"/board/posts/{post['id']}/comments", {"after": comments[0]["id"], "limit": 1}
    )
    assert [item["id"] for item in page.data["items"]] == [comments[2]["id"]]
    assert page.data["has_more"] is False
    path = f"/board/comments/{comments[1]['id']}"
    assert owner.patch(path, {"body": "No"}).status_code == 404
    assert owner.delete(path).status_code == 404
    assert owner.post(f"{path}/reports", {"reason": "No"}).status_code == 404
    action(staff, "comment", "restore_selected", comments[1]["id"])
    assert owner.get(f"/board/posts/{post['id']}").data["comment_count"] == 3


def test_pin_pagination_preserves_every_filter_and_visits_each_post_once(guest_client, draft, spot):
    owner = guest_client()
    payload = {**draft, "tags": [*draft["tags"], {"kind": "spot", "value": spot.pk}]}
    ids = [owner.post("/board/posts", payload, format="json").data["id"] for _ in range(7)]
    unrelated = owner.post(
        "/board/posts", {**draft, "body": "Unrelated", "tags": []}, format="json"
    ).data["id"]
    staff, _ = moderator("board.change_post", "board.view_post")
    action(staff, "post", "pin_selected", ids[0], ids[2], unrelated)
    filters = {
        "q": "quiet",
        "subject": "calculus",
        "university": "New York University",
        "spot": spot.pk,
        "kind": "question",
        "limit": 1,
    }
    seen = []
    for _ in range(8):
        page = owner.get("/board/posts", filters).data
        assert set(page) == {"items", "has_more"}
        assert len(page["items"]) == 1
        item = page["items"][0]
        seen.append(item["id"])
        if not page["has_more"]:
            break
        filters["before"] = f"{int(item['is_pinned'])}:{item['id']}"
    assert seen == [ids[2], ids[0], ids[6], ids[5], ids[4], ids[3], ids[1]]
    legacy = owner.get("/board/posts", {"before": ids[4]}).data["items"]
    assert [item["id"] for item in legacy] == [ids[2], ids[0], ids[3], ids[1]]
    action(staff, "post", "unpin_selected", ids[0], ids[2], unrelated)
    assert [item["id"] for item in owner.get("/board/posts").data["items"]] == [
        unrelated,
        *ids[::-1],
    ]


@pytest.mark.parametrize("before", ["2:1", "1:0", "0:-1", "1:9223372036854775808", "1:1:1"])
def test_invalid_composite_pin_cursors_are_rejected(before):
    assert APIClient().get("/board/posts", {"before": before}).status_code == 422


@pytest.mark.parametrize(
    "change",
    [
        {"title": "Replaced title"},
        {"body": "Replaced body"},
        {"kind": "information"},
        {"tags": [{"kind": "subject", "value": "Physics"}]},
    ],
)
def test_author_material_edits_remove_staff_pin_but_noop_edits_do_not(guest_client, draft, change):
    owner = guest_client()
    post = owner.post("/board/posts", draft, format="json").data
    staff, _ = moderator("board.change_post", "board.view_post")
    action(staff, "post", "pin_selected", post["id"])
    path = f"/board/posts/{post['id']}"
    assert owner.patch(path, draft, format="json").data["is_pinned"] is True
    edited = owner.patch(path, change, format="json")
    assert edited.status_code == 200
    assert edited.data["is_pinned"] is False
    assert owner.patch(path, {"is_pinned": True}, format="json").status_code == 422


def test_view_only_staff_cannot_forge_board_moderation_actions(guest_client, draft):
    owner = guest_client()
    post = owner.post("/board/posts", draft, format="json").data
    staff, _ = moderator("board.view_post")
    for name in ("hide_selected", "pin_selected"):
        staff.post(
            reverse("admin:board_post_changelist"),
            {
                "action": name,
                "_selected_action": [str(post["id"])],
            },
        )
    public = owner.get(f"/board/posts/{post['id']}")
    assert public.status_code == 200
    assert public.data["is_pinned"] is False


def test_private_listing_tag_names_are_not_reused_after_approval_is_revoked(
    guest_client, account_client, draft, spot
):
    owner = guest_client()
    _, business = account_client("business")
    spot.owner = business
    spot.listing_status = "pending"
    spot.save(update_fields=["owner", "listing_status"])
    payload = {**draft, "tags": [{"kind": "spot", "value": spot.pk}]}
    assert owner.post("/board/posts", payload, format="json").status_code == 422
    spot.listing_status = "approved"
    spot.save(update_fields=["listing_status"])
    post = owner.post("/board/posts", payload, format="json").data
    assert post["tags"][0]["label"] == spot.name
    spot.listing_status = "pending"
    spot.save(update_fields=["listing_status"])
    public = owner.get(f"/board/posts/{post['id']}").data
    assert public["tags"][0] == {
        "kind": "spot",
        "value": spot.pk,
        "label": "Study spot unavailable",
        "available": False,
    }
    for params in ({"kind": "spot"}, {"kind": "spot", "q": spot.name}):
        assert owner.get("/board/tags", params).data["items"] == []
    assert spot.name not in str(owner.get("/board/posts").data)
    assert (
        owner.patch(
            f"/board/posts/{post['id']}", {"tags": payload["tags"]}, format="json"
        ).status_code
        == 422
    )


def test_report_action_requires_the_target_permission_and_keeps_evidence(guest_client, draft):
    owner = guest_client()
    post = owner.post("/board/posts", draft, format="json").data
    owner.post(f"/board/posts/{post['id']}/reports", {"reason": "Original reason"})
    report = Report.objects.get()
    staff, user = moderator("board.view_report", "board.change_report")
    action(staff, "report", "hide_targets", report.pk)
    report.refresh_from_db()
    assert report.reviewed_at is None
    assert owner.get(f"/board/posts/{post['id']}").status_code == 200
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="board", codename="change_post")
    )
    action(staff, "report", "hide_targets", report.pk)
    report.refresh_from_db()
    assert report.reviewed_at is not None
    assert report.reviewed_by_id == user.pk
    assert owner.get(f"/board/posts/{post['id']}").status_code == 404
    assert report.reason == "Original reason"
    assert report.target_body == draft["body"]


def test_report_queue_defaults_to_pending_and_filters_target_kind():
    pending = evidence("post", 101)
    comment = evidence("comment", 102)
    reviewed = evidence("post", 103, reviewed_at=timezone.now())
    staff, _ = moderator("board.view_report")
    queue = reverse("admin:board_report_changelist")

    def href(report):
        return reverse("admin:board_report_change", args=[report.pk])

    default = staff.get(queue).content.decode()
    assert href(pending) in default and href(comment) in default
    assert href(reviewed) not in default
    assert href(reviewed) in staff.get(queue, {"review_state": "all"}).content.decode()
    filtered = staff.get(queue, {"target_kind__exact": "comment"}).content.decode()
    assert href(comment) in filtered and href(pending) not in filtered


@pytest.mark.parametrize("kind", ["channel_message", "direct_message"])
def test_report_only_staff_cannot_read_search_or_act_on_chat_evidence(kind):
    report = evidence(kind, 123, body="Confidential chat evidence")
    staff, user = moderator("board.view_report", "board.change_report")
    queue = reverse("admin:board_report_changelist")
    detail = reverse("admin:board_report_change", args=[report.pk])
    for params in ({}, {"target_kind__exact": kind}, {"q": "Confidential"}):
        response = staff.get(queue, params)
        assert response.status_code == 200
        assert detail not in response.content.decode()
        assert "Confidential chat evidence" not in response.content.decode()
    response = staff.get(detail)
    assert response.status_code in {302, 403, 404}
    assert "Confidential chat evidence" not in response.content.decode()
    action(staff, "report", "mark_reviewed", report.pk)
    report.refresh_from_db()
    assert report.reviewed_at is None
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="board", codename="view_chat_report")
    )
    response = staff.get(detail)
    assert response.status_code == 200
    assert "Confidential chat evidence" in response.content.decode()
    delete_permission = "delete_message" if kind == "channel_message" else "delete_directmessage"
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="communities", codename=delete_permission)
    )
    action(staff, "report", "hide_targets", report.pk)
    report.refresh_from_db()
    assert report.reviewed_at is None


@pytest.mark.parametrize("kind", ["review", "channel_message", "direct_message"])
def test_mark_reviewed_keeps_reports_without_target_permission_pending(kind):
    allowed = evidence("post", 101)
    denied = evidence(kind, 102)
    staff, user = moderator(
        "board.view_report", "board.change_report", "board.view_chat_report", "board.change_post"
    )
    response = action(staff, "report", "mark_reviewed", allowed.pk, denied.pk)

    allowed.refresh_from_db()
    denied.refresh_from_db()
    assert allowed.reviewed_at is not None and allowed.reviewed_by_id == user.pk
    assert denied.reviewed_at is None and denied.reviewed_by_id is None
    queue = staff.get(response["Location"]).content.decode()
    assert "Skipped 1 report(s) without permission" in queue
    assert reverse("admin:board_report_change", args=[denied.pk]) in queue
    assert reverse("admin:board_report_change", args=[allowed.pk]) not in queue


def test_missing_report_target_can_be_resolved_without_erasing_evidence():
    report = evidence("post", 999999)
    staff, _ = moderator("board.view_report", "board.change_report", "board.change_post")
    action(staff, "report", "hide_targets", report.pk)
    report.refresh_from_db()
    assert report.reviewed_at is not None
    assert report.target_body == "Original evidence"


def test_report_actions_hide_the_exact_target_and_restore_only_authorized_chat(
    account_client, spot
):
    _, account = account_client()
    shared_id = 50001
    post = Post.objects.create(
        pk=shared_id,
        kind="question",
        title="Board post",
        body="Board body",
        author_kind="guest",
        author_guest_id="owner",
        author_name="Owner",
    )
    comment = Comment.objects.create(
        pk=shared_id,
        post=post,
        body="Board comment",
        author_kind="guest",
        author_guest_id="owner",
        author_name="Owner",
    )
    review = Review.objects.create(
        pk=shared_id, spot=spot, author=account, rating=4, body="Review body"
    )
    community = Community.objects.create(name="Moderation test")
    channel = Channel.objects.create(community=community, name="general")
    poll = Poll.objects.create(options=["Yes", "No"])
    message = Message.objects.create(
        pk=shared_id,
        channel=channel,
        guest_id="owner",
        author_name="Owner",
        content="Channel body",
        pinned_at=timezone.now(),
        poll=poll,
        file_name="private.txt",
        file_bytes=b"private file",
        mentions=["guest:owner"],
    )
    conversation = DirectConversation.objects.create(
        pair_key="moderation-pair",
        first_key="guest:owner",
        second_key="guest:other",
        first_name="Owner",
        second_name="Other",
    )
    direct = DirectMessage.objects.create(
        pk=shared_id,
        conversation=conversation,
        sender_key="guest:owner",
        author_name="Owner",
        content="DM body",
        pinned_at=timezone.now(),
        file_name="private.txt",
        file_bytes=b"private",
    )
    reports = {
        kind: evidence(kind, shared_id, body=f"Stored {kind} evidence")
        for kind in Report.TargetKind.values
    }
    staff, user = moderator(
        "board.view_report",
        "board.change_report",
        "board.view_chat_report",
        "board.change_post",
        "board.change_comment",
        "spots.change_review",
        "communities.change_message",
        "communities.change_directmessage",
    )
    action(staff, "report", "hide_targets", reports["channel_message"].pk)
    message.refresh_from_db()
    direct.refresh_from_db()
    post.refresh_from_db()
    comment.refresh_from_db()
    review.refresh_from_db()
    assert message.hidden_at is not None and message.deleted_at is None
    assert message.content == "Channel body" and message.pinned_at is not None
    assert message.file_name == "private.txt" and message.file_bytes == b"private file"
    assert message.mentions == ["guest:owner"] and message.poll_id == poll.pk
    assert direct.content == "DM body" and direct.hidden_at is None
    assert post.hidden_at is None and comment.hidden_at is None and review.hidden_at is None
    for kind in ("post", "comment", "review", "direct_message"):
        action(staff, "report", "hide_targets", reports[kind].pk)
    post.refresh_from_db()
    comment.refresh_from_db()
    review.refresh_from_db()
    direct.refresh_from_db()
    assert post.hidden_at is not None and post.body == "Board body"
    assert comment.hidden_at is not None and comment.body == "Board comment"
    assert review.hidden_at is not None and review.body == "Review body"
    assert direct.hidden_at is not None and direct.deleted_at is None
    assert direct.content == "DM body" and direct.file_bytes == b"private"
    channel_permission = Permission.objects.get(
        content_type__app_label="communities", codename="change_message"
    )
    user.user_permissions.remove(channel_permission)
    response = action(
        staff,
        "report",
        "restore_chat_targets",
        reports["channel_message"].pk,
        reports["direct_message"].pk,
        include_reviewed=True,
    )
    notice = staff.get(response["Location"])
    assert b"Skipped 1 report(s) without permission" in notice.content
    assert b"Restored 1 hidden message(s)." in notice.content
    history = staff.get(reverse("admin:board_report_history", args=[reports["direct_message"].pk]))
    [(actor, detail)] = [
        (entry.user_id, entry.get_change_message()) for entry in history.context["action_list"]
    ]
    assert actor == user.pk
    assert detail == "Restored the reported message."
    direct.refresh_from_db()
    message.refresh_from_db()
    assert direct.hidden_at is None and direct.pinned_at is not None
    assert message.hidden_at is not None
    user.user_permissions.add(channel_permission)
    action(
        staff,
        "report",
        "restore_chat_targets",
        reports["channel_message"].pk,
        include_reviewed=True,
    )
    message.refresh_from_db()
    assert message.hidden_at is None and message.poll_id == poll.pk
    assert message.content == "Channel body" and message.file_bytes == b"private file"
    assert Report.objects.count() == 5
    for kind, report in reports.items():
        report.refresh_from_db()
        assert report.target_body == f"Stored {kind} evidence"
        assert report.reviewed_at is not None
