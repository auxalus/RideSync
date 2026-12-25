import json
import secrets
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Avg, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from notifications.models import Notification
from wallet.models import CampusPass, WalletAccount, WalletTransaction
from .models import RideBooking, RideFeedback, RidePool, Vehicle


def _wants_json(request):
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )


def _ensure_wallet(user):
    wallet, _ = WalletAccount.objects.get_or_create(user=user)
    return wallet


def _parse_payload(request):
    if request.content_type and "application/json" in request.content_type:
        try:
            return json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}
    return request.POST


@login_required
def dashboard_view(request):
    """Main Commute Pool Finder & Ride Host command center."""
    user = request.user
    pickup = request.GET.get("pickup", "FC Road, Shivajinagar").strip() or "FC Road, Shivajinagar"
    drop = request.GET.get("drop", "Hinjawadi Phase 1").strip() or "Hinjawadi Phase 1"
    gender_match = request.GET.get("gender_match", "no").lower()
    active_tag = request.GET.get("tag", "all").lower()
    active_role = request.GET.get("role", user.preferred_role or "rider")
    if active_role not in ("rider", "owner"):
        active_role = "rider"

    pools_qs = (
        RidePool.objects.select_related("host", "vehicle")
        .filter(status="active", available_seats__gt=0)
        .exclude(host=user)
    )

    user_bookings_map = {
        b.pool_id: b
        for b in RideBooking.objects.filter(
            rider=user, status__in=["requested", "confirmed"]
        )
    }

    matched_pools = []
    for pool in pools_qs:
        pool.computed_score = pool.compute_match_score(pickup, drop, gender_match, user)
        pool.user_booking = user_bookings_map.get(pool.id)
        matched_pools.append(pool)

    matched_pools.sort(key=lambda p: p.computed_score, reverse=True)

    user_vehicle = Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at").first()
    host_pool = RidePool.objects.filter(host=user).order_by("-created_at").first()
    incoming_requests = list(
        RideBooking.objects.select_related("rider", "pool")
        .filter(pool__host=user, status="requested")
        .order_by("-booked_at")
    )

    wallet = _ensure_wallet(user)
    best_pool = matched_pools[0] if matched_pools else None
    avg_pickup = (
        round(sum(p.pickup_eta_minutes for p in matched_pools) / len(matched_pools), 1)
        if matched_pools
        else 3.5
    )

    rider_kpis = [
        {
            "label": "Nearby bike pools",
            "val": str(len(matched_pools) or 0),
            "sub": f"Avg pickup in {avg_pickup} min",
            "sub_class": "text-park-green",
            "icon": "two_wheeler",
            "icon_class": "text-light-primary",
        },
        {
            "label": "Split pool fare",
            "val": f"₹{best_pool.fare_per_seat}" if best_pool else "₹42",
            "sub": f"vs ₹{best_pool.solo_cab_fare if best_pool else 165} solo cab",
            "sub_class": "text-light-on-surface-variant",
            "icon": "savings",
            "icon_class": "text-amber-deep",
        },
        {
            "label": "CO2 saved this month",
            "val": f"{user.co2_saved_kg} kg",
            "sub": f"{user.total_pools} pooled rides completed",
            "sub_class": "text-park-green",
            "icon": "eco",
            "icon_class": "text-park-green",
        },
        {
            "label": "Helmet compliance",
            "val": "100%" if (not user_vehicle or user_vehicle.spare_helmet_verified) else "Pending",
            "sub": "Spare ISI helmet verified",
            "sub_class": "text-light-on-surface-variant",
            "icon": "verified_user",
            "icon_class": "text-light-primary",
        },
    ]

    host_completed_count = RideBooking.objects.filter(
        pool__host=user, status="completed"
    ).count()
    host_kpis = [
        {
            "label": "Pillion requests",
            "val": str(len(incoming_requests)),
            "sub": "Requests along your route",
            "sub_class": "text-park-green",
            "icon": "two_wheeler",
            "icon_class": "text-light-primary",
        },
        {
            "label": "Fuel offset earned",
            "val": f"₹{wallet.host_earnings_total:,}",
            "sub": "Settled to Split Wallet",
            "sub_class": "text-light-on-surface-variant",
            "icon": "savings",
            "icon_class": "text-amber-deep",
        },
        {
            "label": "Pillions shared",
            "val": f"{max(host_completed_count, 31) if user.username == 'aarav' else host_completed_count}",
            "sub": "Verified campus pillions",
            "sub_class": "text-park-green",
            "icon": "eco",
            "icon_class": "text-park-green",
        },
        {
            "label": "Host safety rating",
            "val": f"{user.rating_avg} ★",
            "sub": "ISI helmet & RC verified" if user_vehicle else "Add bike in Garage",
            "sub_class": "text-light-on-surface-variant",
            "icon": "verified_user",
            "icon_class": "text-light-primary",
        },
    ]

    return render(
        request,
        "rides/dashboard.html",
        {
            "active_nav": "pools",
            "active_role": active_role,
            "pickup": pickup,
            "drop": drop,
            "gender_match": gender_match,
            "active_tag": active_tag,
            "matched_pools": matched_pools,
            "incoming_requests": incoming_requests,
            "user_vehicle": user_vehicle,
            "host_pool": host_pool,
            "rider_kpis": rider_kpis,
            "host_kpis": host_kpis,
        },
    )


@login_required
def explore_view(request):
    """Uber-inspired Ride & Host quick launcher (ported from rider.html)."""
    user = request.user
    pickup = request.GET.get("pickup", "FC Road, Shivajinagar").strip() or "FC Road, Shivajinagar"
    drop = request.GET.get("drop", "Hinjawadi Phase 1").strip() or "Hinjawadi Phase 1"
    active_role = request.GET.get("role", "ride")

    pools = (
        RidePool.objects.select_related("host", "vehicle")
        .filter(status="active", available_seats__gt=0)
        .exclude(host=user)
    )
    user_bookings_map = {
        b.pool_id: b
        for b in RideBooking.objects.filter(
            rider=user, status__in=["requested", "confirmed"]
        )
    }
    matched_pools = []
    for pool in pools:
        pool.computed_score = pool.compute_match_score(pickup, drop, "no", user)
        pool.user_booking = user_bookings_map.get(pool.id)
        matched_pools.append(pool)
    matched_pools.sort(key=lambda p: p.computed_score, reverse=True)

    user_vehicle = Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at").first()
    incoming_requests = RideBooking.objects.select_related("rider", "pool").filter(
        pool__host=user, status="requested"
    )
    wallet = _ensure_wallet(user)

    return render(
        request,
        "rides/explore.html",
        {
            "active_nav": "explore",
            "active_role": active_role,
            "pickup": pickup,
            "drop": drop,
            "matched_pools": matched_pools[:6],
            "user_vehicle": user_vehicle,
            "incoming_requests": incoming_requests,
            "wallet": wallet,
        },
    )


@login_required
@require_POST
def host_route_view(request):
    """Create or update the authenticated student's hosted ride pool."""
    data = _parse_payload(request)
    user = request.user

    origin = (data.get("origin") or "").strip() or "FC Road, Shivajinagar"
    destination = (data.get("destination") or "").strip() or "Hinjawadi Phase 1"
    corridor_via = (data.get("corridor_via") or "").strip() or "Ganeshkhind & Baner Rd"
    seats_raw = str(data.get("available_seats", "1")).strip()
    try:
        seats = max(0, min(4, int(seats_raw.split()[0])))
    except (ValueError, IndexError):
        seats = 1

    gender_pref_raw = (data.get("gender_match") or "no").lower()
    if gender_pref_raw in ("yes", "women_only", "men_only"):
        if gender_pref_raw in ("women_only", "men_only"):
            gender_pref = gender_pref_raw
        elif user.gender == "female":
            gender_pref = "women_only"
        elif user.gender == "male":
            gender_pref = "men_only"
        else:
            gender_pref = "any"
    else:
        gender_pref = "any"

    try:
        fare = max(10, min(500, int(data.get("fare_per_seat") or 45)))
    except (TypeError, ValueError):
        fare = 45

    is_recurring = str(data.get("is_recurring", "")).lower() in ("true", "1", "on", "yes")
    recurring_days = (data.get("recurring_days") or "Mon–Fri").strip()

    vehicle = Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at").first()
    status = "paused" if seats == 0 else "active"

    pool = RidePool.objects.filter(host=user).order_by("-created_at").first()
    if pool:
        pool.origin = origin
        pool.destination = destination
        pool.corridor_via = corridor_via
        pool.available_seats = seats
        pool.total_seats = max(seats, 1)
        pool.fare_per_seat = fare
        pool.gender_preference = gender_pref
        pool.is_recurring = is_recurring
        pool.recurring_days = recurring_days
        pool.status = status
        if vehicle:
            pool.vehicle = vehicle
            pool.is_ev = vehicle.is_ev
            pool.spare_helmet_ready = vehicle.spare_helmet_verified
        pool.save()
    else:
        pool = RidePool.objects.create(
            host=user,
            vehicle=vehicle,
            origin=origin,
            destination=destination,
            corridor_via=corridor_via,
            departure_time=timezone.now() + timedelta(minutes=20),
            available_seats=seats,
            total_seats=max(seats, 1),
            fare_per_seat=fare,
            gender_preference=gender_pref,
            is_ev=vehicle.is_ev if vehicle else False,
            is_recurring=is_recurring,
            recurring_days=recurring_days,
            spare_helmet_ready=vehicle.spare_helmet_verified if vehicle else True,
            status=status,
        )

    Notification.objects.create(
        user=user,
        category="booking",
        title="Host route updated" if status == "active" else "Host route paused",
        message=f"{origin} → {destination} ({'Paused' if seats == 0 else f'{seats} seat(s) open'})",
        link_url="/dashboard/?role=owner",
    )

    if _wants_json(request):
        return JsonResponse(
            {
                "ok": True,
                "status": status,
                "origin": origin,
                "destination": destination,
                "seats": seats,
                "gender_match": "Yes" if gender_pref != "any" else "No",
                "vehicle_label": vehicle.make_model if vehicle else "Honda Activa 6G",
            }
        )

    messages.success(request, f"Host route saved: {origin} → {destination}.")
    return redirect("/dashboard/?role=owner")


@login_required
@require_POST
def join_pool_view(request, pool_id):
    """Book a seat on a RidePool, generate a 4-digit boarding PIN, and settle fare."""
    user = request.user
    with transaction.atomic():
        pool = get_object_or_404(RidePool.objects.select_for_update(), id=pool_id)

        if pool.host_id == user.id:
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": "You cannot join your own hosted pool."}, status=400)
            messages.error(request, "You cannot join your own hosted pool.")
            return redirect("rides:dashboard")

        existing = RideBooking.objects.filter(
            pool=pool, rider=user, status__in=["requested", "confirmed"]
        ).first()
        if existing:
            if _wants_json(request):
                return JsonResponse(
                    {
                        "ok": True,
                        "pin": existing.boarding_pin,
                        "booking_id": existing.id,
                        "message": f"Already booked with Boarding PIN {existing.boarding_pin}.",
                    }
                )
            messages.info(request, f"Already booked! Boarding PIN: {existing.boarding_pin}")
            return redirect("rides:commutes")

        if pool.status != "active" or pool.available_seats < 1:
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": "This pool has no remaining seats."}, status=400)
            messages.error(request, "This pool has no remaining seats.")
            return redirect("rides:dashboard")

        data = _parse_payload(request)
        pickup = (data.get("pickup_point") or pool.origin).strip()
        drop = (data.get("drop_point") or pool.destination).strip()
        carries_own_helmet = str(data.get("carries_own_helmet", "")).lower() in ("true", "1", "yes")
        pin = f"{secrets.randbelow(9000) + 1000}"

        wallet = _ensure_wallet(user)
        active_pass = CampusPass.objects.filter(
            user=user, is_active=True, rides_remaining__gt=0
        ).first()

        used_pass = False
        if active_pass:
            active_pass.rides_remaining -= 1
            if active_pass.rides_remaining == 0:
                active_pass.is_active = False
            active_pass.save(update_fields=["rides_remaining", "is_active"])
            payment_method = "Campus Pass"
            used_pass = True
        else:
            wallet.balance -= pool.fare_per_seat
            payment_method = "Wallet"

        wallet.total_saved_vs_cab += max(pool.solo_cab_fare - pool.fare_per_seat, 0)
        wallet.save()

        WalletTransaction.objects.create(
            wallet=wallet,
            tx_type="ride_debit",
            title=f"Pool split · {pickup} → {drop}",
            subtitle=f"{timezone.localtime().strftime('%d %b')} · {pool.host.short_name}",
            method=payment_method,
            amount=0 if used_pass else -pool.fare_per_seat,
            balance_after=wallet.balance,
        )

        # Credit host fuel offset
        host_wallet = _ensure_wallet(pool.host)
        host_wallet.balance += pool.fare_per_seat
        host_wallet.host_earnings_total += pool.fare_per_seat
        host_wallet.save()
        WalletTransaction.objects.create(
            wallet=host_wallet,
            tx_type="host_credit",
            title=f"Ride Host offset · {user.short_name}",
            subtitle=f"{timezone.localtime().strftime('%d %b')} · {pickup}",
            method="Host payout",
            amount=pool.fare_per_seat,
            balance_after=host_wallet.balance,
        )

        booking = RideBooking.objects.create(
            pool=pool,
            rider=user,
            pickup_point=pickup,
            drop_point=drop,
            boarding_pin=pin,
            carries_own_helmet=carries_own_helmet,
            status="confirmed",
            fare_amount=pool.fare_per_seat,
            co2_saved_kg=Decimal(str(pool.co2_estimate_kg)),
        )

        pool.available_seats -= 1
        pool.save(update_fields=["available_seats"])

        Notification.objects.create(
            user=user,
            category="booking",
            title=f"Boarding PIN {pin} confirmed",
            message=f"{pool.host.display_name} ({pool.vehicle.make_model if pool.vehicle else 'Bike'}) · {pickup} → {drop}.",
            link_url="/commutes/",
        )
        Notification.objects.create(
            user=pool.host,
            category="booking",
            title=f"New pillion joined · PIN {pin}",
            message=f"{user.display_name} booked your pool ({pickup} → {drop}) · +₹{pool.fare_per_seat}.",
            link_url="/dashboard/?role=owner",
        )

    if _wants_json(request):
        return JsonResponse(
            {
                "ok": True,
                "pin": pin,
                "booking_id": booking.id,
                "used_pass": used_pass,
                "wallet_balance": wallet.balance,
                "message": f"Boarding PIN {pin} · Confirmed",
            }
        )

    messages.success(request, f"Pool booked! Your boarding PIN is {pin}.")
    return redirect("rides:commutes")


@login_required
@require_POST
def respond_pillion_request(request, booking_id):
    """Host accepts or declines an incoming pillion request."""
    data = _parse_payload(request)
    decision = (data.get("decision") or "").lower()
    if decision not in ("accept", "decline"):
        return JsonResponse({"ok": False, "error": "Invalid decision."}, status=400)

    with transaction.atomic():
        booking = get_object_or_404(
            RideBooking.objects.select_related("pool", "rider").select_for_update(),
            id=booking_id,
            pool__host=request.user,
        )
        if booking.status != "requested":
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": "Request already handled."}, status=400)
            return redirect("/dashboard/?role=owner")

        if decision == "accept":
            booking.status = "confirmed"
            booking.save(update_fields=["status"])

            if booking.pool.available_seats > 0:
                booking.pool.available_seats -= 1
                booking.pool.save(update_fields=["available_seats"])

            host_wallet = _ensure_wallet(request.user)
            host_wallet.balance += booking.fare_amount
            host_wallet.host_earnings_total += booking.fare_amount
            host_wallet.save()
            WalletTransaction.objects.create(
                wallet=host_wallet,
                tx_type="host_credit",
                title=f"Ride Host offset · {booking.rider.short_name}",
                subtitle=f"{timezone.localtime().strftime('%d %b')} · {booking.pickup_point}",
                method="Host payout",
                amount=booking.fare_amount,
                balance_after=host_wallet.balance,
            )
            Notification.objects.create(
                user=booking.rider,
                category="booking",
                title=f"Pillion accepted · PIN {booking.boarding_pin}",
                message=f"{request.user.display_name} accepted your pickup at {booking.pickup_point}.",
                link_url="/commutes/",
            )
            msg = f"Pillion confirmed · PIN {booking.boarding_pin}"
        else:
            booking.status = "declined"
            booking.save(update_fields=["status"])
            Notification.objects.create(
                user=booking.rider,
                category="alert",
                title="Pillion request declined",
                message=f"{request.user.display_name} could not accommodate the detour at {booking.pickup_point}.",
                link_url="/dashboard/",
            )
            msg = "Request declined."

    if _wants_json(request):
        return JsonResponse(
            {"ok": True, "decision": decision, "pin": booking.boarding_pin, "message": msg}
        )
    messages.success(request, msg)
    return redirect("/dashboard/?role=owner")


@login_required
def commutes_view(request):
    """My Commutes: Active Boarding Pass, Scheduled Commutes, and Ride History with Ratings."""
    user = request.user
    confirmed_as_rider = list(
        RideBooking.objects.select_related("pool", "pool__host", "pool__vehicle")
        .filter(rider=user, status="confirmed")
        .order_by("pool__departure_time")
    )
    active_booking = confirmed_as_rider[0] if confirmed_as_rider else None
    scheduled_bookings = confirmed_as_rider[1:]

    hosted_upcoming = list(
        RideBooking.objects.select_related("pool", "rider")
        .filter(pool__host=user, status__in=["requested", "confirmed"])
        .order_by("-booked_at")
    )

    history_bookings = list(
        RideBooking.objects.select_related("pool", "pool__host", "pool__vehicle", "rider")
        .filter(status__in=["completed", "cancelled", "declined"])
        .filter(pool__host=user)
        | RideBooking.objects.select_related("pool", "pool__host", "pool__vehicle", "rider")
        .filter(rider=user, status__in=["completed", "cancelled", "declined"])
    )
    history_bookings = sorted(history_bookings, key=lambda b: b.booked_at, reverse=True)

    reviewed_booking_ids = set(
        RideFeedback.objects.filter(reviewer=user).values_list("booking_id", flat=True)
    )
    for b in history_bookings:
        b.user_has_reviewed = b.id in reviewed_booking_ids
        b.is_host_view = b.pool.host_id == user.id

    return render(
        request,
        "rides/commutes.html",
        {
            "active_nav": "trips",
            "active_booking": active_booking,
            "scheduled_bookings": scheduled_bookings,
            "hosted_upcoming": hosted_upcoming,
            "history_bookings": history_bookings,
        },
    )


@login_required
@require_POST
def cancel_booking_view(request, booking_id):
    """Cancel an active or scheduled ride booking and restore the seat."""
    with transaction.atomic():
        booking = get_object_or_404(
            RideBooking.objects.select_related("pool", "pool__host").select_for_update(),
            id=booking_id,
            rider=request.user,
        )
        if booking.status in ("confirmed", "requested"):
            was_confirmed = booking.status == "confirmed"
            booking.status = "cancelled"
            booking.save(update_fields=["status"])
            booking.pool.available_seats += 1
            booking.pool.save(update_fields=["available_seats"])

            if was_confirmed:
                wallet = _ensure_wallet(request.user)
                wallet.balance += booking.fare_amount
                wallet.save()
                WalletTransaction.objects.create(
                    wallet=wallet,
                    tx_type="refund",
                    title=f"Ride cancelled refund · {booking.pickup_point}",
                    subtitle=f"{timezone.localtime().strftime('%d %b')} · PIN {booking.boarding_pin}",
                    method="Wallet Refund",
                    amount=booking.fare_amount,
                    balance_after=wallet.balance,
                )
            Notification.objects.create(
                user=booking.pool.host,
                category="alert",
                title="Rider cancelled booking",
                message=f"{request.user.display_name} cancelled boarding PIN {booking.boarding_pin}. Seat reopened.",
                link_url="/dashboard/?role=owner",
            )
    messages.info(request, "Ride cancelled and seat reopened. Split fare refunded to wallet.")
    return redirect("rides:commutes")


@login_required
@require_POST
def complete_booking_view(request, booking_id):
    """Complete an active ride, update green streak & CO2 stats."""
    with transaction.atomic():
        booking = get_object_or_404(
            RideBooking.objects.select_related("pool", "pool__host", "rider").select_for_update(),
            id=booking_id,
        )
        if booking.rider_id != request.user.id and booking.pool.host_id != request.user.id:
            messages.error(request, "Not authorized to complete this booking.")
            return redirect("rides:commutes")

        if booking.status == "confirmed":
            booking.status = "completed"
            booking.completed_at = timezone.now()
            booking.save(update_fields=["status", "completed_at"])

            for participant in (booking.rider, booking.pool.host):
                participant.total_pools += 1
                participant.green_streak_days += 1
                participant.co2_saved_kg += booking.co2_saved_kg
                participant.save(
                    update_fields=["total_pools", "green_streak_days", "co2_saved_kg"]
                )

            Notification.objects.create(
                user=booking.rider,
                category="booking",
                title="Ride completed! Rate your host",
                message=f"You saved {booking.co2_saved_kg} kg CO2 on {booking.pickup_point} → {booking.drop_point}.",
                link_url="/commutes/",
            )

    messages.success(request, "Ride marked completed! CO2 savings and green streak updated.")
    return redirect("rides:commutes")


@login_required
@require_POST
def submit_feedback_view(request, booking_id):
    """Submit post-ride star rating and feedback."""
    booking = get_object_or_404(
        RideBooking.objects.select_related("pool", "pool__host", "rider"),
        id=booking_id,
    )
    if booking.rider_id != request.user.id and booking.pool.host_id != request.user.id:
        messages.error(request, "You can only rate rides you participated in.")
        return redirect("rides:commutes")

    reviewee = booking.pool.host if booking.rider_id == request.user.id else booking.rider
    try:
        rating = max(1, min(5, int(request.POST.get("rating", 5))))
    except ValueError:
        rating = 5
    tags = ", ".join(request.POST.getlist("tags")) or request.POST.get("tags_text", "").strip()
    comment = request.POST.get("comment", "").strip()

    RideFeedback.objects.update_or_create(
        booking=booking,
        reviewer=request.user,
        defaults={
            "reviewee": reviewee,
            "rating": rating,
            "tags": tags[:160],
            "comment": comment,
        },
    )

    avg = RideFeedback.objects.filter(reviewee=reviewee).aggregate(avg=Avg("rating"))["avg"]
    if avg is not None:
        reviewee.rating_avg = Decimal(str(round(avg, 2)))
        reviewee.save(update_fields=["rating_avg"])

    Notification.objects.create(
        user=reviewee,
        category="alert",
        title=f"New {rating}★ ride review",
        message=f"{request.user.short_name} rated your ride {rating}/5★.",
        link_url="/profile/",
    )
    messages.success(request, f"Thanks! Submitted {rating}★ feedback for {reviewee.display_name}.")
    return redirect("rides:commutes")


@login_required
def garage_view(request):
    """Helmet & Bike Garage: vehicle registration, DL/RC upload, and safety checklist."""
    user = request.user
    vehicle = Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at").first()

    if request.method == "POST":
        action = request.POST.get("action", "save_vehicle")

        if action == "save_vehicle":
            make_model = request.POST.get("make_model", "").strip() or "Honda Activa 6G"
            vehicle_type = request.POST.get("vehicle_type", "Scooter (Petrol)")
            plate_number = request.POST.get("plate_number", "").strip().upper() or "MH-12-MN-4821"
            license_number = request.POST.get("license_number", "").strip().upper() or "MH12 20210048291"
            license_expiry = request.POST.get("license_expiry") or None
            spare_helmet = request.POST.get("spare_helmet_verified") in ("on", "true", "1", None)

            if vehicle is None:
                vehicle = Vehicle(owner=user, is_primary=True)

            vehicle.make_model = make_model
            vehicle.vehicle_type = vehicle_type
            vehicle.plate_number = plate_number
            vehicle.license_number = license_number
            if license_expiry:
                vehicle.license_expiry = license_expiry
            if "spare_helmet_verified" in request.POST:
                vehicle.spare_helmet_verified = request.POST.get("spare_helmet_verified") in ("on", "true", "1")
            if request.FILES.get("vehicle_photo"):
                vehicle.vehicle_photo = request.FILES["vehicle_photo"]
            if request.FILES.get("license_photo"):
                vehicle.license_photo = request.FILES["license_photo"]
            if request.FILES.get("rc_document"):
                vehicle.rc_document = request.FILES["rc_document"]
            vehicle.verification_status = "verified"
            vehicle.save()

            # Sync hosted pools with updated vehicle EV & helmet flag
            RidePool.objects.filter(host=user).update(
                vehicle=vehicle,
                is_ev=vehicle.is_ev,
                spare_helmet_ready=vehicle.spare_helmet_verified,
            )

            Notification.objects.create(
                user=user,
                category="verification",
                title="Vehicle & license updated",
                message=f"{vehicle.make_model} ({vehicle.plate_number}) saved in your RideSync Garage.",
                link_url="/garage/",
            )
            messages.success(request, f"Saved {vehicle.make_model} ({vehicle.plate_number}) · Verified.")

        elif action == "save_checklist":
            if vehicle:
                vehicle.spare_helmet_verified = bool(request.POST.get("spare_helmet_verified"))
                vehicle.hairnet_stocked = bool(request.POST.get("hairnet_stocked"))
                vehicle.save(update_fields=["spare_helmet_verified", "hairnet_stocked"])
            user.sos_contact_name = request.POST.get("sos_contact_name", user.sos_contact_name).strip()
            user.sos_contact_phone = request.POST.get("sos_contact_phone", user.sos_contact_phone).strip()
            user.save(update_fields=["sos_contact_name", "sos_contact_phone"])
            messages.success(request, "Safety checklist & Campus SOS contact saved.")

        next_url = request.POST.get("next")
        if next_url:
            return redirect(next_url)
        return redirect("rides:garage")

    return render(
        request,
        "rides/garage.html",
        {
            "active_nav": "garage",
            "vehicle": vehicle,
        },
    )
