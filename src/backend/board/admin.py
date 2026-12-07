from django.contrib import admin, messages
from django.db import transaction
from django.utils import timezone

from communities.models import DirectMessage, Message
from spots.models import Review

from .models import Comment, Post, Report

AUTHOR_FIELDS = (
    "author_account",
    "author_guest_id",
    "author_kind",
    "author_name",
    "created_at",
    "updated_at",
    "hidden_at",
)


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "kind", "author_name", "is_pinned", "hidden_at", "created_at")
    list_filter = ("hidden_at", "is_pinned", "kind", "author_kind")
    search_fields = ("title", "body", "author_name")
    readonly_fields = (*AUTHOR_FIELDS, "kind", "title", "body", "is_pinned")
    actions = ("hide_selected", "restore_selected", "pin_selected", "unpin_selected")

    def has_add_permission(self, request):
        return False

    @admin.action(description="Hide selected posts", permissions=["change"])
    def hide_selected(self, request, queryset):
        queryset.filter(hidden_at__isnull=True).update(hidden_at=timezone.now(), is_pinned=False)

    @admin.action(description="Restore selected posts", permissions=["change"])
    def restore_selected(self, request, queryset):
        queryset.update(hidden_at=None)

    @admin.action(description="Pin selected posts", permissions=["change"])
    def pin_selected(self, request, queryset):
        queryset.filter(hidden_at__isnull=True).update(is_pinned=True)

    @admin.action(description="Unpin selected posts", permissions=["change"])
    def unpin_selected(self, request, queryset):
        queryset.update(is_pinned=False)


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("id", "post", "author_name", "hidden_at", "created_at")
    list_filter = ("hidden_at", "author_kind")
    search_fields = ("body", "author_name")
    readonly_fields = (*AUTHOR_FIELDS, "post", "body")
    list_select_related = ("post",)
    actions = ("hide_selected", "restore_selected")

    def has_add_permission(self, request):
        return False

    @admin.action(description="Hide selected comments", permissions=["change"])
    def hide_selected(self, request, queryset):
        queryset.filter(hidden_at__isnull=True).update(hidden_at=timezone.now())

    @admin.action(description="Restore selected comments", permissions=["change"])
    def restore_selected(self, request, queryset):
        queryset.update(hidden_at=None)


class ReviewStateFilter(admin.SimpleListFilter):
    title = "review state"
    parameter_name = "review_state"

    def lookups(self, request, model_admin):
        return [("pending", "Pending"), ("reviewed", "Reviewed"), ("all", "All")]

    def choices(self, changelist):
        selected = self.value() or "pending"
        for value, label in self.lookup_choices:
            yield {
                "selected": selected == value,
                "query_string": changelist.get_query_string({self.parameter_name: value}),
                "display": label,
            }

    def queryset(self, request, queryset):
        if self.value() == "all":
            return queryset
        return queryset.filter(reviewed_at__isnull=self.value() != "reviewed")


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ("id", "target_kind", "target_id", "created_at", "reviewed_at")
    list_filter = (ReviewStateFilter, "target_kind")
    search_fields = ("target_title", "target_body", "reason")
    readonly_fields = tuple(field.name for field in Report._meta.fields)
    actions = ("hide_targets", "restore_chat_targets", "mark_reviewed")
    chat_targets = {
        Report.TargetKind.CHANNEL_MESSAGE: Message,
        Report.TargetKind.DIRECT_MESSAGE: DirectMessage,
    }
    target_permissions = {
        Report.TargetKind.POST: "board.change_post",
        Report.TargetKind.COMMENT: "board.change_comment",
        Report.TargetKind.REVIEW: "spots.change_review",
        Report.TargetKind.CHANNEL_MESSAGE: "communities.change_message",
        Report.TargetKind.DIRECT_MESSAGE: "communities.change_directmessage",
    }

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not request.user.has_perm("board.view_chat_report"):
            queryset = queryset.exclude(target_kind__in=self.chat_targets)
        return queryset

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) and self.can_view_evidence(request, obj)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and self.can_view_evidence(request, obj)

    def can_view_evidence(self, request, obj):
        return (
            obj is None
            or obj.target_kind not in self.chat_targets
            or request.user.has_perm("board.view_chat_report")
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def can_moderate(self, request, report):
        return self.can_view_evidence(request, report) and request.user.has_perm(
            self.target_permissions[report.target_kind]
        )

    @admin.action(description="Hide reported content and mark reviewed", permissions=["change"])
    def hide_targets(self, request, queryset):
        denied = 0
        for report in queryset:
            if not self.can_moderate(request, report):
                denied += 1
                continue
            with transaction.atomic():
                self.hide_target(report)
                Report.objects.filter(pk=report.pk, reviewed_at__isnull=True).update(
                    reviewed_at=timezone.now(), reviewed_by=request.user
                )
        self.warn_denied(request, denied)

    def warn_denied(self, request, denied):
        if denied:
            self.message_user(
                request,
                f"Skipped {denied} report(s) without permission to moderate their target.",
                level=messages.WARNING,
            )

    def hide_target(self, report):
        if report.target_kind == Report.TargetKind.POST:
            Post.objects.filter(pk=report.target_id, hidden_at__isnull=True).update(
                hidden_at=timezone.now(), is_pinned=False
            )
        elif report.target_kind == Report.TargetKind.COMMENT:
            Comment.objects.filter(pk=report.target_id, hidden_at__isnull=True).update(
                hidden_at=timezone.now()
            )
        elif report.target_kind == Report.TargetKind.REVIEW:
            Review.objects.filter(pk=report.target_id, hidden_at__isnull=True).update(
                hidden_at=timezone.now()
            )
        else:
            self.chat_target(report).filter(hidden_at__isnull=True).update(hidden_at=timezone.now())

    def chat_target(self, report):
        return self.chat_targets[report.target_kind].objects.filter(
            pk=report.target_id, deleted_at__isnull=True
        )

    @admin.action(description="Restore reported messages", permissions=["change"])
    def restore_chat_targets(self, request, queryset):
        restored = denied = 0
        for report in queryset:
            if report.target_kind not in self.chat_targets:
                continue
            if not self.can_moderate(request, report):
                denied += 1
                continue
            with transaction.atomic():
                if self.chat_target(report).filter(hidden_at__isnull=False).update(hidden_at=None):
                    self.log_change(request, report, "Restored the reported message.")
                    restored += 1
        self.warn_denied(request, denied)
        self.message_user(request, f"Restored {restored} hidden message(s).")

    @admin.action(description="Mark selected reports reviewed", permissions=["change"])
    def mark_reviewed(self, request, queryset):
        pending = queryset.filter(reviewed_at__isnull=True)
        allowed_ids = []
        denied = 0
        for report in pending.only("target_kind").iterator():
            if self.can_moderate(request, report):
                allowed_ids.append(report.pk)
            else:
                denied += 1
        pending.filter(pk__in=allowed_ids).update(
            reviewed_at=timezone.now(), reviewed_by=request.user
        )
        self.warn_denied(request, denied)
