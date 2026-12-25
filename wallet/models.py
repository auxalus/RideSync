from django.conf import settings
from django.db import models


class WalletAccount(models.Model):
    """Student split-fare wallet and Ride Host fuel offset balance."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wallet",
    )
    balance = models.IntegerField(default=640)
    host_earnings_total = models.IntegerField(default=1280)
    total_saved_vs_cab = models.IntegerField(default=2940)
    upi_autopay_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.display_name} · ₹{self.balance}"


class CampusPass(models.Model):
    """Weekly or monthly student commute bundle."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="campus_passes",
    )
    plan_name = models.CharField(max_length=100, default="Weekly Student Bundle")
    price = models.PositiveIntegerField(default=199)
    total_rides = models.PositiveIntegerField(default=10)
    rides_remaining = models.PositiveIntegerField(default=6)
    is_active = models.BooleanField(default=True)
    purchased_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-purchased_at"]

    @property
    def progress_percent(self):
        if not self.total_rides:
            return 0
        return int((self.rides_remaining / self.total_rides) * 100)

    def __str__(self):
        return f"{self.plan_name} ({self.rides_remaining}/{self.total_rides})"


class WalletTransaction(models.Model):
    """Ledger entry for UPI top-ups, ride splits, host payouts, and bundle passes."""

    TX_TYPE_CHOICES = [
        ("topup", "UPI Top-up"),
        ("ride_debit", "Pool Split"),
        ("host_credit", "Host Offset"),
        ("pass_purchase", "Campus Pass"),
        ("refund", "Refund"),
    ]

    wallet = models.ForeignKey(
        WalletAccount,
        on_delete=models.CASCADE,
        related_name="transactions",
    )
    tx_type = models.CharField(max_length=20, choices=TX_TYPE_CHOICES)
    title = models.CharField(max_length=160)
    subtitle = models.CharField(max_length=160)
    method = models.CharField(max_length=40, default="Wallet")
    amount = models.IntegerField()
    balance_after = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        sign = "+" if self.amount >= 0 else ""
        return f"{self.title} ({sign}₹{self.amount})"
