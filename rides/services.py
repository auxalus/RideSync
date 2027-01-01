from django.utils import timezone

from wallet.models import CampusPass, WalletAccount, WalletTransaction


def refund_confirmed_booking(booking, title):
    if booking.campus_pass_id:
        campus_pass = CampusPass.objects.select_for_update().get(pk=booking.campus_pass_id)
        campus_pass.rides_remaining = min(
            campus_pass.rides_remaining + 1, campus_pass.total_rides
        )
        campus_pass.is_active = True
        campus_pass.save(update_fields=["rides_remaining", "is_active"])
    else:
        rider_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
            user=booking.rider
        )
        rider_wallet.balance += booking.fare_amount
        rider_wallet.save(update_fields=["balance", "updated_at"])
        WalletTransaction.objects.create(
            wallet=rider_wallet,
            tx_type="refund",
            title=title,
            subtitle=f"{timezone.localtime().strftime('%d %b')} · PIN {booking.boarding_pin}",
            method="Wallet Refund",
            amount=booking.fare_amount,
            balance_after=rider_wallet.balance,
        )

    if booking.host_payout_settled:
        host_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
            user=booking.pool.host
        )
        host_wallet.balance -= booking.fare_amount
        host_wallet.host_earnings_total -= booking.fare_amount
        host_wallet.save(update_fields=["balance", "host_earnings_total", "updated_at"])
        WalletTransaction.objects.create(
            wallet=host_wallet,
            tx_type="refund",
            title=f"Host payout reversal · {booking.pickup_point}",
            subtitle=f"{timezone.localtime().strftime('%d %b')} · PIN {booking.boarding_pin}",
            method="Payout reversal",
            amount=-booking.fare_amount,
            balance_after=host_wallet.balance,
        )
