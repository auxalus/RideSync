from decimal import Decimal
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class StudentUser(AbstractUser):
    """Student member account supporting Rider and Ride Host workflows."""

    GENDER_CHOICES = [
        ("female", "Female"),
        ("male", "Male"),
        ("other", "Other"),
        ("prefer_not", "Prefer not to say"),
    ]
    VERIFICATION_CHOICES = [
        ("pending", "Pending Verification"),
        ("verified", "Verified Student"),
        ("rejected", "Verification Rejected"),
    ]
    ROLE_CHOICES = [
        ("rider", "Ride"),
        ("owner", "Ride Host"),
    ]

    phone = models.CharField(max_length=20, blank=True)
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, default="prefer_not")
    campus = models.CharField(max_length=120, default="IMCC, Pune")
    student_id_number = models.CharField(max_length=40, blank=True)
    student_id_front = models.FileField(upload_to="students/id_cards/", blank=True, null=True)
    student_id_back = models.FileField(upload_to="students/id_cards/", blank=True, null=True)
    verification_submitted_at = models.DateTimeField(null=True, blank=True)
    verification_rejection_reason = models.TextField(blank=True, default="")
    college_email_verified = models.BooleanField(default=False)
    mobile_verified = models.BooleanField(default=False)
    verification_status = models.CharField(
        max_length=20,
        choices=VERIFICATION_CHOICES,
        default="pending",
    )
    preferred_role = models.CharField(max_length=10, choices=ROLE_CHOICES, default="rider")
    rating_avg = models.DecimalField(max_digits=3, decimal_places=2, default=Decimal("4.92"))
    total_pools = models.PositiveIntegerField(default=0)
    green_streak_days = models.PositiveIntegerField(default=0)
    co2_saved_kg = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    sos_contact_name = models.CharField(max_length=100, default="Campus Security Desk")
    sos_contact_phone = models.CharField(max_length=20, default="+91 20 2565 1100")

    @property
    def display_name(self):
        full = f"{self.first_name} {self.last_name}".strip()
        return full or self.username

    @property
    def short_name(self):
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name[0]}."
        return self.display_name

    @property
    def initials(self):
        if self.first_name and self.last_name:
            return f"{self.first_name[0]}{self.last_name[0]}".upper()
        if self.first_name:
            return self.first_name[:2].upper()
        return self.username[:2].upper()

    def __str__(self):
        return f"{self.display_name} ({self.campus})"


class OTPVerification(models.Model):
    """Stores hashed OTP challenges for college email and mobile verification."""

    PURPOSE_CHOICES = [
        ("register", "Registration"),
        ("login", "Login"),
        ("password_reset", "Password reset"),
        ("gateway_test", "Gateway test"),
    ]
    CHANNEL_CHOICES = [
        ("college_email", "College Email"),
        ("mobile", "Mobile"),
    ]

    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, default="register")
    target = models.CharField(max_length=150)
    code = models.CharField(max_length=128)
    is_verified = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at"]

    def is_expired(self):
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"{self.channel}: {self.target} ({'verified' if self.is_verified else 'pending'})"


class ApiRateLimitBucket(models.Model):
    """Persist fixed-window API counters across application workers."""

    scope = models.CharField(max_length=80)
    key_hash = models.CharField(max_length=64)
    window_start = models.DateTimeField()
    request_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("scope", "key_hash", "window_start"),
                name="unique_api_rate_limit_bucket",
            )
        ]
        indexes = [models.Index(fields=("window_start",))]

    def __str__(self):
        return f"{self.scope} ({self.window_start})"
