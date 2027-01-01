import json
import math
import secrets
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Avg, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from notifications.services import create_user_notification, notify_staff_admins
from wallet.models import CampusPass, WalletAccount, WalletTransaction
from ridesync_project.http_security import safe_redirect_target
from .models import RideBooking, RideFeedback, RidePool, Vehicle
from .services import estimate_rapido_fares, refund_confirmed_booking


def _wants_json(request):
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
        or bool(request.content_type and "application/json" in request.content_type)
    )


def _ensure_wallet(user):
    wallet, _ = WalletAccount.objects.get_or_create(user=user)
    return wallet


def _gender_preference_allows(pool, user):
    return pool.gender_preference == "any" or (
        pool.gender_preference == "women_only" and user.gender == "female"
    ) or (pool.gender_preference == "men_only" and user.gender == "male")


def _parse_payload(request):
    if request.content_type and "application/json" in request.content_type:
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise ValueError("Invalid JSON payload.") from None
        if not isinstance(data, dict) or any(
            value is not None and not isinstance(value, (str, int, float, bool))
            for value in data.values()
        ):
            raise ValueError("A JSON object with scalar values is required.")
        return {key: "" if value is None else str(value) for key, value in data.items()}
    return request.POST


def _invalid_payload_response(request):
    message = "The request payload is invalid. Check the submitted fields and try again."
    if _wants_json(request):
        return JsonResponse({"ok": False, "error": message}, status=400)
    messages.error(request, message)
    return redirect(
        safe_redirect_target(request, request.META.get("HTTP_REFERER"), "rides:dashboard")
    )


def _vehicle_publication_block_message(verification_status):
    if verification_status == "pending":
        return "Your vehicle is pending verification. Please wait for Campus Admin approval before publishing a ride."
    if verification_status == "rejected":
        return "Your vehicle was rejected. Update its documents in My Garage and wait for approval before publishing a ride."
    return "Select a verified vehicle before publishing a ride."


def _render_map_page(request, template_name, context):
    response = render(request, template_name, context)
    if context["mapbox_public_token"]:
        response["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def _parse_optional_coordinate(raw_lat, raw_lng):
    lat_str = (raw_lat or "").strip()
    lng_str = (raw_lng or "").strip()
    if not lat_str and not lng_str:
        return None, None
    if not lat_str or not lng_str:
        raise ValueError("Both latitude and longitude are required.")
    try:
        lat = float(lat_str)
        lng = float(lng_str)
    except ValueError:
        raise ValueError("Coordinates must be numeric.") from None
    if not (math.isfinite(lat) and math.isfinite(lng)):
        raise ValueError("Coordinates must be finite.")
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        raise ValueError("Coordinates out of range.")
    return round(lat, 6), round(lng, 6)


def _haversine_meters(lat1, lng1, lat2, lng2):
    earth_radius_m = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return round(earth_radius_m * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)))


def _format_distance_away(meters):
    if meters is None:
        return None
    if meters < 1000:
        return f"{int(meters)} m away"
    return f"{meters / 1000:.1f} km away"


@login_required
def dashboard_view(request):
    """Home Student Dashboard with Passenger Mode and Host Mode."""
    user = request.user
    raw_pickup = request.GET.get("pickup", "").strip()
    pickup = raw_pickup or "FC Road, Shivajinagar"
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

    user_vehicles = list(Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at"))
    user_vehicle = user_vehicles[0] if user_vehicles else None
    has_verified_vehicle = any(vehicle.verification_status == "verified" for vehicle in user_vehicles)
    published_pools = list(
        RidePool.objects.select_related("vehicle")
        .filter(host=user)
        .exclude(status="cancelled")
        .order_by("-created_at")
    )
    host_pool = published_pools[0] if published_pools else None

    incoming_requests = list(
        RideBooking.objects.select_related("rider", "pool")
        .filter(pool__host=user, status="requested")
        .order_by("-booked_at")
    )
    hosted_confirmed = list(
        RideBooking.objects.select_related("rider", "pool")
        .filter(pool__host=user, status="confirmed")
        .order_by("pool__departure_time")
    )
    started_active_booking = (
        RideBooking.objects.select_related("pool", "pool__host")
        .filter(rider=user, status="confirmed", started_at__isnull=False)
        .order_by("-started_at")
        .first()
    )

    wallet = _ensure_wallet(user)
    active_pass = CampusPass.objects.filter(user=user, is_active=True).first()
    best_pool = matched_pools[0] if matched_pools else None
    avg_pickup = (
        round(sum(p.pickup_eta_minutes for p in matched_pools) / len(matched_pools), 1)
        if matched_pools
        else 3.5
    )

    week_ago = timezone.now() - timedelta(days=7)
    weekly_rides_count = (
        RideBooking.objects.filter(
            Q(rider=user) | Q(pool__host=user),
            booked_at__gte=week_ago,
            status__in=["confirmed", "completed"],
        ).count()
    )

    rider_kpis = [
        {
            "label": "Nearby bike pools",
            "val": str(len(matched_pools)),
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
            "sub": f"{weekly_rides_count} commutes this week · {user.total_pools} total",
            "sub_class": "text-park-green",
            "icon": "eco",
            "icon_class": "text-park-green",
        },
        {
            "label": "Helmet & Wallet",
            "val": f"₹{wallet.balance}",
            "sub": "ISI helmet verified" if (not user_vehicle or user_vehicle.spare_helmet_verified) else "Check helmet in Garage",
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
            "sub": "Pending passenger approvals",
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
            "label": "Published rides",
            "val": str(len(published_pools)),
            "sub": f"{max(host_completed_count, 31) if user.username == 'aarav' else host_completed_count} pillions shared",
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

    return _render_map_page(
        request,
        "rides/dashboard.html",
        {
            "active_nav": "pools",
            "active_role": active_role,
            "pickup": pickup,
            "has_explicit_pickup": bool(raw_pickup),
            "drop": drop,
            "mapbox_public_token": settings.MAPBOX_PUBLIC_TOKEN,
            "gender_match": gender_match,
            "active_tag": active_tag,
            "matched_pools": matched_pools,
            "published_pools": published_pools,
            "incoming_requests": incoming_requests,
            "hosted_confirmed": hosted_confirmed,
            "started_active_booking": started_active_booking,
            "user_vehicle": user_vehicle,
            "user_vehicles": user_vehicles,
            "has_verified_vehicle": has_verified_vehicle,
            "host_pool": host_pool,
            "wallet": wallet,
            "active_pass": active_pass,
            "rider_kpis": rider_kpis,
            "host_kpis": host_kpis,
            "weekly_rides_count": weekly_rides_count,
        },
    )


@login_required
def explore_view(request):
    """Explore Rides: full search, date/time, gender, EV, and fare filters + Host Modal."""
    user = request.user
    pickup = request.GET.get("pickup", "").strip()
    drop = request.GET.get("drop", "").strip()
    date_filter = request.GET.get("date", "").strip()
    time_slot = request.GET.get("time_slot", "any").lower()
    gender_filter = request.GET.get("gender", "any").lower()
    ev_filter = request.GET.get("ev", "all").lower()
    max_fare_raw = request.GET.get("max_fare", "").strip()
    active_role = request.GET.get("role", "ride")

    pools = (
        RidePool.objects.select_related("host", "vehicle")
        .filter(status="active", available_seats__gt=0)
        .exclude(host=user)
    )

    if pickup:
        pools = pools.filter(Q(origin__icontains=pickup) | Q(corridor_via__icontains=pickup))
    if drop:
        pools = pools.filter(Q(destination__icontains=drop) | Q(corridor_via__icontains=drop))
    if gender_filter in ("women_only", "men_only"):
        pools = pools.filter(gender_preference=gender_filter)
    if user.gender == "female":
        pools = pools.exclude(gender_preference="men_only")
    elif user.gender == "male":
        pools = pools.exclude(gender_preference="women_only")
    else:
        pools = pools.filter(gender_preference="any")
    if ev_filter == "ev":
        pools = pools.filter(is_ev=True)
    if max_fare_raw:
        try:
            pools = pools.filter(fare_per_seat__lte=int(max_fare_raw))
        except ValueError:
            pass
    if date_filter:
        try:
            target_date = datetime.strptime(date_filter, "%Y-%m-%d").date()
            pools = pools.filter(departure_time__date=target_date)
        except ValueError:
            pass

    user_bookings_map = {
        b.pool_id: b
        for b in RideBooking.objects.filter(
            rider=user, status__in=["requested", "confirmed"]
        )
    }

    matched_pools = []
    for pool in pools:
        local_hour = timezone.localtime(pool.departure_time).hour
        if time_slot == "morning" and not (5 <= local_hour < 12):
            continue
        if time_slot == "afternoon" and not (12 <= local_hour < 17):
            continue
        if time_slot == "evening" and not (17 <= local_hour <= 23):
            continue
        pool.computed_score = pool.compute_match_score(pickup or "FC Road", drop or "Hinjawadi", "no", user)
        pool.user_booking = user_bookings_map.get(pool.id)
        matched_pools.append(pool)
    matched_pools.sort(key=lambda p: p.computed_score, reverse=True)

    user_vehicles = list(Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at"))
    user_vehicle = user_vehicles[0] if user_vehicles else None
    has_verified_vehicle = any(vehicle.verification_status == "verified" for vehicle in user_vehicles)
    wallet = _ensure_wallet(user)
    active_pass = CampusPass.objects.filter(user=user, is_active=True).first()

    return _render_map_page(
        request,
        "rides/explore.html",
        {
            "active_nav": "explore",
            "active_role": active_role,
            "pickup": pickup or "FC Road, Shivajinagar",
            "drop": drop or "Hinjawadi Phase 1",
            "raw_pickup": pickup,
            "has_explicit_pickup": bool(pickup),
            "raw_drop": drop,
            "mapbox_public_token": settings.MAPBOX_PUBLIC_TOKEN,
            "date_filter": date_filter,
            "time_slot": time_slot,
            "gender_filter": gender_filter,
            "ev_filter": ev_filter,
            "max_fare": max_fare_raw,
            "matched_pools": matched_pools,
            "user_vehicle": user_vehicle,
            "user_vehicles": user_vehicles,
            "has_verified_vehicle": has_verified_vehicle,
            "wallet": wallet,
            "active_pass": active_pass,
        },
    )


@login_required
@require_POST
def host_route_view(request):
    """Create or update a student's hosted ride pool (from Host Mode form or Host a Ride modal)."""
    try:
        data = _parse_payload(request)
    except ValueError:
        return _invalid_payload_response(request)
    user = request.user

    origin = (data.get("origin") or "").strip() or "FC Road, Shivajinagar"
    destination = (data.get("destination") or "").strip() or "Hinjawadi Phase 1"
    corridor_via = (data.get("corridor_via") or "").strip() or "Ganeshkhind & Baner Rd"
    if max(len(origin), len(destination), len(corridor_via)) > 160:
        return _invalid_payload_response(request)
    seats_raw = str(data.get("available_seats", "1")).strip()
    try:
        seats = max(0, min(4, int(seats_raw.split()[0])))
    except (ValueError, IndexError):
        seats = 1

    gender_pref_raw = (data.get("gender_match") or data.get("gender_preference") or "any").lower()
    if gender_pref_raw in ("women_only", "men_only", "any"):
        gender_pref = gender_pref_raw
    elif gender_pref_raw == "yes":
        if user.gender == "female":
            gender_pref = "women_only"
        elif user.gender == "male":
            gender_pref = "men_only"
        else:
            gender_pref = "any"
    else:
        gender_pref = "any"

    raw_distance_km = (data.get("distance_km") or "").strip()
    distance_km_val = None
    if raw_distance_km:
        try:
            distance_km_val = max(0.5, min(150.0, float(raw_distance_km)))
        except (TypeError, ValueError):
            distance_km_val = None

    est = estimate_rapido_fares(
        distance_km_val if distance_km_val is not None else 12.4,
        is_ev=False,
    )
    raw_fare = (data.get("fare_per_seat") or "").strip()
    try:
        fare = max(10, min(500, int(raw_fare))) if raw_fare else est["fare_per_seat"]
    except (TypeError, ValueError):
        fare = est["fare_per_seat"]

    dep_dt = timezone.now() + timedelta(minutes=20)
    dep_date_str = (data.get("departure_date") or "").strip()
    dep_time_str = (data.get("departure_time") or "").strip()
    if dep_date_str and dep_time_str:
        try:
            naive_dt = datetime.strptime(f"{dep_date_str} {dep_time_str}", "%Y-%m-%d %H:%M")
            dep_dt = timezone.make_aware(naive_dt, timezone.get_current_timezone())
        except ValueError:
            pass

    is_recurring = str(data.get("is_recurring", "")).lower() in ("true", "1", "on", "yes")
    recurring_days = (data.get("recurring_days") or "").strip() or ("Mon–Fri" if is_recurring else "")
    spare_helmet = str(data.get("spare_helmet_ready", "on")).lower() in ("true", "1", "on", "yes")

    vehicle_id = data.get("vehicle_id")
    vehicle = None
    if vehicle_id:
        if not vehicle_id.isascii() or not vehicle_id.isdecimal():
            return _invalid_payload_response(request)
        vehicle = Vehicle.objects.filter(id=int(vehicle_id), owner=user).first()
        if not vehicle:
            return _invalid_payload_response(request)
        if vehicle.verification_status != "verified":
            message = _vehicle_publication_block_message(vehicle.verification_status)
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect(
                safe_redirect_target(
                    request, request.META.get("HTTP_REFERER"), "rides:dashboard"
                )
            )
    if vehicle is None:
        vehicle = (
            Vehicle.objects.filter(owner=user, verification_status="verified")
            .order_by("-is_primary", "-updated_at")
            .first()
        )
    if vehicle is None:
        unverified_vehicle = (
            Vehicle.objects.filter(owner=user)
            .exclude(verification_status="verified")
            .order_by("-is_primary", "-updated_at")
            .first()
        )
        message = (
            _vehicle_publication_block_message(unverified_vehicle.verification_status)
            if unverified_vehicle
            else "Add a verified vehicle before publishing a ride."
        )
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": message}, status=400)
        messages.error(request, message)
        if unverified_vehicle:
            return redirect(
                safe_redirect_target(
                    request, request.META.get("HTTP_REFERER"), "rides:dashboard"
                )
            )
        return redirect("rides:garage")

    status = "paused" if seats == 0 else "active"
    mode = data.get("mode", "update_or_create")
    if mode not in ("create", "update_or_create", "update_latest"):
        return _invalid_payload_response(request)
    pool_id = data.get("pool_id")

    pool = None
    if mode != "create":
        if pool_id:
            if not pool_id.isascii() or not pool_id.isdecimal():
                return _invalid_payload_response(request)
            pool = RidePool.objects.filter(id=int(pool_id), host=user).first()
            if not pool:
                return _invalid_payload_response(request)
        else:
            pool = (
                RidePool.objects.filter(host=user)
                .exclude(status="cancelled")
                .order_by("-created_at")
                .first()
            )

    pool_existed = pool is not None
    if pool:
        pool.origin = origin
        pool.destination = destination
        pool.corridor_via = corridor_via
        pool.departure_time = dep_dt
        pool.available_seats = seats
        pool.total_seats = max(seats, 1)
        pool.fare_per_seat = fare
        if distance_km_val is not None:
            pool.distance_km = Decimal(str(round(distance_km_val, 1)))
        pool.solo_cab_fare = estimate_rapido_fares(pool.distance_km, is_ev=pool.is_ev)["solo_cab_fare"]
        pool.gender_preference = gender_pref
        pool.is_recurring = is_recurring
        pool.recurring_days = recurring_days
        pool.spare_helmet_ready = spare_helmet
        pool.status = status
        if vehicle:
            pool.vehicle = vehicle
            pool.is_ev = vehicle.is_ev
        pool.save()
    else:
        pool_is_ev = vehicle.is_ev if vehicle else False
        pool_distance = Decimal(str(round(distance_km_val, 1))) if distance_km_val is not None else Decimal("12.4")
        pool_est = estimate_rapido_fares(pool_distance, is_ev=pool_is_ev)
        pool = RidePool.objects.create(
            host=user,
            vehicle=vehicle,
            origin=origin,
            destination=destination,
            corridor_via=corridor_via,
            departure_time=dep_dt,
            distance_km=pool_distance,
            available_seats=seats,
            total_seats=max(seats, 1),
            fare_per_seat=fare,
            solo_cab_fare=pool_est["solo_cab_fare"],
            gender_preference=gender_pref,
            is_ev=pool_is_ev,
            is_recurring=is_recurring,
            recurring_days=recurring_days,
            spare_helmet_ready=spare_helmet,
            status=status,
        )

    create_user_notification(
        user=user,
        category="booking",
        title="Host ride published" if not pool_existed else "Host route updated",
        message=f"{origin} → {destination} via {corridor_via} ({'Paused' if seats == 0 else f'{seats} seat(s) open'})",
        link_url="/dashboard/?role=owner",
    )
    notify_staff_admins(
        category="booking",
        title="Ride pool updated" if pool_existed else "New ride hosted",
        message=f"{user.display_name}: {origin} → {destination} (₹{fare}/seat).",
        link_url="/admin-panel/?section=rides",
    )

    if _wants_json(request):
        return JsonResponse(
            {
                "ok": True,
                "pool_id": pool.id,
                "status": status,
                "origin": origin,
                "destination": destination,
                "seats": seats,
                "gender_match": "Yes" if gender_pref != "any" else "No",
                "vehicle_label": vehicle.make_model if vehicle else "Honda Activa 6G",
            }
        )

    action_verb = "updated" if pool_existed else "saved"
    messages.success(request, f"Ride pool {action_verb}: {origin} → {destination} (₹{fare}/seat).")
    return redirect("/dashboard/?role=owner")


@login_required
@require_POST
def manage_host_pool_view(request, pool_id):
    """Pause, resume, or cancel one of the student's published ride pools."""
    action = request.POST.get("pool_action", "")
    with transaction.atomic():
        pool = get_object_or_404(RidePool.objects.select_for_update(), id=pool_id, host=request.user)
        if action == "pause":
            pool.status = "paused"
            pool.save(update_fields=["status"])
            notify_staff_admins(
                category="alert",
                title="Host paused ride",
                message=f"{request.user.display_name} paused {pool.origin} → {pool.destination}.",
                link_url="/admin-panel/?section=rides",
            )
            messages.info(request, f"Paused pool {pool.origin} → {pool.destination}.")
        elif action == "resume":
            if pool.available_seats == 0:
                pool.available_seats = 1
            pool.status = "active"
            pool.save(update_fields=["status", "available_seats"])
            notify_staff_admins(
                category="booking",
                title="Host resumed ride",
                message=f"{request.user.display_name} resumed {pool.origin} → {pool.destination}.",
                link_url="/admin-panel/?section=rides",
            )
            messages.success(request, f"Resumed pool {pool.origin} → {pool.destination}.")
        elif action == "cancel":
            pool.status = "cancelled"
            pool.save(update_fields=["status"])
            active_bookings = RideBooking.objects.select_related("rider").select_for_update().filter(
                pool=pool, status__in=["requested", "confirmed"]
            )
            for b in active_bookings:
                was_confirmed = b.status == "confirmed"
                b.status = "cancelled"
                b.save(update_fields=["status"])
                if was_confirmed:
                    refund_confirmed_booking(b, f"Host cancelled refund · {b.pickup_point}")
                create_user_notification(
                    user=b.rider,
                    category="alert",
                    title="Hosted ride cancelled",
                    message=f"{request.user.display_name} cancelled {pool.origin} → {pool.destination}. Any fare paid has been refunded.",
                    link_url="/commutes/",
                )
            notify_staff_admins(
                category="alert",
                title="Host cancelled ride",
                message=f"{request.user.display_name} cancelled {pool.origin} → {pool.destination}.",
                link_url="/admin-panel/?section=rides",
            )
            messages.info(request, f"Cancelled pool {pool.origin} → {pool.destination}.")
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

        if not _gender_preference_allows(pool, user):
            message = "This ride pool is not available for your gender preference."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect("rides:explore")

        if not pool.vehicle_id or pool.vehicle.verification_status != "verified":
            message = "This ride pool's vehicle is not currently verified."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect("rides:explore")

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

        try:
            data = _parse_payload(request)
        except ValueError:
            return _invalid_payload_response(request)
        pickup = (data.get("pickup_point") or pool.origin).strip()
        drop = (data.get("drop_point") or pool.destination).strip()
        carries_own_helmet = str(data.get("carries_own_helmet", "")).lower() in ("true", "1", "yes", "on")
        payment_choice = (data.get("payment_source") or "auto").lower()
        raw_tip = str(data.get("tip_amount") or "0").strip()
        try:
            tip_amount = int(raw_tip) if raw_tip else 0
        except (TypeError, ValueError):
            return _invalid_payload_response(request)
        if (
            len(pickup) > 160
            or len(drop) > 160
            or payment_choice not in ("auto", "wallet", "pass")
            or tip_amount < 0
            or tip_amount > 200
        ):
            return _invalid_payload_response(request)
        try:
            pickup_lat, pickup_lng = _parse_optional_coordinate(
                data.get("pickup_lat"), data.get("pickup_lng")
            )
            rider_lat, rider_lng = _parse_optional_coordinate(
                data.get("rider_lat"), data.get("rider_lng")
            )
        except ValueError:
            return _invalid_payload_response(request)
        pin = f"{secrets.randbelow(9000) + 1000}"

        wallet, _ = WalletAccount.objects.select_for_update().get_or_create(user=user)
        active_pass = CampusPass.objects.select_for_update().filter(
            user=user, is_active=True, rides_remaining__gt=0
        ).first()

        used_pass = False
        if payment_choice == "pass" and not active_pass:
            message = "No active Campus Pass with rides remaining. Choose Split Wallet to book."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect("rides:dashboard")
        if active_pass and payment_choice != "wallet":
            if tip_amount > 0 and wallet.balance < tip_amount:
                message = f"Your wallet balance is too low for the ₹{tip_amount} tip."
                if _wants_json(request):
                    return JsonResponse({"ok": False, "error": message}, status=400)
                messages.error(request, message)
                return redirect("wallet:wallet")
            active_pass.rides_remaining -= 1
            if active_pass.rides_remaining == 0:
                active_pass.is_active = False
            active_pass.save(update_fields=["rides_remaining", "is_active"])
            if tip_amount > 0:
                wallet.balance -= tip_amount
            payment_method = f"Campus Pass + ₹{tip_amount} tip" if tip_amount > 0 else "Campus Pass"
            used_pass = True
        else:
            total_debit = pool.fare_per_seat + tip_amount
            if wallet.balance < total_debit:
                message = "Your wallet balance is too low to book this ride."
                if _wants_json(request):
                    return JsonResponse({"ok": False, "error": message}, status=400)
                messages.error(request, message)
                return redirect("wallet:wallet")
            wallet.balance -= total_debit
            payment_method = f"Wallet (incl. ₹{tip_amount} tip)" if tip_amount > 0 else "Wallet"

        wallet.total_saved_vs_cab += max(pool.solo_cab_fare - pool.fare_per_seat, 0)
        wallet.save()

        rider_debit_amount = -tip_amount if used_pass else -(pool.fare_per_seat + tip_amount)
        WalletTransaction.objects.create(
            wallet=wallet,
            tx_type="ride_debit",
            title=f"Pool split · {pickup} → {drop}",
            subtitle=f"{timezone.localtime().strftime('%d %b')} · {pool.host.short_name}",
            method=payment_method,
            amount=rider_debit_amount,
            balance_after=wallet.balance,
        )

        host_credit = pool.fare_per_seat + tip_amount
        host_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(user=pool.host)
        host_wallet.balance += host_credit
        host_wallet.host_earnings_total += host_credit
        host_wallet.save()
        WalletTransaction.objects.create(
            wallet=host_wallet,
            tx_type="host_credit",
            title=f"Ride Host offset · {user.short_name}",
            subtitle=(
                f"{timezone.localtime().strftime('%d %b')} · {pickup}"
                + (f" (+₹{tip_amount} tip)" if tip_amount > 0 else "")
            ),
            method="Host payout",
            amount=host_credit,
            balance_after=host_wallet.balance,
        )

        booking = RideBooking.objects.create(
            pool=pool,
            rider=user,
            pickup_point=pickup,
            drop_point=drop,
            pickup_lat=pickup_lat,
            pickup_lng=pickup_lng,
            rider_lat=rider_lat,
            rider_lng=rider_lng,
            rider_location_updated_at=timezone.now() if rider_lat is not None else None,
            boarding_pin=pin,
            carries_own_helmet=carries_own_helmet,
            status="confirmed",
            fare_amount=pool.fare_per_seat,
            tip_amount=tip_amount,
            co2_saved_kg=Decimal(str(pool.co2_estimate_kg)),
            campus_pass=active_pass if used_pass else None,
            host_payout_settled=True,
        )

        pool.available_seats -= 1
        pool.save(update_fields=["available_seats"])

        tip_note = f" + ₹{tip_amount} tip" if tip_amount > 0 else ""
        create_user_notification(
            user=user,
            category="booking",
            title=f"Boarding PIN {pin} confirmed",
            message=f"{pool.host.display_name} ({pool.vehicle.make_model if pool.vehicle else 'Bike'}) · {pickup} → {drop}{tip_note}.",
            link_url="/commutes/",
        )
        create_user_notification(
            user=pool.host,
            category="booking",
            title="New pillion joined",
            message=f"{user.display_name} booked your pool ({pickup} → {drop}) · +₹{host_credit}{tip_note}. Ask the rider for their 4-digit boarding PIN at pickup.",
            link_url="/dashboard/?role=owner",
        )
        notify_staff_admins(
            category="booking",
            title="New ride booking",
            message=f"{user.display_name} joined {pool.host.display_name}: {pickup} → {drop}.",
            link_url="/admin-panel/?section=rides",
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
    try:
        data = _parse_payload(request)
    except ValueError:
        return _invalid_payload_response(request)
    decision = (data.get("decision") or "").lower()
    if decision not in ("accept", "decline"):
        return JsonResponse({"ok": False, "error": "Invalid decision."}, status=400)

    with transaction.atomic():
        booking_ref = get_object_or_404(
            RideBooking.objects.only("id", "pool_id"), id=booking_id
        )
        pool = get_object_or_404(
            RidePool.objects.select_for_update(), id=booking_ref.pool_id, host=request.user
        )
        booking = get_object_or_404(
            RideBooking.objects.select_related("rider").select_for_update(),
            id=booking_id,
            pool=pool,
        )
        if booking.status != "requested":
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": "Request already handled."}, status=400)
            return redirect("/dashboard/?role=owner")

        if decision == "accept":
            if pool.status != "active" or pool.available_seats < 1:
                message = "This pool has no remaining seats."
                if _wants_json(request):
                    return JsonResponse({"ok": False, "error": message}, status=400)
                messages.error(request, message)
                return redirect("/dashboard/?role=owner")

            if not _gender_preference_allows(pool, booking.rider):
                message = "This rider does not meet the pool's gender preference."
                if _wants_json(request):
                    return JsonResponse({"ok": False, "error": message}, status=400)
                messages.error(request, message)
                return redirect("/dashboard/?role=owner")
            if not pool.vehicle_id or pool.vehicle.verification_status != "verified":
                message = "This ride pool's vehicle is not currently verified."
                if _wants_json(request):
                    return JsonResponse({"ok": False, "error": message}, status=400)
                messages.error(request, message)
                return redirect("/dashboard/?role=owner")

            rider_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
                user=booking.rider
            )
            active_pass = (
                CampusPass.objects.select_for_update()
                .filter(user=booking.rider, is_active=True, rides_remaining__gt=0)
                .first()
            )
            if active_pass:
                active_pass.rides_remaining -= 1
                if active_pass.rides_remaining == 0:
                    active_pass.is_active = False
                active_pass.save(update_fields=["rides_remaining", "is_active"])
                booking.campus_pass = active_pass
                payment_method = "Campus Pass"
            else:
                if rider_wallet.balance < booking.fare_amount:
                    message = "The rider's wallet balance is too low to confirm this ride."
                    if _wants_json(request):
                        return JsonResponse({"ok": False, "error": message}, status=400)
                    messages.error(request, message)
                    return redirect("/dashboard/?role=owner")
                rider_wallet.balance -= booking.fare_amount
                rider_wallet.save(update_fields=["balance", "updated_at"])
                booking.campus_pass = None
                payment_method = "Wallet"
            WalletTransaction.objects.create(
                wallet=rider_wallet,
                tx_type="ride_debit",
                title=f"Pool split · {booking.pickup_point} → {booking.drop_point}",
                subtitle=f"{timezone.localtime().strftime('%d %b')} · {pool.host.short_name}",
                method=payment_method,
                amount=0 if active_pass else -booking.fare_amount,
                balance_after=rider_wallet.balance,
            )

            booking.status = "confirmed"
            booking.host_payout_settled = True
            booking.save(update_fields=["status", "campus_pass", "host_payout_settled"])
            pool.available_seats -= 1
            pool.save(update_fields=["available_seats"])

            host_wallet, _ = WalletAccount.objects.select_for_update().get_or_create(
                user=request.user
            )
            host_wallet.balance += booking.fare_amount
            host_wallet.host_earnings_total += booking.fare_amount
            host_wallet.save(update_fields=["balance", "host_earnings_total", "updated_at"])
            WalletTransaction.objects.create(
                wallet=host_wallet,
                tx_type="host_credit",
                title=f"Ride Host offset · {booking.rider.short_name}",
                subtitle=f"{timezone.localtime().strftime('%d %b')} · {booking.pickup_point}",
                method="Host payout",
                amount=booking.fare_amount,
                balance_after=host_wallet.balance,
            )
            create_user_notification(
                user=booking.rider,
                category="booking",
                title=f"Pillion accepted · PIN {booking.boarding_pin}",
                message=f"{request.user.display_name} accepted your pickup at {booking.pickup_point}.",
                link_url="/commutes/",
            )
            msg = "Pillion confirmed. Ask the rider for their 4-digit PIN to start the ride."
        else:
            booking.status = "declined"
            booking.save(update_fields=["status"])
            create_user_notification(
                user=booking.rider,
                category="alert",
                title="Pillion request declined",
                message=f"{request.user.display_name} could not accommodate the detour at {booking.pickup_point}.",
                link_url="/dashboard/",
            )
            msg = "Request declined."

    if _wants_json(request):
        return JsonResponse({"ok": True, "decision": decision, "message": msg})
    messages.success(request, msg)
    return redirect("/dashboard/?role=owner")


@login_required
def commutes_view(request):
    """My Commutes: Active Boarding Pass, Upcoming Rides, and Ride History with Ratings."""
    user = request.user
    confirmed_as_rider = list(
        RideBooking.objects.select_related("pool", "pool__host", "pool__vehicle")
        .filter(rider=user, status__in=["confirmed", "requested"])
        .order_by("pool__departure_time")
    )
    active_booking = next((b for b in confirmed_as_rider if b.status == "confirmed"), None)
    scheduled_bookings = [b for b in confirmed_as_rider if active_booking is None or b.id != active_booking.id]

    hosted_upcoming = list(
        RideBooking.objects.select_related("pool", "pool__vehicle", "rider")
        .filter(pool__host=user, status="confirmed")
        .order_by("pool__departure_time")
    )

    history_bookings = list(
        RideBooking.objects.select_related("pool", "pool__host", "pool__vehicle", "rider")
        .filter(Q(pool__host=user) | Q(rider=user), status__in=["completed", "cancelled", "declined"])
        .distinct()
        .order_by("-booked_at")
    )

    reviewed_booking_ids = set(
        RideFeedback.objects.filter(reviewer=user).values_list("booking_id", flat=True)
    )
    for b in history_bookings:
        b.user_has_reviewed = b.id in reviewed_booking_ids
        b.is_host_view = b.pool.host_id == user.id

    return _render_map_page(
        request,
        "rides/commutes.html",
        {
            "active_nav": "trips",
            "active_booking": active_booking,
            "has_started_active_booking": bool(active_booking and active_booking.started_at),
            "scheduled_bookings": scheduled_bookings,
            "hosted_upcoming": hosted_upcoming,
            "history_bookings": history_bookings,
            "mapbox_public_token": settings.MAPBOX_PUBLIC_TOKEN,
        },
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def booking_rider_location_view(request, booking_id):
    """Fetch rider location/distance for host or let rider push live device GPS."""
    booking = get_object_or_404(
        RideBooking.objects.select_related("pool", "pool__host", "rider"),
        Q(pool__host=request.user) | Q(rider=request.user),
        id=booking_id,
    )

    if request.method == "POST":
        if booking.rider_id != request.user.id:
            message = "Only the booking rider can update their live location."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=403)
            messages.error(request, message)
            return redirect("rides:commutes")
        if booking.status not in ("requested", "confirmed"):
            message = "Live location can only be updated for an active or pending booking."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect("rides:commutes")
        try:
            data = _parse_payload(request)
            lat, lng = _parse_optional_coordinate(
                data.get("rider_lat") or data.get("lat"),
                data.get("rider_lng") or data.get("lng"),
            )
        except ValueError:
            return _invalid_payload_response(request)
        if lat is None or lng is None:
            return _invalid_payload_response(request)

        booking.rider_lat = lat
        booking.rider_lng = lng
        booking.rider_location_updated_at = timezone.now()
        booking.save(update_fields=["rider_lat", "rider_lng", "rider_location_updated_at"])
        message = "Live location shared with your ride host."
        if _wants_json(request):
            return JsonResponse(
                {
                    "ok": True,
                    "booking_id": booking.id,
                    "rider_lat": lat,
                    "rider_lng": lng,
                    "updated_at": booking.rider_location_updated_at.isoformat(),
                    "message": message,
                }
            )
        messages.success(request, message)
        return redirect("rides:commutes")

    try:
        host_lat, host_lng = _parse_optional_coordinate(
            request.GET.get("host_lat"), request.GET.get("host_lng")
        )
        viewer_rider_lat, viewer_rider_lng = _parse_optional_coordinate(
            request.GET.get("rider_lat"), request.GET.get("rider_lng")
        )
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid host coordinates."}, status=400)

    is_host = request.user.id == booking.pool.host_id
    is_rider = request.user.id == booking.rider_id

    # Persist the caller's own fresh device GPS automatically so both sides see real-time positions
    if is_host and host_lat is not None and host_lng is not None:
        booking.host_lat = host_lat
        booking.host_lng = host_lng
        booking.host_location_updated_at = timezone.now()
        booking.save(update_fields=["host_lat", "host_lng", "host_location_updated_at"])
    elif is_rider and viewer_rider_lat is not None and viewer_rider_lng is not None:
        booking.rider_lat = viewer_rider_lat
        booking.rider_lng = viewer_rider_lng
        booking.rider_location_updated_at = timezone.now()
        booking.save(update_fields=["rider_lat", "rider_lng", "rider_location_updated_at"])

    rider_lat, rider_lng, source = booking.best_rider_coordinates()
    effective_host_lat = booking.host_lat if host_lat is None else host_lat
    effective_host_lng = booking.host_lng if host_lng is None else host_lng
    distance_meters = (
        _haversine_meters(effective_host_lat, effective_host_lng, rider_lat, rider_lng)
        if effective_host_lat is not None
        and effective_host_lng is not None
        and rider_lat is not None
        and rider_lng is not None
        else None
    )
    return JsonResponse(
        {
            "ok": True,
            "booking_id": booking.id,
            "viewer_role": "host" if is_host else "rider",
            "host_name": booking.pool.host.display_name,
            "rider_name": booking.rider.display_name,
            "pickup_point": booking.pickup_point,
            "drop_point": booking.drop_point,
            "status": booking.status,
            "started": bool(booking.started_at),
            "rider_lat": rider_lat,
            "rider_lng": rider_lng,
            "host_lat": booking.host_lat,
            "host_lng": booking.host_lng,
            "host_updated_at": (
                booking.host_location_updated_at.isoformat()
                if booking.host_location_updated_at
                else None
            ),
            "location_source": source,
            "updated_at": (
                booking.rider_location_updated_at.isoformat()
                if booking.rider_location_updated_at
                else None
            ),
            "distance_meters": distance_meters,
            "distance_label": _format_distance_away(distance_meters),
        }
    )


@login_required
@require_POST
def cancel_booking_view(request, booking_id):
    """Cancel an active or scheduled ride booking and restore the seat."""
    with transaction.atomic():
        booking_ref = get_object_or_404(
            RideBooking.objects.only("id", "pool_id"),
            id=booking_id,
            rider=request.user,
        )
        pool = get_object_or_404(
            RidePool.objects.select_for_update(), id=booking_ref.pool_id
        )
        booking = get_object_or_404(
            RideBooking.objects.select_related("pool", "pool__host").select_for_update(),
            id=booking_id,
            pool=pool,
            rider=request.user,
        )
        if booking.status in ("confirmed", "requested"):
            was_confirmed = booking.status == "confirmed"
            booking.status = "cancelled"
            booking.save(update_fields=["status"])

            if was_confirmed:
                booking.pool.available_seats += 1
                booking.pool.save(update_fields=["available_seats"])
                refund_confirmed_booking(booking, f"Ride cancelled refund · {booking.pickup_point}")
            create_user_notification(
                user=pool.host,
                category="alert",
                title="Rider cancelled booking",
                message=f"{request.user.display_name} cancelled boarding PIN {booking.boarding_pin}. Seat reopened.",
                link_url="/dashboard/?role=owner",
            )
            notify_staff_admins(
                category="alert",
                title="Rider cancelled booking",
                message=(
                    f"{request.user.display_name} cancelled on "
                    f"{pool.origin} → {pool.destination}. Seat reopened."
                ),
                link_url="/admin-panel/?section=rides",
                exclude_user_id=pool.host_id,
            )
    messages.info(request, "Ride cancelled. Any paid fare has been returned.")
    return redirect("rides:commutes")


@login_required
@require_POST
def start_booking_view(request, booking_id):
    """Verify the rider's boarding PIN and start their confirmed ride."""
    try:
        data = _parse_payload(request)
    except ValueError:
        return _invalid_payload_response(request)
    pin = (data.get("boarding_pin") or "").strip()
    if len(pin) != 4 or not pin.isascii() or not pin.isdecimal():
        message = "Enter the 4-digit PIN provided by the rider."
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": message}, status=400)
        messages.error(request, message)
        return redirect("rides:commutes")

    with transaction.atomic():
        booking_ref = get_object_or_404(
            RideBooking.objects.only("id", "pool_id"), id=booking_id
        )
        pool = get_object_or_404(
            RidePool.objects.select_for_update(), id=booking_ref.pool_id, host=request.user
        )
        booking = get_object_or_404(
            RideBooking.objects.select_for_update().select_related("rider"),
            id=booking_id,
            pool=pool,
        )
        if booking.status != "confirmed":
            message = "Only a confirmed ride can be started."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect("rides:commutes")
        if booking.started_at:
            message = "This ride has already been started."
            if _wants_json(request):
                return JsonResponse({"ok": True, "message": message})
            messages.info(request, message)
            return redirect("rides:commutes")
        if not secrets.compare_digest(pin, booking.boarding_pin):
            message = "That PIN does not match. Ask the rider to confirm their 4-digit boarding PIN."
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": message}, status=400)
            messages.error(request, message)
            return redirect("rides:commutes")

        booking.started_at = timezone.now()
        booking.save(update_fields=["started_at"])
        create_user_notification(
            user=booking.rider,
            category="booking",
            title="Ride started",
            message=f"{pool.host.display_name} verified your boarding PIN. Your ride is now in progress.",
            link_url="/commutes/",
        )

    message = "PIN verified. Ride started."
    if _wants_json(request):
        return JsonResponse({"ok": True, "message": message})
    messages.success(request, message)
    return redirect("rides:commutes")


@login_required
@require_POST
def complete_booking_view(request, booking_id):
    """Complete an active ride, update green streak & CO2 stats."""
    with transaction.atomic():
        booking_ref = get_object_or_404(
            RideBooking.objects.only("id", "pool_id"), id=booking_id
        )
        pool = get_object_or_404(
            RidePool.objects.select_for_update(), id=booking_ref.pool_id
        )
        booking = get_object_or_404(
            RideBooking.objects.select_related("pool", "pool__host", "rider").select_for_update(),
            id=booking_id,
            pool=pool,
        )
        if booking.rider_id != request.user.id and booking.pool.host_id != request.user.id:
            messages.error(request, "Not authorized to complete this booking.")
            return redirect("rides:commutes")

        if booking.status != "confirmed":
            messages.error(request, "Only a confirmed ride can be completed.")
            return redirect("rides:commutes")
        if not booking.started_at:
            messages.error(request, "The host must verify the rider's 4-digit PIN before the ride can be completed.")
            return redirect("rides:commutes")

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

        create_user_notification(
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
    if booking.status != "completed":
        messages.error(request, "You can only rate a completed ride.")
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

    create_user_notification(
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
    """My Garage: register multiple vehicles, upload RC/DL, and manage helmet/SOS safety."""
    user = request.user
    vehicles = list(Vehicle.objects.filter(owner=user).order_by("-is_primary", "-updated_at"))
    vehicle = vehicles[0] if vehicles else None

    if request.method == "POST":
        action = request.POST.get("action", "save_vehicle")

        if action in ("save_vehicle", "add_vehicle"):
            make_model = request.POST.get("make_model", "").strip() or "Honda Activa 6G"
            vehicle_type = request.POST.get("vehicle_type", "Scooter (Petrol)")
            plate_number = request.POST.get("plate_number", "").strip().upper() or "MH-12-MN-4821"
            license_number = request.POST.get("license_number", "").strip().upper() or "MH12 20210048291"
            license_expiry = request.POST.get("license_expiry") or None
            spare_helmet = request.POST.get("spare_helmet_verified") in ("on", "true", "1")

            target_vehicle = None
            if action == "save_vehicle":
                vid = request.POST.get("vehicle_id")
                target_vehicle = Vehicle.objects.filter(id=vid, owner=user).first() if vid else vehicle

            if target_vehicle is None:
                Vehicle.objects.filter(owner=user).update(is_primary=False)
                target_vehicle = Vehicle(owner=user, is_primary=True)
            is_new_vehicle = target_vehicle._state.adding
            vehicle_details_changed = not is_new_vehicle and (
                target_vehicle.make_model != make_model
                or target_vehicle.vehicle_type != vehicle_type
                or target_vehicle.plate_number != plate_number
                or target_vehicle.license_number != license_number
                or bool(request.FILES.get("vehicle_photo"))
                or bool(request.FILES.get("license_photo"))
                or bool(request.FILES.get("rc_document"))
            )

            target_vehicle.make_model = make_model
            target_vehicle.vehicle_type = vehicle_type
            target_vehicle.plate_number = plate_number
            target_vehicle.license_number = license_number
            if license_expiry:
                target_vehicle.license_expiry = license_expiry
            target_vehicle.spare_helmet_verified = spare_helmet if ("spare_helmet_verified" in request.POST or action == "add_vehicle") else target_vehicle.spare_helmet_verified
            if request.FILES.get("vehicle_photo"):
                target_vehicle.vehicle_photo = request.FILES["vehicle_photo"]
            if request.FILES.get("license_photo"):
                target_vehicle.license_photo = request.FILES["license_photo"]
            if request.FILES.get("rc_document"):
                target_vehicle.rc_document = request.FILES["rc_document"]
            if action == "add_vehicle" or is_new_vehicle or vehicle_details_changed:
                target_vehicle.verification_status = "pending"
                target_vehicle.rejection_reason = ""
            target_vehicle.save()

            if target_vehicle.is_primary:
                RidePool.objects.filter(host=user).update(
                    vehicle=target_vehicle,
                    is_ev=target_vehicle.is_ev,
                    spare_helmet_ready=target_vehicle.spare_helmet_verified,
                )

            create_user_notification(
                user=user,
                category="verification",
                title="New vehicle submitted" if action == "add_vehicle" else "Vehicle & license updated",
                message=f"{target_vehicle.make_model} ({target_vehicle.plate_number}) saved in your RideSync Garage.",
                link_url="/garage/",
            )
            messages.success(request, f"Saved {target_vehicle.make_model} ({target_vehicle.plate_number}).")

        elif action == "set_primary":
            vid = request.POST.get("vehicle_id")
            chosen = get_object_or_404(Vehicle, id=vid, owner=user)
            Vehicle.objects.filter(owner=user).update(is_primary=False)
            chosen.is_primary = True
            chosen.save(update_fields=["is_primary"])
            RidePool.objects.filter(host=user).update(
                vehicle=chosen,
                is_ev=chosen.is_ev,
                spare_helmet_ready=chosen.spare_helmet_verified,
            )
            messages.success(request, f"{chosen.make_model} ({chosen.plate_number}) set as primary host vehicle.")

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
            return redirect(safe_redirect_target(request, next_url, "rides:garage"))
        return redirect("rides:garage")

    return render(
        request,
        "rides/garage.html",
        {
            "active_nav": "garage",
            "vehicle": vehicle,
            "vehicles": vehicles,
        },
    )
