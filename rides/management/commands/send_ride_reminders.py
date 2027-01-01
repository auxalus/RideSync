import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from notifications.services import (
    create_user_notification,
    dispatch_pending_whatsapp_notifications,
)
from rides.models import RideBooking, RideReminder

REMINDER_LEAD_TIME = timedelta(minutes=30)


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
                    notification = create_user_notification(
                        user=recipient,
                        category="booking",
                        title="Upcoming ride reminder",
                        message=message,
                        link_url=link_url,
                    )
                    reminder.notification = notification
                    reminder.save(update_fields=["notification"])

        delivery_counts = dispatch_pending_whatsapp_notifications()

        self.stdout.write(
            self.style.SUCCESS(
                f"Created {created_count} in-app reminders; "
                f"sent {delivery_counts['sent']} WhatsApp notifications; "
                f"{delivery_counts['failed']} WhatsApp attempts failed."
            )
        )
