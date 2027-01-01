from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.whatsapp_otp import send_whatsapp_message
from .models import Notification, WhatsAppDelivery

MAX_WHATSAPP_ATTEMPTS = 5
STALE_DELIVERY_AFTER = timedelta(minutes=5)


def notify_staff_admins(*, category, title, message, link_url="/admin-panel/", exclude_user_id=None):
    """Create in-app Admin Console pop-up notifications for all active staff admins."""
    User = get_user_model()
    qs = User.objects.filter(is_staff=True, is_active=True)
    if exclude_user_id is not None:
        qs = qs.exclude(id=exclude_user_id)
    for admin_user in qs:
        Notification.objects.create(
            user=admin_user,
            category=category,
            title=title,
            message=message,
            link_url=link_url,
        )


def create_user_notification(*, user, category, title, message, link_url):
    with transaction.atomic():
        notification = Notification.objects.create(
            user=user,
            category=category,
            title=title,
            message=message,
            link_url=link_url,
        )
        if user.mobile_verified and user.phone.strip():
            WhatsAppDelivery.objects.create(notification=notification)
    return notification


def dispatch_pending_whatsapp_notifications(limit=100):
    now = timezone.now()
    delivery_ids = list(
        WhatsAppDelivery.objects.filter(
            notification__user__mobile_verified=True,
            notification__user__phone__gt="",
            attempts__lt=MAX_WHATSAPP_ATTEMPTS,
        )
        .filter(
            Q(status__in=("pending", "failed"))
            | Q(status="sending", last_attempt_at__lt=now - STALE_DELIVERY_AFTER)
        )
        .values_list("id", flat=True)[:limit]
    )
    sent_count = 0
    failed_count = 0

    for delivery_id in delivery_ids:
        with transaction.atomic():
            delivery = (
                WhatsAppDelivery.objects.select_for_update()
                .select_related("notification__user")
                .filter(pk=delivery_id)
                .first()
            )
            if delivery is None or delivery.status == "sent":
                continue
            if (
                delivery.status == "sending"
                and delivery.last_attempt_at
                and delivery.last_attempt_at >= now - STALE_DELIVERY_AFTER
            ):
                continue
            user = delivery.notification.user
            if not user.mobile_verified or not user.phone.strip():
                continue

            delivery.status = "sending"
            delivery.attempts += 1
            delivery.last_attempt_at = timezone.now()
            delivery.save(update_fields=["status", "attempts", "last_attempt_at"])
            text = f"*{delivery.notification.title}*\n{delivery.notification.message}".strip()
            if len(text) > 1000:
                text = f"{text[:997]}..."
            phone = user.phone

        delivered, error = send_whatsapp_message(phone, text)
        with transaction.atomic():
            delivery = WhatsAppDelivery.objects.select_for_update().get(pk=delivery_id)
            delivery.status = "sent" if delivered else "failed"
            delivery.sent_at = timezone.now() if delivered else None
            delivery.last_error = "" if delivered else str(error or "Unknown delivery error")[:255]
            delivery.save(update_fields=["status", "sent_at", "last_error"])

        if delivered:
            sent_count += 1
        else:
            failed_count += 1

    return {"sent": sent_count, "failed": failed_count}
