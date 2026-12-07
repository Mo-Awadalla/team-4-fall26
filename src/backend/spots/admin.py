from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest
from django.template.response import TemplateResponse
from django.utils import timezone

from .models import ListingStatus, Review, StudySpot
from .serializers import ListingSerializer


def listing_snapshot(spot: StudySpot) -> dict[str, Any]:
    return {
        "id": spot.pk,
        "owner": spot.owner_id,
        "fields": {name: getattr(spot, name) for name in ListingSerializer.Meta.fields},
    }


@admin.register(StudySpot)
class StudySpotAdmin(admin.ModelAdmin):
    list_display = ("name", "listing_status", "category", "neighborhood", "borough", "university")
    list_filter = ("listing_status", "borough", "category")
    search_fields = ("name", "neighborhood", "university", "address")
    ordering = ("name", "id")
    readonly_fields = tuple(field.name for field in StudySpot._meta.fields)
    actions = ("approve_listings",)

    @admin.action(description="Review selected pending listings", permissions=["change"])
    def approve_listings(self, request: HttpRequest, queryset):
        if not self.has_change_permission(request):
            raise PermissionDenied
        pending = queryset.filter(owner__isnull=False, listing_status=ListingStatus.PENDING)
        if request.POST.get("confirm_approval"):
            try:
                observed = signing.loads(
                    request.POST.get("approval_snapshot", ""), salt="spots.listing-approval"
                )
            except signing.BadSignature as error:
                raise PermissionDenied(
                    "The approval decision is invalid. Review the listings again."
                ) from error
            if observed["user"] != request.user.pk:
                raise PermissionDenied
            with transaction.atomic():
                listings = list(pending.select_for_update().order_by("pk"))
                snapshots = [listing_snapshot(spot) for spot in listings]
                if not snapshots or snapshots != observed["listings"]:
                    self.message_user(
                        request,
                        "No listings approved. A listing changed since review. "
                        "Review the current details again.",
                        level="error",
                    )
                    return None
                pending.update(listing_status=ListingStatus.APPROVED)
                for spot in listings:
                    self.log_change(request, spot, "Approved the reviewed listing.")
            self.message_user(request, f"Approved {len(listings)} listing(s).")
            return None
        snapshots = [listing_snapshot(spot) for spot in pending.order_by("pk")]
        if not snapshots:
            self.message_user(request, "Select at least one pending business listing.")
            return None
        return TemplateResponse(
            request,
            "admin/spots/approve_listings.html",
            {
                **self.admin_site.each_context(request),
                "title": "Review pending listings",
                "opts": self.model._meta,
                "listings": snapshots,
                "action_checkbox_name": ACTION_CHECKBOX_NAME,
                "approval_snapshot": signing.dumps(
                    {"user": request.user.pk, "listings": snapshots},
                    salt="spots.listing-approval",
                ),
            },
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return obj is None and super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ("id", "spot", "author", "rating", "hidden_at", "created_at")
    list_filter = ("hidden_at",)
    search_fields = ("spot__name", "author__username", "body")
    readonly_fields = tuple(field.name for field in Review._meta.fields)
    actions = ("hide_reviews", "restore_reviews")

    @admin.action(description="Hide selected visible reviews", permissions=["change"])
    def hide_reviews(self, request: HttpRequest, queryset) -> None:
        if not self.has_change_permission(request):
            raise PermissionDenied
        count = queryset.filter(hidden_at__isnull=True).update(hidden_at=timezone.now())
        self.message_user(request, f"Hid {count} review(s).")

    @admin.action(description="Restore selected hidden reviews", permissions=["change"])
    def restore_reviews(self, request: HttpRequest, queryset) -> None:
        if not self.has_change_permission(request):
            raise PermissionDenied
        count = queryset.filter(hidden_at__isnull=False).update(hidden_at=None)
        self.message_user(request, f"Restored {count} review(s).")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return obj is None and super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
