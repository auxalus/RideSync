from django.conf import settings
from django.db import models


class Notification(models.Model):
    """In-app notifications for bookings, verifications, payments, and alerts."""

    CATEGORY_CHOICES = [
        ("booking", "Booking"),
        ("payment", "Payment"),
        ("verification", "Verification"),
        ("alert", "Alert"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="booking")
    title = models.CharField(max_length=120)
    message = models.TextField()
    link_url = models.CharField(max_length=200, blank=True, default="/commutes/")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.short_name}: {self.title}"


class WhatsAppDelivery(models.Model):
    """Retryable WhatsApp outbox entry for one in-app notification."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("sending", "Sending"),
        ("sent", "Sent"),
        ("failed", "Failed"),
    ]

    notification = models.OneToOneField(
        Notification,
        on_delete=models.CASCADE,
        related_name="whatsapp_delivery",
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=("status", "last_attempt_at"))]

    def __str__(self):
        return f"WhatsApp delivery for notification {self.notification_id} ({self.status})"


class ComplaintReport(models.Model):
    """Safety, helmet, fare, or conduct reports handled by RideSync Admin."""

    CATEGORY_CHOICES = [
        ("safety", "Safety / Helmet"),
        ("fare_dispute", "Fare Dispute"),
        ("no_show", "No Show / Delay"),
        ("verification", "ID / Plate Mismatch"),
        ("other", "Other"),
    ]
    STATUS_CHOICES = [
        ("open", "Open"),
        ("investigating", "Investigating"),
        ("resolved", "Resolved"),
        ("dismissed", "Dismissed"),
    ]

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="submitted_reports",
    )
    reported_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reports_against",
    )
    booking = models.ForeignKey(
        "rides.RideBooking",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reports",
    )
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES)
    description = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    admin_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} ({self.status})"


class GmailSMTPConfiguration(models.Model):
    """Superadmin-managed SMTP sender; password is encrypted at rest."""

    smtp_host = models.CharField(max_length=255, default="smtp.gmail.com")
    smtp_port = models.PositiveIntegerField(default=587)
    use_tls = models.BooleanField(default=True)
    sender_email = models.EmailField(blank=True)
    encrypted_app_password = models.TextField(blank=True, editable=False)
    is_enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Gmail SMTP configuration"
        verbose_name_plural = "Gmail SMTP configuration"

    def __str__(self):
        return self.sender_email or "SMTP sender"


class WhatsAppGatewayConfiguration(models.Model):
    """Superadmin-managed Baileys QR WhatsApp gateway configuration."""

    display_name = models.CharField(max_length=120, blank=True, default="RideSync WhatsApp")
    sender_phone = models.CharField(max_length=25, blank=True)
    gateway_url = models.URLField(max_length=255, blank=True, default="http://127.0.0.1:3100")
    encrypted_gateway_token = models.TextField(blank=True, editable=False)
    is_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "WhatsApp gateway configuration"
        verbose_name_plural = "WhatsApp gateway configuration"

    def __str__(self):
        return self.display_name or self.sender_phone or "WhatsApp Baileys Gateway"
