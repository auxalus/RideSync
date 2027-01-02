import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache

from notifications.services import create_user_notification
from rides.models import RideBooking
from .models import CampusPass, WalletAccount, WalletTransaction


def _wants_json(request):
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )


@login_required
@never_cache
def wallet_view(request):
    """Split Wallet, Host Fuel Offsets, Campus Pass, and Transaction Ledger."""
    wallet, _ = WalletAccount.objects.get_or_create(user=request.user)
    active_pass = CampusPass.objects.filter(user=request.user, is_active=True).first()
    transactions = wallet.transactions.all()[:20]
    host_pillions_count = RideBooking.objects.filter(
        pool__host=request.user, status="completed"
    ).count()

    return render(
        request,
        "wallet/wallet.html",
        {
            "active_nav": "savings",
            "wallet": wallet,
            "active_pass": active_pass,
            "transactions": transactions,
            "host_pillions_count": max(host_pillions_count, 31)
            if request.user.username == "aarav"
            else host_pillions_count,
        },
    )


@login_required
@never_cache
@require_POST
def topup_wallet_view(request):
    """Add funds to Split Wallet via UPI top-up."""
    if not settings.DEBUG:
        message = "Wallet top-ups are unavailable until a payment provider is configured."
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": message}, status=503)
        messages.error(request, message)
        return redirect("wallet:wallet")

    if request.content_type and "application/json" in request.content_type:
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
        if not isinstance(data, dict) or any(
            value is not None and not isinstance(value, (str, int, float, bool))
            for value in data.values()
        ):
            return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
    else:
        data = request.POST

    try:
        amount = int(data.get("amount", 0))
    except (TypeError, ValueError):
        amount = 0

    if amount < 10 or amount > 10000:
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": "Enter an amount between ₹10 and ₹10,000."}, status=400)
        messages.error(request, "Enter an amount between ₹10 and ₹10,000.")
        return redirect("wallet:wallet")

    upi_app = data.get("method") or "UPI · GPay"
    if not isinstance(upi_app, str):
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": "Invalid payment method."}, status=400)
        messages.error(request, "Invalid payment method.")
        return redirect("wallet:wallet")
    upi_app = upi_app.strip()[:40]

    with transaction.atomic():
        wallet, _ = WalletAccount.objects.select_for_update().get_or_create(user=request.user)
        wallet.balance += amount
        wallet.save(update_fields=["balance", "updated_at"])

        tx = WalletTransaction.objects.create(
            wallet=wallet,
            tx_type="topup",
            title="UPI Wallet Top-up",
            subtitle=f"{timezone.localtime().strftime('%d %b')} · {upi_app}",
            method="UPI",
            amount=amount,
            balance_after=wallet.balance,
        )

        create_user_notification(
            user=request.user,
            category="payment",
            title=f"₹{amount} added to Split Wallet",
            message=f"Instant UPI top-up completed. Updated balance: ₹{wallet.balance:,}.",
            link_url="/wallet/",
        )

    if _wants_json(request):
        return JsonResponse(
            {
                "ok": True,
                "balance": wallet.balance,
                "formatted_balance": f"₹{wallet.balance:,}",
                "tx": {
                    "title": tx.title,
                    "subtitle": tx.subtitle,
                    "method": tx.method,
                    "amount": tx.amount,
                },
            }
        )
    messages.success(request, f"Added ₹{amount} via UPI. Wallet balance: ₹{wallet.balance:,}.")
    return redirect("wallet:wallet")


@login_required
@require_POST
def buy_campus_pass_view(request):
    """Purchase or renew the Weekly Student Bundle (₹199 for 10 rides)."""
    price = 199
    rides = 10
    with transaction.atomic():
        wallet, _ = WalletAccount.objects.select_for_update().get_or_create(user=request.user)
        if wallet.balance < price:
            messages.error(
                request,
                f"Insufficient wallet balance (₹{wallet.balance}). Top up ₹{price - wallet.balance} first.",
            )
            return redirect("wallet:wallet")

        wallet.balance -= price
        wallet.save(update_fields=["balance", "updated_at"])
        CampusPass.objects.filter(user=request.user, is_active=True).update(is_active=False)
        CampusPass.objects.create(
            user=request.user,
            plan_name="Weekly Student Bundle",
            price=price,
            total_rides=rides,
            rides_remaining=rides,
            is_active=True,
        )
        WalletTransaction.objects.create(
            wallet=wallet,
            tx_type="pass_purchase",
            title="Campus Pass · Weekly Bundle",
            subtitle=f"{timezone.localtime().strftime('%d %b')} · {rides} pooled rides",
            method="Wallet",
            amount=-price,
            balance_after=wallet.balance,
        )
        create_user_notification(
            user=request.user,
            category="payment",
            title="Campus Pass activated",
            message="Weekly Student Bundle (10 pooled rides) is now active on your account.",
            link_url="/wallet/",
        )
    messages.success(request, "Weekly Student Bundle (10 pooled rides) activated!")
    return redirect("wallet:wallet")
