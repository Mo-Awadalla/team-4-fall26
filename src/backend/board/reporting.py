from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response

from .identity import AccountWriter, reporter_stamp, viewer_for
from .models import Report
from .serializers import ReportWriteSerializer


def file_report(
    request: Request,
    *,
    kind: str,
    target_id: int,
    title: str,
    body: str,
    author_name: str,
    author_kind: str,
    author_user_id: int | None,
) -> Response:
    serializer = ReportWriteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    viewer = viewer_for(request)
    user = request.user
    if getattr(user, "is_authenticated", False):
        if not user.is_active:
            raise PermissionDenied("This account is suspended.")
        identity = Q(reporter_user_id=user.pk)
        if isinstance(viewer.writer, AccountWriter):
            stamp = reporter_stamp(viewer.writer)
            identity |= Q(reporter_account=viewer.writer.account)
        else:
            stamp = {
                "reporter_account": None,
                "reporter_guest_id": "",
                "reporter_kind": Report.ReporterKind.USER,
                "reporter_name": user.get_username(),
            }
        stamp["reporter_user_id"] = user.pk
    else:
        writer = viewer.require_writer()
        stamp = reporter_stamp(writer)
        identity = Q(
            reporter_kind=stamp["reporter_kind"],
            reporter_guest_id=stamp["reporter_guest_id"],
        )
    if author_user_id is not None:
        author_user_id = (
            get_user_model().objects.filter(pk=author_user_id).values_list("pk", flat=True).first()
        )
    _, created = Report.objects.filter(identity).get_or_create(
        target_kind=kind,
        target_id=target_id,
        defaults={
            **stamp,
            "reason": serializer.validated_data["reason"],
            "target_title": title[:160],
            "target_body": body,
            "target_author_kind": author_kind,
            "target_author_name": author_name[:200],
            "target_author_user_id": author_user_id,
        },
    )
    return Response({"reported": True}, status=201 if created else 200)
