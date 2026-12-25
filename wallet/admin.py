from django.contrib import admin
from .models import CampusPass, WalletAccount, WalletTransaction


@admin.register(WalletAccount)
class WalletAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "balance", "host_earnings_total", "total_saved_vs_cab", "upi_autopay_enabled")


@admin.register(CampusPass)
class CampusPassAdmin(admin.ModelAdmin):
    list_display = ("user", "plan_name", "rides_remaining", "total_rides", "is_active", "purchased_at")
    list_filter = ("is_active",)


@admin.register(WalletTransaction)
class WalletTransactionAdmin(admin.ModelAdmin):
    list_display = ("wallet", "tx_type", "title", "method", "amount", "balance_after", "created_at")
    list_filter = ("tx_type", "method")
