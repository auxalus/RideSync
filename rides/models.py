from decimal import Decimal
import re
from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Vehicle(models.Model):
    """Registered two-wheeler or commuter vehicle with RC, DL, and helmet verification."""

    VEHICLE_TYPE_CHOICES = [
        ("Scooter (Petrol)", "Scooter (Petrol)"),
        ("Electric Scooter (EV)", "Electric Scooter (EV)"),
        ("Electric Bike (EV)", "Electric Bike (EV)"),
        ("Motorcycle (Petrol)", "Motorcycle (Petrol)"),
        ("Car / Hatchback", "Car / Hatchback"),
    ]
    VERIFICATION_CHOICES = [
        ("pending", "Verification Pending"),
        ("verified", "Verified"),
        ("rejected", "Rejected"),
    ]

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vehicles",
    )
    make_model = models.CharField(max_length=120)
    vehicle_type = models.CharField(max_length=40, choices=VEHICLE_TYPE_CHOICES, default="Scooter (Petrol)")
    plate_number = models.CharField(max_length=32)
    license_number = models.CharField(max_length=40)
    license_expiry = models.DateField(null=True, blank=True)
    vehicle_photo = models.FileField(upload_to="vehicles/photos/", blank=True, null=True)
    license_photo = models.FileField(upload_to="vehicles/licenses/", blank=True, null=True)
    rc_document = models.FileField(upload_to="vehicles/rc/", blank=True, null=True)
    spare_helmet_verified = models.BooleanField(default=True)
    hairnet_stocked = models.BooleanField(default=True)
    verification_status = models.CharField(max_length=20, choices=VERIFICATION_CHOICES, default="pending")
    rejection_reason = models.TextField(blank=True, default="")
    is_primary = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_ev(self):
        return "EV" in self.vehicle_type or "Electric" in self.vehicle_type

    def __str__(self):
        return f"{self.make_model} ({self.plate_number})"


class RidePool(models.Model):
    """A shared commute ride pool hosted along a Pune campus corridor."""

    GENDER_PREF_CHOICES = [
        ("any", "All riders"),
        ("women_only", "Women-only pool"),
        ("men_only", "Men-only pool"),
    ]
    STATUS_CHOICES = [
        ("active", "Active"),
        ("paused", "Paused"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ]

    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="hosted_pools",
    )
    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pools",
    )
    origin = models.CharField(max_length=160)
    destination = models.CharField(max_length=160)
    corridor_via = models.CharField(max_length=160, default="Ganeshkhind & Baner Rd")
    departure_time = models.DateTimeField()
    pickup_eta_minutes = models.PositiveIntegerField(default=4)
    trip_duration_minutes = models.PositiveIntegerField(default=22)
    distance_km = models.DecimalField(max_digits=5, decimal_places=1, default=Decimal("12.4"))
    available_seats = models.PositiveIntegerField(default=1)
    total_seats = models.PositiveIntegerField(default=1)
    fare_per_seat = models.PositiveIntegerField(default=42)
    solo_cab_fare = models.PositiveIntegerField(default=165)
    gender_preference = models.CharField(max_length=20, choices=GENDER_PREF_CHOICES, default="any")
    is_ev = models.BooleanField(default=False)
    is_recurring = models.BooleanField(default=False)
    recurring_days = models.CharField(max_length=60, blank=True, default="Mon–Fri")
    spare_helmet_ready = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    map_x = models.PositiveIntegerField(default=482)
    map_y = models.PositiveIntegerField(default=192)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("status", "departure_time"))]
        constraints = [
            models.CheckConstraint(
                condition=Q(total_seats__gte=1)
                & Q(available_seats__lte=F("total_seats")),
                name="ridepool_seats_within_capacity",
            )
        ]

    @property
    def co2_estimate_kg(self):
        factor = 0.095 if self.is_ev else 0.072
        return round(float(self.distance_km) * factor, 2)

    @property
    def filter_tags(self):
        tags = []
        if self.is_ev:
            tags.append("ev")
        if self.gender_preference == "women_only":
            tags.append("women")
        elif self.gender_preference == "men_only":
            tags.append("men")
        if self.fare_per_seat <= 40:
            tags.append("under40")
        return " ".join(tags)

    def compute_match_score(self, pickup="", drop="", gender_match="no", user=None):
        """Compute smart route and safety match percentage (75–98%)."""
        score = 84
        pickup_tokens = set(re.findall(r"[a-z0-9]+", (pickup or "").lower()))
        drop_tokens = set(re.findall(r"[a-z0-9]+", (drop or "").lower()))
        pool_origin_tokens = set(re.findall(r"[a-z0-9]+", self.origin.lower()))
        pool_dest_tokens = set(re.findall(r"[a-z0-9]+", self.destination.lower()))
        corridor_tokens = set(re.findall(r"[a-z0-9]+", self.corridor_via.lower()))

        if pickup_tokens & (pool_origin_tokens | corridor_tokens):
            score += 5
        if drop_tokens & (pool_dest_tokens | corridor_tokens):
            score += 5
        if self.is_ev:
            score += 2
        if self.spare_helmet_ready:
            score += 1
        if float(self.host.rating_avg) >= 4.9:
            score += 1
        if gender_match == "yes" and user is not None:
            if (user.gender == "female" and self.gender_preference == "women_only") or (
                user.gender == "male" and self.gender_preference == "men_only"
            ):
                score += 3
        return min(score, 98)

    def __str__(self):
        return f"{self.origin} → {self.destination} ({self.host.short_name})"


class RideBooking(models.Model):
    """Passenger booking or pillion request on a RidePool."""

    STATUS_CHOICES = [
        ("requested", "Requested"),
        ("confirmed", "Confirmed"),
        ("completed", "Completed"),
        ("declined", "Declined"),
        ("cancelled", "Cancelled"),
    ]

    pool = models.ForeignKey(RidePool, on_delete=models.CASCADE, related_name="bookings")
    rider = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ride_bookings",
    )
    pickup_point = models.CharField(max_length=160)
    drop_point = models.CharField(max_length=160)
    pickup_lat = models.FloatField(null=True, blank=True)
    pickup_lng = models.FloatField(null=True, blank=True)
    rider_lat = models.FloatField(null=True, blank=True)
    rider_lng = models.FloatField(null=True, blank=True)
    rider_location_updated_at = models.DateTimeField(null=True, blank=True)
    host_lat = models.FloatField(null=True, blank=True)
    host_lng = models.FloatField(null=True, blank=True)
    host_location_updated_at = models.DateTimeField(null=True, blank=True)
    detour_meters = models.PositiveIntegerField(default=150)
    boarding_pin = models.CharField(max_length=4)
    carries_own_helmet = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="confirmed")
    fare_amount = models.PositiveIntegerField()
    tip_amount = models.PositiveIntegerField(default=0)
    co2_saved_kg = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.85"))
    booked_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    campus_pass = models.ForeignKey(
        "wallet.CampusPass",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ride_bookings",
    )
    host_payout_settled = models.BooleanField(default=False)

    class Meta:
        ordering = ["-booked_at"]
        indexes = [
            models.Index(fields=("pool", "status")),
            models.Index(fields=("rider", "status")),
        ]

    @property
    def savings_vs_cab(self):
        return max(self.pool.solo_cab_fare - self.fare_amount, 0)

    def best_rider_coordinates(self):
        """Return (lat, lng, source) preferring live rider GPS over pickup coordinates."""
        if self.rider_lat is not None and self.rider_lng is not None:
            return self.rider_lat, self.rider_lng, "live_gps"
        if self.pickup_lat is not None and self.pickup_lng is not None:
            return self.pickup_lat, self.pickup_lng, "pickup_point"
        return None, None, "unavailable"

    def __str__(self):
        return f"PIN {self.boarding_pin} · {self.rider.short_name} ({self.status})"


class RideReminder(models.Model):
    """Idempotency marker linking a scheduled ride reminder to its notification."""

    booking = models.ForeignKey(
        RideBooking,
        on_delete=models.CASCADE,
        related_name="reminders",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ride_reminders",
    )
    notification = models.OneToOneField(
        "notifications.Notification",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ride_reminder",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("booking", "recipient"),
                name="unique_ride_reminder_per_participant",
            )
        ]

    def __str__(self):
        return f"Ride reminder for {self.recipient.short_name}"


class RideFeedback(models.Model):
    """Post-ride rating and safety review between host and rider."""

    booking = models.ForeignKey(RideBooking, on_delete=models.CASCADE, related_name="feedbacks")
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="given_feedbacks",
    )
    reviewee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_feedbacks",
    )
    rating = models.PositiveSmallIntegerField()
    tags = models.CharField(max_length=160, blank=True)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = ("booking", "reviewer")
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name="ridefeedback_rating_between_1_and_5",
            )
        ]

    def __str__(self):
        return f"{self.rating}★ for {self.reviewee.short_name} by {self.reviewer.short_name}"
