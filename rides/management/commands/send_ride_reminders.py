import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.whatsapp_otp import send_whatsapp_message
from notifications.models import Notification
from rides.models import RideBooking, RideReminder

REMINDER_LEAD_TIME = timedelta(minutes=30)
STALE_SEND_AFTER = timedelta(minutes=5)


def _format_reminder(booking, recipient_id):
    is_rider = recipient_id == booking.rider_id
    origin = booking.pickup_point if is_rider else booking.pool.origin
    destination = booking.drop_point if is_rider else booking.pool.destination
    departure_time = timezone.localtime(booking.pool.departure_time).strftime(
        "%I:%M %p"
    ).lstrip("0")
    ride_label = "Your ride" if is_rider else "Your hosted ride"
    return (
        f"Reminder: {ride_label} from {origin} to {destination} "
        f"is scheduled to start at {departure_time}."
    )


class Command(BaseCommand):
    help = "Notify both participants 30 minutes before a confirmed ride."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Check for due reminders every minute until interrupted.",
        )

    def handle(self, *args, **options):
        if options["loop"]:
            while True:
                self.send_due_reminders()
                time.sleep(60)
        else:
            self.send_due_reminders()

    def send_due_reminders(self):
        now = timezone.now()
        booking_ids = list(
            RideBooking.objects.filter(
                status="confirmed",
                pool__departure_time__gt=now,
                pool__departure_time__lte=now + REMINDER_LEAD_TIME,
            ).values_list("id", flat=True)
        )
        created_count = 0

        for booking_id in booking_ids:
            with transaction.atomic():
                booking = (
                    RideBooking.objects.select_for_update()
                    .select_related("rider", "pool", "pool__host")
                    .filter(
                        id=booking_id,
                        status="confirmed",
                        pool__departure_time__gt=now,
                        pool__departure_time__lte=now + REMINDER_LEAD_TIME,
                    )
                    .first()
                )
                if booking is None:
                    continue

                for recipient in (booking.rider, booking.pool.host):
                    reminder, created = RideReminder.objects.get_or_create(
                        booking=booking,
                        recipient=recipient,
                    )
                    if not created:
                        continue

                    created_count += 1
                    is_rider = recipient.pk == booking.rider_id
                    message = _format_reminder(booking, recipient.pk)
                    link_url = "/commutes/" if is_rider else "/dashboard/?role=owner"
                    Notification.objects.create(
                        user=recipient,
                        category="booking",
                        title="Upcoming ride reminder",
                        message=message,
                        link_url=link_url,
                    )

        sent_count = 0
        failed_count = 0
        now = timezone.now()
        due_reminders = RideReminder.objects.filter(
            booking__status="confirmed",
            booking__pool__departure_time__gt=now,
            booking__pool__departure_time__lte=now + REMINDER_LEAD_TIME,
            recipient__mobile_verified=True,
        ).filter(
            Q(whatsapp_status__in=("pending", "failed"))
            | Q(
                whatsapp_status="sending",
                whatsapp_last_attempt_at__lt=now - STALE_SEND_AFTER,
            )
        )

        for reminder_id in due_reminders.values_list("id", flat=True):
            with transaction.atomic():
                reminder = (
                    RideReminder.objects.select_for_update()
                    .select_related("recipient", "booking__pool")
                    .filter(pk=reminder_id)
                    .first()
                )
                if reminder is None or reminder.whatsapp_status == "sent":
                    continue
                if (
                    reminder.whatsapp_status == "sending"
                    and reminder.whatsapp_last_attempt_at
                    and reminder.whatsapp_last_attempt_at >= now - STALE_SEND_AFTER
                ):
                    continue
                if not reminder.recipient.phone:
                    continue
                reminder.whatsapp_status = "sending"
                reminder.whatsapp_attempts += 1
                reminder.whatsapp_last_attempt_at = timezone.now()
                reminder.save(
                    update_fields=[
                        "whatsapp_status",
                        "whatsapp_attempts",
                        "whatsapp_last_attempt_at",
                    ]
                )
                booking = reminder.booking
                message = _format_reminder(booking, reminder.recipient_id)
                phone = reminder.recipient.phone

            delivered, error = send_whatsapp_message(phone, message)
            with transaction.atomic():
                reminder = RideReminder.objects.select_for_update().get(pk=reminder_id)
                reminder.whatsapp_status = "sent" if delivered else "failed"
                reminder.whatsapp_sent_at = timezone.now() if delivered else None
                reminder.whatsapp_error = "" if delivered else str(error or "Unknown delivery error")[:255]
                reminder.save(
                    update_fields=[
                        "whatsapp_status",
                        "whatsapp_sent_at",
                        "whatsapp_error",
                    ]
                )

            if delivered:
                sent_count += 1
            else:
                failed_count += 1
                self.stderr.write(
                    f"WhatsApp reminder {reminder_id} failed: {error or 'unknown error'}"
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Created {created_count} in-app reminders; "
                f"sent {sent_count} WhatsApp reminders; "
                f"{failed_count} WhatsApp attempts failed."
            )
        )
