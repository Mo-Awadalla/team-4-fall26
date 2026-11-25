"""Admin registration for accounts.

Read-mostly: the email, its verification and the username belong to Auth0 and
are overwritten from the next access token, so editing them here would not
stick.
"""

from __future__ import annotations

from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied

from .models import Account


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = (
        "username",
        "email",
        "email_verified",
        "account_type",
        "is_active",
        "business_name",
        "created_at",
    )
    list_filter = ("account_type", "email_verified", "user__is_active")
    list_select_related = ("user",)
    search_fields = ("username", "email", "business_name", "user__username")
    ordering = ("-created_at",)
    readonly_fields = (
        "user",
        "email",
        "email_verified",
        "username",
        "account_type",
        "is_active",
        "created_at",
        "updated_at",
    )
    actions = ("suspend_accounts", "reactivate_accounts")

    def has_add_permission(self, request):
        return False

    @admin.display(boolean=True, ordering="user__is_active", description="Active")
    def is_active(self, account):
        return account.user.is_active

    def has_change_activity_permission(self, request):
        return request.user.has_perm("accounts.change_account_activity")

    def _set_activity(self, request, queryset, *, active):
        if not self.has_change_activity_permission(request):
            raise PermissionDenied
        changed = (
            get_user_model()
            .objects.filter(
                pk__in=queryset.values("user_id"),
                is_staff=False,
                is_superuser=False,
                is_active=not active,
            )
            .exclude(pk=request.user.pk)
            .update(is_active=active)
        )
        state = "reactivated" if active else "suspended"
        self.message_user(
            request,
            f"{changed} account(s) {state}. Staff accounts and your account are excluded.",
            messages.SUCCESS,
        )

    @admin.action(description="Suspend selected accounts", permissions=["change_activity"])
    def suspend_accounts(self, request, queryset):
        self._set_activity(request, queryset, active=False)

    @admin.action(description="Reactivate selected accounts", permissions=["change_activity"])
    def reactivate_accounts(self, request, queryset):
        self._set_activity(request, queryset, active=True)
