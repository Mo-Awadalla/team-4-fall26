from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from accounts.models import Account, AccountType

from .models import DirectMessage, DirectReaction, Message, Poll, Reaction


def snapshot_author_kind(user_id: int | None, *, guest: bool) -> str:
    if guest:
        return "guest"
    account_type = (
        Account.objects.filter(user_id=user_id).values_list("account_type", flat=True).first()
    )
    return account_type if account_type in AccountType.values else "account"


@transaction.atomic
def remove_message(message: Message | DirectMessage) -> None:
    messages = type(message).objects.filter(pk=message.pk)
    locked = (
        messages.select_related(None)
        .prefetch_related(None)
        .only("deleted_at", "hidden_at", "poll")
        .select_for_update(of=("self",))
        .get()
    )
    if locked.hidden_at:
        raise NotFound("Message unavailable.")
    messages.update(
        content="",
        deleted_at=locked.deleted_at or timezone.now(),
        pinned_at=None,
        file_name="",
        file_bytes=None,
        mentions=[],
        poll_id=None,
    )
    reactions = Reaction if isinstance(message, Message) else DirectReaction
    reactions.objects.filter(message_id=message.pk).delete()
    if locked.poll_id is not None:
        Poll.objects.filter(pk=locked.poll_id).delete()
