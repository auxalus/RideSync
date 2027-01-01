from django.utils import timezone

from wallet.models import CampusPass, WalletAccount, WalletTransaction

RAPIDO_BASE_FARE_RS = 20
RAPIDO_BASE_DISTANCE_KM = 1.5
RAPIDO_PETROL_PER_KM_RS = 7.0
RAPIDO_EV_PER_KM_RS = 5.5
SOLO_CAB_BASE_RS = 40
SOLO_CAB_PER_KM_RS = 14.0


def estimate_rapido_fares(distance_km, is_ev=False):
    """Estimate Rapido-style two-wheeler pool fare and solo cab comparison fare."""
    try:
        km = max(0.0, min(150.0, float(distance_km)))
    except (TypeError, ValueError):
        km = 0.0
    extra_km = max(0.0, km - RAPIDO_BASE_DISTANCE_KM)
    per_km = RAPIDO_EV_PER_KM_RS if is_ev else RAPIDO_PETROL_PER_KM_RS
    fare_per_seat = max(10, min(500, round(RAPIDO_BASE_FARE_RS + extra_km * per_km)))
    solo_cab_fare = max(60, round(SOLO_CAB_BASE_RS + km * SOLO_CAB_PER_KM_RS))
    return {
        "fare_per_seat": fare_per_seat,
        "solo_cab_fare": solo_cab_fare,
        "distance_km": round(km, 1),
    }


def refund_confirmed_booking(booking, title):
    tip = int(getattr(booking, "tip_amount", 0) or 0)
    if booking.campus_pass_id:
        campus_pass = CampusPass.objects.select_for_update().get(pk=booking.campus_pass_id)
        campus_pass.rides_remaining = min(
            campus_pass.rides_remaining + 1, campus_pass.total_rides
        )
        campus_pass.is_active = True
        campus_pass.save(update_fields=["rides_remaining", "is_active"])
        if tip > 0:
            rider_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
                user=booking.rider
            )
            rider_wallet.balance += tip
            rider_wallet.save(update_fields=["balance", "updated_at"])
            WalletTransaction.objects.create(
                wallet=rider_wallet,
                tx_type="refund",
                title=f"Tip refund · {booking.pickup_point}",
                subtitle=f"{timezone.localtime().strftime('%d %b')} · PIN {booking.boarding_pin}",
                method="Wallet Refund",
                amount=tip,
                balance_after=rider_wallet.balance,
            )
    else:
        refund_total = booking.fare_amount + tip
        rider_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
            user=booking.rider
        )
        rider_wallet.balance += refund_total
        rider_wallet.save(update_fields=["balance", "updated_at"])
        WalletTransaction.objects.create(
            wallet=rider_wallet,
            tx_type="refund",
            title=title,
            subtitle=(
                f"{timezone.localtime().strftime('%d %b')} · PIN {booking.boarding_pin}"
                + (f" (incl. ₹{tip} tip)" if tip > 0 else "")
            ),
            method="Wallet Refund",
            amount=refund_total,
            balance_after=rider_wallet.balance,
        )

    if booking.host_payout_settled:
        payout_total = booking.fare_amount + tip
        host_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
            user=booking.pool.host
        )
        host_wallet.balance -= payout_total
        host_wallet.host_earnings_total -= payout_total
        host_wallet.save(update_fields=["balance", "host_earnings_total", "updated_at"])
        WalletTransaction.objects.create(
            wallet=host_wallet,
            tx_type="refund",
            title=f"Host payout reversal · {booking.pickup_point}",
            subtitle=(
                f"{timezone.localtime().strftime('%d %b')} · PIN {booking.boarding_pin}"
                + (f" (incl. ₹{tip} tip)" if tip > 0 else "")
            ),
            method="Payout reversal",
            amount=-payout_total,
            balance_after=host_wallet.balance,
        )
