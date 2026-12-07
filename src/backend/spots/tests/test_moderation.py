from __future__ import annotations

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory
from django.urls import include, path
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Account, AccountType, Favourite, StudentProfile
from board.models import Report
from spots.admin import ReviewAdmin, StudySpotAdmin
from spots.models import ListingStatus, Review, ReviewReply, StudySpot

from .test_reviews import account, client_for, spot

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("studyspot.urls")),
]


@pytest.fixture
def admin_urls(settings):
    settings.ROOT_URLCONF = __name__


pytestmark = pytest.mark.django_db


@pytest.fixture
def student() -> Account:
    return account("auth0|moderation-student", username="reviewer")


@pytest.fixture
def owner() -> Account:
    return account("auth0|moderation-owner", AccountType.BUSINESS)


@pytest.fixture
def listing(owner: Account) -> StudySpot:
    return StudySpot.objects.create(
        id="listing:unreviewed",
        owner=owner,
        name="UnreviewedUnique Cafe",
        category="cafe",
        borough="Manhattan",
        latitude=40.73,
        longitude=-73.99,
        neighborhood="Private neighborhood",
        university="Private university",
        listing_status=ListingStatus.PENDING,
    )


@pytest.fixture
def library() -> StudySpot:
    return spot("facdb:moderation-library")


def staff_request(user, data=None):
    request = RequestFactory().post("/admin/spots/studyspot/", data=data or {})
    request.user = user
    request.session = {}
    request._messages = FallbackStorage(request)
    return request


def staff_with_permission(codename):
    user = get_user_model().objects.create_user(username=f"staff-{codename}", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename=codename, content_type__app_label="spots")
    )
    return user


@pytest.mark.usefixtures("admin_urls")
class TestListingApproval:
    def test_new_owned_spot_defaults_to_pending_and_imported_spot_stays_public(
        self, owner: Account
    ) -> None:
        owned = spot("listing:pending-by-default")
        StudySpot.objects.filter(pk=owned.pk).update(owner=owner)
        imported = spot("facdb:public")

        assert APIClient().get(f"/spots/{owned.pk}").status_code == 404
        response = APIClient().get(f"/spots/{imported.pk}")
        assert response.status_code == 200
        assert "listing_status" not in response.json()

    def test_pending_has_no_public_read_filter_distance_or_favourite_exposure(
        self, listing: StudySpot, library: StudySpot, student: Account
    ) -> None:
        client = APIClient()
        Favourite.objects.create(account=student, spot=listing)

        assert client.get(f"/spots/{listing.pk}").status_code == 404
        for url in [
            "/spots",
            "/spots?near_lat=40.73&near_lng=-73.99",
            "/spots/search?q=UnreviewedUnique",
        ]:
            response = client.get(url)
            assert response.status_code == 200
            assert listing.pk not in [item["id"] for item in response.json()["items"]]
        facets = client.get("/spots/facets").json()
        assert facets["categories"] == [{"value": library.category, "count": 1}]
        assert facets["universities"] == []
        assert client.get("/spots?near_neighborhood=Private%20neighborhood").status_code == 422
        assert client_for(student).get("/favourites").json()["pagination"]["total"] == 0
        assert client_for(student).put(f"/favourites/{listing.pk}").status_code == 404
        assert Favourite.objects.filter(account=student, spot=listing).exists()

    def test_pending_cannot_be_used_by_review_routes(
        self, listing: StudySpot, student: Account, owner: Account
    ) -> None:
        review = Review.objects.create(spot=listing, author=student, rating=4)
        base = f"/spots/{listing.pk}/reviews"
        assert APIClient().get(base).status_code == 404
        assert client_for(student).get(f"{base}/viewer").status_code == 404
        assert client_for(student).post(base, {"rating": 3}, format="json").status_code == 404
        assert (
            client_for(student).patch(f"{base}/mine", {"rating": 5}, format="json").status_code
            == 404
        )
        assert client_for(student).delete(f"{base}/mine").status_code == 404
        assert (
            client_for(owner)
            .put(f"{base}/{review.pk}/reply", {"body": "Reply"}, format="json")
            .status_code
            == 404
        )
        assert (
            client_for(student)
            .post(f"{base}/{review.pk}/reports", {"reason": "Concern"}, format="json")
            .status_code
            == 404
        )
        assert not Report.objects.exists()

    def test_approval_requires_reviewed_facts_and_preserves_unchanged_patches(
        self, listing: StudySpot, owner: Account
    ) -> None:
        moderator = staff_with_permission("change_studyspot")
        queue = StudySpotAdmin(StudySpot, admin.site)
        selected = StudySpot.objects.filter(pk=listing.pk)
        page = queue.approve_listings(staff_request(moderator), selected)
        assert listing.name in page.rendered_content
        assert "Private neighborhood" in page.rendered_content
        assert APIClient().get(f"/spots/{listing.pk}").status_code == 404

        result = queue.approve_listings(
            staff_request(
                moderator,
                {
                    "confirm_approval": "1",
                    "approval_snapshot": page.context_data["approval_snapshot"],
                },
            ),
            selected,
        )
        assert result is None
        assert APIClient().get(f"/spots/{listing.pk}").status_code == 200
        assert "listing_status" not in APIClient().get(f"/spots/{listing.pk}").json()
        assert client_for(owner).get("/listings").json()["items"][0]["listing_status"] == "approved"

        for body in [{}, {"name": listing.name}, {"borough": "manhattan"}]:
            response = client_for(owner).patch(f"/listings/{listing.pk}", body, format="json")
            assert response.status_code == 200
            assert response.json()["listing_status"] == "approved"
        changed = client_for(owner).patch(
            f"/listings/{listing.pk}", {"name": "Updated cafe"}, format="json"
        )
        assert changed.status_code == 200
        assert changed.json()["listing_status"] == "pending"
        assert APIClient().get(f"/spots/{listing.pk}").status_code == 404

    def test_owner_edit_invalidates_the_staff_observed_approval(
        self, listing: StudySpot, owner: Account
    ) -> None:
        moderator = staff_with_permission("change_studyspot")
        queue = StudySpotAdmin(StudySpot, admin.site)
        selected = StudySpot.objects.filter(pk=listing.pk)
        page = queue.approve_listings(staff_request(moderator), selected)
        client_for(owner).patch(
            f"/listings/{listing.pk}", {"opening_hours": "Mo-Fr 09:00-16:00"}, format="json"
        )

        request = staff_request(
            moderator,
            {"confirm_approval": "1", "approval_snapshot": page.context_data["approval_snapshot"]},
        )
        queue.approve_listings(request, selected)

        listing.refresh_from_db()
        assert listing.listing_status == ListingStatus.PENDING
        assert APIClient().get(f"/spots/{listing.pk}").status_code == 404
        assert any("changed since review" in str(message) for message in request._messages)

    def test_approval_needs_model_permission_and_rejects_a_tampered_decision(
        self, listing: StudySpot
    ) -> None:
        queue = StudySpotAdmin(StudySpot, admin.site)
        user = get_user_model().objects.create_user(username="staff-no-permission", is_staff=True)
        selected = StudySpot.objects.filter(pk=listing.pk)
        with pytest.raises(PermissionDenied):
            queue.approve_listings(staff_request(user), selected)
        moderator = staff_with_permission("change_studyspot")
        with pytest.raises(PermissionDenied):
            queue.approve_listings(
                staff_request(
                    moderator, {"confirm_approval": "1", "approval_snapshot": "not-signed"}
                ),
                selected,
            )
        client = APIClient()
        client.force_login(moderator)
        changed = client.post(
            f"/admin/spots/studyspot/{listing.pk}/change/",
            {"name": "Unreviewed staff edit", "listing_status": "approved"},
        )
        assert changed.status_code == 403
        listing.refresh_from_db()
        assert listing.listing_status == ListingStatus.PENDING
        assert listing.name == "UnreviewedUnique Cafe"

    def test_pending_profile_spot_cannot_leak_through_directory_or_distance(
        self, listing: StudySpot, student: Account
    ) -> None:
        StudentProfile.objects.create(
            account=student, study_spot_id=listing.pk, visible_fields=["study_spot_id"]
        )
        reader = client_for(account("auth0|directory-reader", username="reader"))

        profile = reader.get("/people/reviewer").json()
        assert "study_spot_id" not in profile
        assert profile["study_spot"] is None
        assert reader.get("/people", {"spot": listing.pk}).json()["items"] == []
        assert (
            reader.get("/people", {"latitude": "40.73", "longitude": "-73.99"}).json()["items"]
            == []
        )
        assert (
            client_for(student)
            .put("/people/me", {"study_spot_id": listing.pk}, format="json")
            .status_code
            == 422
        )


class TestHiddenReviews:
    def test_hidden_review_is_private_excluded_from_summary_and_cannot_be_republished(
        self, library: StudySpot, student: Account
    ) -> None:
        hidden = Review.objects.create(
            spot=library, author=student, rating=1, body="Hidden evidence", hidden_at=timezone.now()
        )
        Review.objects.create(spot=library, author=account("auth0|visible-reviewer"), rating=5)
        response = APIClient().get(f"/spots/{library.pk}/reviews").json()
        assert [item["rating"] for item in response["items"]] == [5]
        assert response["summary"]["average_rating"] == 5
        assert response["pagination"]["total"] == 1
        client = client_for(student)
        own = client.get(f"/spots/{library.pk}/reviews/viewer").json()["own_review"]
        assert own["hidden_at"] is not None
        assert own["body"] == "Hidden evidence"
        assert (
            client.patch(
                f"/spots/{library.pk}/reviews/mine", {"body": "Republished"}, format="json"
            ).status_code
            == 403
        )
        assert (
            client.post(f"/spots/{library.pk}/reviews", {"rating": 5}, format="json").status_code
            == 409
        )
        hidden.refresh_from_db()
        assert hidden.body == "Hidden evidence"
        assert client.delete(f"/spots/{library.pk}/reviews/mine").status_code == 204
        assert not Review.objects.filter(pk=hidden.pk).exists()

    def test_owner_cannot_reply_to_or_modify_a_hidden_review(
        self, listing: StudySpot, student: Account, owner: Account
    ) -> None:
        StudySpot.objects.filter(pk=listing.pk).update(listing_status=ListingStatus.APPROVED)
        hidden = Review.objects.create(
            spot=listing, author=student, rating=2, hidden_at=timezone.now()
        )
        reply = ReviewReply.objects.create(review=hidden, body="Existing reply")
        url = f"/spots/{listing.pk}/reviews/{hidden.pk}/reply"
        assert client_for(owner).put(url, {"body": "Changed"}, format="json").status_code == 404
        assert client_for(owner).delete(url).status_code == 404
        reply.refresh_from_db()
        assert reply.body == "Existing reply"

    def test_restore_requires_permission_and_makes_the_review_editable_again(
        self, library: StudySpot, student: Account
    ) -> None:
        review = Review.objects.create(spot=library, author=student, rating=4)
        selected = Review.objects.filter(pk=review.pk)
        queue = ReviewAdmin(Review, admin.site)
        moderator = staff_with_permission("change_review")
        request = staff_request(moderator)
        queue.hide_reviews(request, selected)
        review.refresh_from_db()
        hidden_at = review.hidden_at
        queue.hide_reviews(request, selected)
        review.refresh_from_db()
        assert review.hidden_at == hidden_at
        denied = get_user_model().objects.create_user(
            username="review-staff-no-permission", is_staff=True
        )
        with pytest.raises(PermissionDenied):
            queue.restore_reviews(staff_request(denied), selected)
        queue.restore_reviews(request, selected)
        assert APIClient().get(f"/spots/{library.pk}/reviews").json()["pagination"]["total"] == 1
        assert (
            client_for(student)
            .patch(f"/spots/{library.pk}/reviews/mine", {"rating": 5}, format="json")
            .status_code
            == 200
        )


class TestReviewReporting:
    def test_account_report_is_private_idempotent_and_keeps_the_original_evidence(
        self, library: StudySpot, student: Account
    ) -> None:
        review = Review.objects.create(
            spot=library, author=student, rating=2, body="Original review"
        )
        reporter = client_for(account("auth0|reporter", username="reporter"))
        url = f"/spots/{library.pk}/reviews/{review.pk}/reports"
        response = reporter.post(url, {"reason": "Contains harassment"}, format="json")
        assert response.status_code == 201
        assert {"private", "no-store"} <= set(response["Cache-Control"].split(", "))
        assert response.json() == {"reported": True}
        review.body = "Edited later"
        review.save(update_fields=["body"])
        assert reporter.post(url, {"reason": "Retry reason"}, format="json").status_code == 200
        report = Report.objects.get()
        assert report.target_kind == Report.TargetKind.REVIEW
        assert report.target_author_user_id == student.user_id
        assert report.reason == "Contains harassment"
        assert report.target_body == "rating: 2/5\n\nOriginal review"
        review.delete()
        report.refresh_from_db()
        assert report.target_body.endswith("Original review")

    def test_established_guest_needs_csrf_and_cannot_be_created_by_target_id(
        self, library: StudySpot, student: Account, settings
    ) -> None:
        settings.CHAT_GUEST_ACCESS = True
        review = Review.objects.create(spot=library, author=student, rating=3)
        url = f"/spots/{library.pk}/reviews/{review.pk}/reports"
        client = APIClient(enforce_csrf_checks=True)
        assert client.post(url, {"reason": "Concern"}, format="json").status_code == 403
        client.get("/board/access")
        assert client.post(url, {"reason": "Concern"}, format="json").status_code == 403
        client.credentials(HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)
        assert client.post(url, {"reason": "Concern"}, format="json").status_code == 201
        assert client.post(url, {"reason": "Concern"}, format="json").status_code == 200
        stranger = APIClient(enforce_csrf_checks=True)
        stranger.cookies["csrftoken"] = client.cookies["csrftoken"].value
        stranger.credentials(HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)
        assert stranger.post(url, {"reason": "Concern"}, format="json").status_code == 401
        assert Report.objects.count() == 1

    @pytest.mark.parametrize("target", ["hidden", "wrong-spot", "missing"])
    def test_only_matching_visible_reviews_can_be_reported(
        self, library: StudySpot, student: Account, target: str
    ) -> None:
        review = Review.objects.create(spot=library, author=student, rating=4)
        review_id = review.pk
        spot_id = library.pk
        if target == "hidden":
            review.hidden_at = timezone.now()
            review.save(update_fields=["hidden_at"])
        elif target == "wrong-spot":
            spot_id = spot("facdb:another").pk
        else:
            review_id += 100
        response = client_for(student).post(
            f"/spots/{spot_id}/reviews/{review_id}/reports", {"reason": "Concern"}, format="json"
        )
        assert response.status_code == 404
        assert "no-store" in response["Cache-Control"]
        assert not Report.objects.exists()

    @pytest.mark.parametrize(
        "body", [{}, {"reason": " "}, {"reason": "x" * 2001}, {"reason": "Concern", "target_id": 1}]
    )
    def test_report_reason_is_the_only_accepted_json(
        self, library: StudySpot, student: Account, body
    ) -> None:
        review = Review.objects.create(spot=library, author=student, rating=4)
        response = client_for(student).post(
            f"/spots/{library.pk}/reviews/{review.pk}/reports", body, format="json"
        )
        assert response.status_code == 422
        assert not Report.objects.exists()

    def test_active_unfinished_account_can_report_but_suspended_account_cannot(
        self, library: StudySpot, student: Account
    ) -> None:
        review = Review.objects.create(spot=library, author=student, rating=4)
        unfinished = account("auth0|unfinished-report", "")
        url = f"/spots/{library.pk}/reviews/{review.pk}/reports"
        assert (
            client_for(unfinished).post(url, {"reason": "Concern"}, format="json").status_code
            == 201
        )
        unfinished.user.is_active = False
        unfinished.user.save(update_fields=["is_active"])
        assert (
            client_for(unfinished).post(url, {"reason": "Concern"}, format="json").status_code
            == 403
        )
        assert Report.objects.count() == 1
