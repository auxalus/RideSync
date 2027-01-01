import os
import secrets
import smtplib
import urllib.parse
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.models import OTPVerification, StudentUser
from accounts.rate_limits import login_rate_limited
from accounts.whatsapp_otp import (
    get_gateway_status,
    send_whatsapp_otp_detailed,
    trigger_gateway_action,
)
from .email_delivery import (
    EmailCredentialError,
    check_smtp_connection,
    encrypt_app_password,
    send_email,
)
from rides.models import RideBooking, RidePool, Vehicle
from rides.services import refund_confirmed_booking
from wallet.models import WalletTransaction
from .services import create_user_notification, notify_staff_admins
from .models import (
    ComplaintReport,
    GmailSMTPConfiguration,
    Notification,
    WhatsAppGatewayConfiguration,
)
from ridesync_project.http_security import safe_redirect_target


def _redirect_to_referer(request, fallback):
    return redirect(
        safe_redirect_target(request, request.META.get("HTTP_REFERER"), fallback)
    )


@login_required
@require_POST
def mark_notifications_read(request):
    """Mark one or all notifications as read for the authenticated student."""
    notif_id = request.POST.get("notification_id")
    if notif_id:
        Notification.objects.filter(user=request.user, id=notif_id).update(is_read=True)
    else:
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "unread_count": 0})
    return _redirect_to_referer(request, "rides:dashboard")


@login_required
@never_cache
def user_notifications_api(request):
    """Realtime JSON notifications feed for the authenticated student shell."""
    recent = list(
        Notification.objects.filter(user=request.user).order_by("-created_at")[:12]
    )
    unread_count = Notification.objects.filter(user=request.user, is_read=False).count()
    return JsonResponse(
        {
            "ok": True,
            "unread_count": unread_count,
            "notifications": [
                {
                    "id": n.id,
                    "category": n.category,
                    "title": n.title,
                    "message": n.message,
                    "link_url": n.link_url or "/commutes/",
                    "is_read": n.is_read,
                    "created_at": timezone.localtime(n.created_at).strftime("%d %b, %I:%M %p"),
                }
                for n in recent
            ],
        }
    )


@login_required
@require_POST
def submit_report_view(request):
    """Submit a safety, fare, or verification complaint to RideSync Admin."""
    category = request.POST.get("category", "other")
    description = request.POST.get("description", "").strip()
    booking_id = request.POST.get("booking_id") or None
    booking = None
    reported_user = None

    if category not in dict(ComplaintReport.CATEGORY_CHOICES):
        messages.error(request, "Choose a valid report category.")
        return _redirect_to_referer(request, "rides:commutes")
    if len(description) > 5000:
        messages.error(request, "Report descriptions must be 5,000 characters or fewer.")
        return _redirect_to_referer(request, "rides:commutes")

    if booking_id:
        if not booking_id.isascii() or not booking_id.isdecimal():
            messages.error(request, "The selected ride booking is invalid.")
            return _redirect_to_referer(request, "rides:commutes")
        booking = RideBooking.objects.select_related("pool__host", "rider").filter(id=booking_id).first()
        if not booking or (request.user != booking.rider and request.user != booking.pool.host):
            messages.error(request, "You can only report a booking you participated in.")
            return _redirect_to_referer(request, "rides:commutes")
        reported_user = booking.pool.host if request.user == booking.rider else booking.rider

    if not description:
        messages.error(request, "Please describe the issue before submitting your report.")
        return _redirect_to_referer(request, "rides:commutes")

    ComplaintReport.objects.create(
        reporter=request.user,
        reported_user=reported_user,
        booking=booking,
        category=category,
        description=description,
    )
    create_user_notification(
        user=request.user,
        category="alert",
        title="Safety report logged",
        message="Your report has been queued for RideSync Campus Admin review.",
        link_url="/commutes/",
    )
    notify_staff_admins(
        category="alert",
        title=f"New {category.replace('_', ' ')} report",
        message=f"{request.user.display_name} submitted a report for review.",
        link_url="/admin-panel/?section=complaints",
        exclude_user_id=request.user.id,
    )
    messages.success(request, "Report submitted. RideSync Campus Admin will review it shortly.")
    return _redirect_to_referer(request, "rides:commutes")


@login_required
def admin_console_view(request):
    """Dedicated RideSync Admin Dashboard."""
    if not request.user.is_staff:
        messages.error(
            request,
            "Admin Dashboard requires Campus Admin privileges (demo: admin@ridesync.edu.in).",
        )
        return redirect("rides:dashboard")

    active_section = request.GET.get("section", "overview")
    if active_section not in ("overview", "users", "students", "vehicles", "rides", "complaints"):
        active_section = "overview"

    active_tab = request.GET.get("tab", "pending")
    if active_tab not in ("pending", "verified"):
        active_tab = "pending"

    user_query = request.GET.get("user_q", "").strip()
    user_filter = request.GET.get("user_filter", "all").lower()
    if user_filter not in (
        "all",
        "active",
        "suspended",
        "verified",
        "pending",
        "rejected",
        "email_verified",
        "mobile_verified",
    ):
        user_filter = "all"
    user_sort = request.GET.get("user_sort", "newest").lower()
    if user_sort not in (
        "newest",
        "oldest",
        "name_asc",
        "name_desc",
        "rating_desc",
        "pools_desc",
        "co2_desc",
        "wallet_desc",
    ):
        user_sort = "newest"

    student_query = request.GET.get("q", "").strip()
    student_filter = request.GET.get("student_filter", "all").lower()
    if student_filter not in ("all", "email_verified", "mobile_verified", "suspended"):
        student_filter = "all"
    student_sort = request.GET.get("student_sort", "newest").lower()
    if student_sort not in ("newest", "oldest", "name_asc", "name_desc", "rating_desc", "co2_desc"):
        student_sort = "newest"

    vehicle_query = request.GET.get("vehicle_q", "").strip()
    vehicle_filter = request.GET.get("vehicle_filter", "all").lower()
    if vehicle_filter not in ("all", "ev", "helmet", "verified", "rejected"):
        vehicle_filter = "all"
    vehicle_sort = request.GET.get("vehicle_sort", "newest").lower()
    if vehicle_sort not in ("newest", "oldest", "plate_asc", "owner_asc"):
        vehicle_sort = "newest"

    ride_status_filter = request.GET.get("ride_status", "all").lower()
    host_query = request.GET.get("host_q", "").strip()
    ride_sort = request.GET.get("ride_sort", "newest").lower()
    if ride_sort not in ("newest", "departure_asc", "fare_asc", "fare_desc", "seats_desc"):
        ride_sort = "newest"

    complaint_query = request.GET.get("complaint_q", "").strip()
    complaint_category = request.GET.get("complaint_category", "all").lower()
    valid_complaint_categories = {"all"} | set(dict(ComplaintReport.CATEGORY_CHOICES).keys())
    if complaint_category not in valid_complaint_categories:
        complaint_category = "all"
    complaint_sort = request.GET.get("complaint_sort", "newest").lower()
    if complaint_sort not in ("newest", "oldest", "category_asc"):
        complaint_sort = "newest"

    if request.method == "POST":
        action = request.POST.get("action")
        return_section = request.POST.get("section", active_section)
        return_tab = request.POST.get("tab", "pending")
        if return_section not in ("overview", "users", "students", "vehicles", "rides", "complaints"):
            return_section = "overview"
        if return_tab not in ("pending", "verified"):
            return_tab = "pending"

        if action == "verify_student":
            student = get_object_or_404(StudentUser, id=request.POST.get("student_id"))
            decision = request.POST.get("decision", "verified")
            comment = (
                request.POST.get("rejection_reason") or request.POST.get("comment") or ""
            ).strip()[:500]
            if decision in ("verified", "rejected", "pending"):
                student.verification_status = decision
                if decision == "rejected":
                    student.verification_rejection_reason = comment or (
                        "College ID front/back photos could not be verified. "
                        "Please upload clearer photos in My Profile."
                    )
                    notif_title = "Student verification revoked" if return_tab == "verified" else "Student ID rejected"
                    notif_message = f"{notif_title}: {student.verification_rejection_reason}"
                    toast_msg = f"{student.display_name} verification marked as rejected."
                elif decision == "pending":
                    student.verification_rejection_reason = comment
                    notif_title = "Student ID resubmission requested"
                    notif_message = (
                        f"Please resubmit your college ID front & back in My Profile. {comment}".strip()
                    )
                    toast_msg = f"Resubmission requested from {student.display_name}."
                else:
                    student.verification_rejection_reason = ""
                    notif_title = f"Student ID {decision}"
                    notif_message = (
                        f"Your campus verification status is now: {student.get_verification_status_display()}."
                    )
                    toast_msg = f"{student.display_name} marked as {decision}."
                student.save(update_fields=["verification_status", "verification_rejection_reason"])
                create_user_notification(
                    user=student,
                    category="verification",
                    title=notif_title,
                    message=notif_message,
                    link_url="/profile/",
                )
                if decision == "rejected":
                    messages.warning(request, toast_msg)
                else:
                    messages.success(request, toast_msg)

        elif action == "toggle_suspend":
            student = get_object_or_404(StudentUser, id=request.POST.get("student_id"))
            if student.id == request.user.id:
                messages.error(request, "You cannot suspend your own admin account.")
            else:
                student.is_active = not student.is_active
                student.save(update_fields=["is_active"])
                state_lbl = "reactivated" if student.is_active else "suspended"
                create_user_notification(
                    user=student,
                    category="alert",
                    title=f"Account {state_lbl}",
                    message=f"Your RideSync account was {state_lbl} by Campus Admin.",
                    link_url="/profile/",
                )
                messages.info(request, f"{student.display_name} account {state_lbl}.")

        elif action == "verify_vehicle":
            vehicle = get_object_or_404(Vehicle, id=request.POST.get("vehicle_id"))
            decision = request.POST.get("decision", "verified")
            comment = (
                request.POST.get("rejection_reason") or request.POST.get("comment") or ""
            ).strip()[:500]
            if decision in ("verified", "rejected", "pending"):
                vehicle.verification_status = decision
                if decision == "rejected":
                    vehicle.rejection_reason = comment or (
                        "Vehicle RC, DL, or helmet check did not pass review. "
                        "Please update and resubmit your documents in My Garage."
                    )
                    notif_title = f"Vehicle {vehicle.plate_number} rejected"
                    notif_message = f"Rejected: {vehicle.rejection_reason}"
                    toast_msg = f"{vehicle.plate_number} marked as rejected: {vehicle.rejection_reason}"
                else:
                    vehicle.rejection_reason = ""
                    notif_title = f"Vehicle {vehicle.plate_number} {decision}"
                    notif_message = (
                        "RC & DL review approved. Your vehicle is ready for hosting."
                        if decision == "verified"
                        else f"RC & DL review status updated to {decision}."
                    )
                    toast_msg = f"{vehicle.plate_number} marked as {decision}."
                vehicle.save(update_fields=["verification_status", "rejection_reason", "updated_at"])
                create_user_notification(
                    user=vehicle.owner,
                    category="verification",
                    title=notif_title,
                    message=notif_message,
                    link_url="/garage/",
                )
                if decision == "rejected":
                    messages.warning(request, toast_msg)
                else:
                    messages.success(request, toast_msg)

        elif action == "manage_ride":
            with transaction.atomic():
                pool = get_object_or_404(RidePool.objects.select_for_update(), id=request.POST.get("pool_id"))
                decision = request.POST.get("decision", "paused")
                if decision in ("active", "paused", "cancelled"):
                    pool.status = decision
                    pool.save(update_fields=["status"])
                    if decision == "cancelled":
                        for b in RideBooking.objects.select_related("rider").select_for_update().filter(
                            pool=pool, status__in=["requested", "confirmed"]
                        ):
                            was_confirmed = b.status == "confirmed"
                            b.status = "cancelled"
                            b.save(update_fields=["status"])
                            if was_confirmed:
                                refund_confirmed_booking(
                                    b, f"Admin cancelled refund · {b.pickup_point}"
                                )
                            create_user_notification(
                                user=b.rider,
                                category="alert",
                                title="Ride cancelled by Campus Admin",
                                message=f"Pool {pool.origin} → {pool.destination} was cancelled by moderation.",
                                link_url="/commutes/",
                            )
                    messages.success(request, f"Ride pool #{pool.id} status set to {decision}.")

        elif action == "update_report":
            report = get_object_or_404(ComplaintReport, id=request.POST.get("report_id"))
            new_status = request.POST.get("status", report.status)
            if new_status in ("open", "investigating", "resolved", "dismissed"):
                report.status = new_status
                report.admin_notes = request.POST.get("admin_notes", "").strip()
                report.save(update_fields=["status", "admin_notes", "updated_at"])
                messages.success(request, f"Report #{report.id} updated to {new_status}.")

        return redirect(f"{reverse('notifications:admin_console')}?section={return_section}&tab={return_tab}")

    all_students = StudentUser.objects.filter(is_staff=False).order_by("-date_joined")

    users_qs = (
        StudentUser.objects.filter(is_staff=False)
        .select_related("wallet")
        .prefetch_related("vehicles")
        .order_by("-date_joined")
    )
    if user_query:
        if (
            user_query.startswith("#")
            and user_query[1:].isascii()
            and user_query[1:].isdecimal()
        ):
            users_qs = users_qs.filter(id=int(user_query[1:]))
        else:
            users_qs = users_qs.filter(
                Q(first_name__icontains=user_query)
                | Q(last_name__icontains=user_query)
                | Q(username__icontains=user_query)
                | Q(email__icontains=user_query)
                | Q(phone__icontains=user_query)
                | Q(campus__icontains=user_query)
                | Q(student_id_number__icontains=user_query)
                | Q(sos_contact_name__icontains=user_query)
            )
    if user_filter == "active":
        users_qs = users_qs.filter(is_active=True)
    elif user_filter == "suspended":
        users_qs = users_qs.filter(is_active=False)
    elif user_filter in ("verified", "pending", "rejected"):
        users_qs = users_qs.filter(verification_status=user_filter)
    elif user_filter == "email_verified":
        users_qs = users_qs.filter(college_email_verified=True)
    elif user_filter == "mobile_verified":
        users_qs = users_qs.filter(mobile_verified=True)

    users_list = list(users_qs)
    for u in users_list:
        wallet = getattr(u, "wallet", None)
        u.wallet_balance_display = wallet.balance if wallet else 0
        vehicles = list(u.vehicles.all())
        u.vehicles_count = len(vehicles)
        u.vehicles_summary = (
            "; ".join(
                f"{v.make_model} ({v.plate_number}, {v.get_verification_status_display()})"
                for v in vehicles
            )
            if vehicles
            else "No vehicles registered"
        )

    if user_sort == "oldest":
        users_list.sort(key=lambda u: u.date_joined)
    elif user_sort == "name_asc":
        users_list.sort(key=lambda u: u.display_name.lower())
    elif user_sort == "name_desc":
        users_list.sort(key=lambda u: u.display_name.lower(), reverse=True)
    elif user_sort == "rating_desc":
        users_list.sort(key=lambda u: u.rating_avg, reverse=True)
    elif user_sort == "pools_desc":
        users_list.sort(key=lambda u: u.total_pools, reverse=True)
    elif user_sort == "co2_desc":
        users_list.sort(key=lambda u: u.co2_saved_kg, reverse=True)
    elif user_sort == "wallet_desc":
        users_list.sort(key=lambda u: u.wallet_balance_display, reverse=True)

    filtered_students = all_students
    if student_query:
        if (
            student_query.startswith("#")
            and student_query[1:].isascii()
            and student_query[1:].isdecimal()
        ):
            filtered_students = filtered_students.filter(id=int(student_query[1:]))
        else:
            filtered_students = filtered_students.filter(
                Q(first_name__icontains=student_query)
                | Q(last_name__icontains=student_query)
                | Q(email__icontains=student_query)
                | Q(campus__icontains=student_query)
                | Q(student_id_number__icontains=student_query)
            )
    if student_filter == "email_verified":
        filtered_students = filtered_students.filter(college_email_verified=True)
    elif student_filter == "mobile_verified":
        filtered_students = filtered_students.filter(mobile_verified=True)
    elif student_filter == "suspended":
        filtered_students = filtered_students.filter(is_active=False)

    student_order_map = {
        "newest": ("-date_joined",),
        "oldest": ("date_joined",),
        "name_asc": ("first_name", "last_name", "email"),
        "name_desc": ("-first_name", "-last_name", "-email"),
        "rating_desc": ("-rating_avg", "-date_joined"),
        "co2_desc": ("-co2_saved_kg", "-date_joined"),
    }
    filtered_students = filtered_students.order_by(*student_order_map[student_sort])

    pending_students = filtered_students.filter(verification_status="pending")
    reviewed_students = filtered_students.exclude(verification_status="pending")

    all_vehicles = Vehicle.objects.select_related("owner").order_by("-updated_at")
    filtered_vehicles = all_vehicles
    if vehicle_query:
        if (
            vehicle_query.startswith("#")
            and vehicle_query[1:].isascii()
            and vehicle_query[1:].isdecimal()
        ):
            filtered_vehicles = filtered_vehicles.filter(id=int(vehicle_query[1:]))
        else:
            filtered_vehicles = filtered_vehicles.filter(
                Q(make_model__icontains=vehicle_query)
                | Q(plate_number__icontains=vehicle_query)
                | Q(license_number__icontains=vehicle_query)
                | Q(owner__first_name__icontains=vehicle_query)
                | Q(owner__last_name__icontains=vehicle_query)
                | Q(owner__email__icontains=vehicle_query)
            )
    if vehicle_filter == "ev":
        filtered_vehicles = filtered_vehicles.filter(vehicle_type__icontains="electric")
    elif vehicle_filter == "helmet":
        filtered_vehicles = filtered_vehicles.filter(spare_helmet_verified=True)
    elif vehicle_filter == "verified":
        filtered_vehicles = filtered_vehicles.filter(verification_status="verified")
    elif vehicle_filter == "rejected":
        filtered_vehicles = filtered_vehicles.filter(verification_status="rejected")

    vehicle_order_map = {
        "newest": ("-updated_at",),
        "oldest": ("updated_at",),
        "plate_asc": ("plate_number",),
        "owner_asc": ("owner__first_name", "owner__last_name", "plate_number"),
    }
    filtered_vehicles = filtered_vehicles.order_by(*vehicle_order_map[vehicle_sort])

    pending_vehicles = filtered_vehicles.filter(verification_status="pending")
    reviewed_vehicles = filtered_vehicles.exclude(verification_status="pending")

    all_pending_vehicles_count = all_vehicles.filter(verification_status="pending").count()
    all_reviewed_vehicles_count = all_vehicles.exclude(verification_status="pending").count()

    rides_qs = list(
        RidePool.objects.select_related("host", "vehicle")
        .prefetch_related("bookings__rider")
        .order_by("-created_at")
    )
    if ride_status_filter in ("active", "paused", "completed", "cancelled"):
        rides_qs = [p for p in rides_qs if p.status == ride_status_filter]
    if host_query:
        hq = host_query.lower()
        if hq.startswith("#") and hq[1:].isascii() and hq[1:].isdecimal():
            target_pool_id = int(hq[1:])
            rides_qs = [p for p in rides_qs if p.id == target_pool_id]
        else:
            rides_qs = [
                p
                for p in rides_qs
                if hq in p.host.display_name.lower() or hq in p.host.email.lower()
            ]
    if ride_sort == "departure_asc":
        rides_qs.sort(key=lambda p: p.departure_time)
    elif ride_sort == "fare_asc":
        rides_qs.sort(key=lambda p: (p.fare_per_seat, -p.id))
    elif ride_sort == "fare_desc":
        rides_qs.sort(key=lambda p: (-p.fare_per_seat, -p.id))
    elif ride_sort == "seats_desc":
        rides_qs.sort(key=lambda p: (-p.available_seats, -p.id))

    for pool in rides_qs:
        bookings = list(pool.bookings.all())
        pool.cancelled_bookings_count = sum(1 for b in bookings if b.status == "cancelled")
        pool.active_bookings_count = sum(1 for b in bookings if b.status == "confirmed")
        pool.completed_bookings_count = sum(1 for b in bookings if b.status == "completed")
        pool.requested_bookings_count = sum(1 for b in bookings if b.status == "requested")

    all_reports = ComplaintReport.objects.select_related("reporter", "reported_user", "booking").order_by("-created_at")
    filtered_reports = all_reports
    if complaint_query:
        if (
            complaint_query.startswith("#")
            and complaint_query[1:].isascii()
            and complaint_query[1:].isdecimal()
        ):
            filtered_reports = filtered_reports.filter(id=int(complaint_query[1:]))
        else:
            filtered_reports = filtered_reports.filter(
                Q(description__icontains=complaint_query)
                | Q(reporter__first_name__icontains=complaint_query)
                | Q(reporter__last_name__icontains=complaint_query)
                | Q(reporter__email__icontains=complaint_query)
                | Q(reported_user__first_name__icontains=complaint_query)
                | Q(reported_user__last_name__icontains=complaint_query)
                | Q(reported_user__email__icontains=complaint_query)
            )
    if complaint_category != "all":
        filtered_reports = filtered_reports.filter(category=complaint_category)

    complaint_order_map = {
        "newest": ("-created_at",),
        "oldest": ("created_at",),
        "category_asc": ("category", "-created_at"),
    }
    filtered_reports = filtered_reports.order_by(*complaint_order_map[complaint_sort])

    open_reports = filtered_reports.filter(status__in=["open", "investigating"])
    resolved_reports = filtered_reports.filter(status__in=["resolved", "dismissed"])
    all_open_reports_count = all_reports.filter(status__in=["open", "investigating"]).count()
    all_resolved_reports_count = all_reports.filter(status__in=["resolved", "dismissed"]).count()

    tx_qs = WalletTransaction.objects.select_related("wallet__user")
    if complaint_query and not (
        complaint_query.startswith("#")
        and complaint_query[1:].isascii()
        and complaint_query[1:].isdecimal()
    ):
        tx_qs = tx_qs.filter(
            Q(title__icontains=complaint_query)
            | Q(subtitle__icontains=complaint_query)
            | Q(method__icontains=complaint_query)
            | Q(wallet__user__first_name__icontains=complaint_query)
            | Q(wallet__user__last_name__icontains=complaint_query)
            | Q(wallet__user__email__icontains=complaint_query)
        )
    if complaint_sort == "oldest":
        tx_qs = tx_qs.order_by("created_at")
    else:
        tx_qs = tx_qs.order_by("-created_at")
    recent_transactions = tx_qs[:15]
    total_co2 = StudentUser.objects.aggregate(total=Sum("co2_saved_kg"))["total"] or 0
    total_wallet_volume = WalletTransaction.objects.aggregate(total=Sum("amount"))["total"] or 0

    stats = {
        "total_students": all_students.count(),
        "pending_students": all_students.filter(verification_status="pending").count(),
        "reviewed_students": all_students.exclude(verification_status="pending").count(),
        "suspended_students": all_students.filter(is_active=False).count(),
        "pending_vehicles": all_pending_vehicles_count,
        "reviewed_vehicles": all_reviewed_vehicles_count,
        "active_pools": RidePool.objects.filter(status="active").count(),
        "cancelled_pools": RidePool.objects.filter(status="cancelled").count(),
        "completed_rides": RideBooking.objects.filter(status="completed").count(),
        "open_reports": all_open_reports_count,
        "resolved_reports": all_resolved_reports_count,
        "total_co2_kg": total_co2,
        "total_wallet_volume": total_wallet_volume,
        "pending_total": all_students.filter(verification_status="pending").count()
        + all_pending_vehicles_count
        + all_open_reports_count,
        "reviewed_total": all_students.exclude(verification_status="pending").count()
        + all_reviewed_vehicles_count
        + all_resolved_reports_count,
    }

    return render(
        request,
        "notifications/admin_console.html",
        {
            "active_section": active_section,
            "active_tab": active_tab,
            "user_query": user_query,
            "user_filter": user_filter,
            "user_sort": user_sort,
            "users_list": users_list,
            "student_query": student_query,
            "student_filter": student_filter,
            "student_sort": student_sort,
            "vehicle_query": vehicle_query,
            "vehicle_filter": vehicle_filter,
            "vehicle_sort": vehicle_sort,
            "host_query": host_query,
            "ride_status_filter": ride_status_filter,
            "ride_sort": ride_sort,
            "ride_status_choices": ("all", "active", "paused", "cancelled"),
            "complaint_query": complaint_query,
            "complaint_category": complaint_category,
            "complaint_sort": complaint_sort,
            "complaint_categories": ComplaintReport.CATEGORY_CHOICES,
            "stats": stats,
            "pending_students": pending_students,
            "reviewed_students": reviewed_students,
            "pending_vehicles": pending_vehicles,
            "reviewed_vehicles": reviewed_vehicles,
            "rides_list": rides_qs,
            "open_reports": open_reports,
            "resolved_reports": resolved_reports,
            "recent_transactions": recent_transactions,
        },
    )


@login_required
@never_cache
def admin_rides_status_api(request):
    """Realtime JSON snapshot of ride pools and booking cancellations for Admin Console."""
    if not request.user.is_staff:
        return JsonResponse({"ok": False, "error": "Admin access required."}, status=403)

    pools = (
        RidePool.objects.select_related("host", "vehicle")
        .prefetch_related("bookings__rider")
        .order_by("-created_at")
    )
    payload = []
    for pool in pools:
        bookings = list(pool.bookings.all())
        bookings_text = (
            "; ".join(
                f"{b.rider.display_name} (PIN {b.boarding_pin}, {b.get_status_display()}, ₹{b.fare_amount})"
                for b in bookings
            )
            if bookings
            else "No passenger bookings yet"
        )
        payload.append(
            {
                "id": pool.id,
                "origin": pool.origin,
                "destination": pool.destination,
                "corridor_via": pool.corridor_via,
                "departure_display": timezone.localtime(pool.departure_time).strftime("%d %b, %I:%M %p").lstrip("0"),
                "host_name": pool.host.display_name,
                "host_email": pool.host.email,
                "vehicle_model": pool.vehicle.make_model if pool.vehicle else "Two-Wheeler",
                "vehicle_plate": pool.vehicle.plate_number if pool.vehicle else "MH-12",
                "status": pool.status,
                "status_display": pool.get_status_display(),
                "available_seats": pool.available_seats,
                "total_seats": pool.total_seats,
                "fare_per_seat": pool.fare_per_seat,
                "bookings_text": bookings_text,
                "cancelled_bookings_count": sum(1 for b in bookings if b.status == "cancelled"),
                "active_bookings_count": sum(1 for b in bookings if b.status == "confirmed"),
                "completed_bookings_count": sum(1 for b in bookings if b.status == "completed"),
                "requested_bookings_count": sum(1 for b in bookings if b.status == "requested"),
            }
        )
    return JsonResponse({"ok": True, "rides": payload})


@login_required
@never_cache
def admin_notifications_api(request):
    """Realtime JSON notifications feed for the Admin Console popover and pop-up toasts."""
    if not request.user.is_staff:
        return JsonResponse({"ok": False, "error": "Admin access required."}, status=403)

    recent = list(
        Notification.objects.filter(user=request.user).order_by("-created_at")[:12]
    )
    unread_count = Notification.objects.filter(user=request.user, is_read=False).count()
    return JsonResponse(
        {
            "ok": True,
            "unread_count": unread_count,
            "notifications": [
                {
                    "id": n.id,
                    "category": n.category,
                    "title": n.title,
                    "message": n.message,
                    "link_url": n.link_url or "/admin-panel/",
                    "is_read": n.is_read,
                    "created_at": timezone.localtime(n.created_at).strftime("%d %b, %I:%M %p"),
                }
                for n in recent
            ],
        }
    )


@never_cache
def superadmin_login_view(request):
    """Hidden Superadmin sign-in page (not linked from student or admin lists)."""
    if request.user.is_authenticated and request.user.is_superuser:
        return redirect("notifications:superadmin")

    error = None
    identifier = ""
    if request.method == "POST":
        if login_rate_limited(request):
            error = "Too many sign-in attempts. Please wait before trying again."
        else:
            identifier = request.POST.get("identifier", "").strip()
            password = request.POST.get("password", "")
            matched = StudentUser.objects.filter(
                Q(email__iexact=identifier) | Q(username__iexact=identifier)
            ).first()
            user = (
                authenticate(request, username=matched.username, password=password)
                if matched
                else None
            )
            if user is not None and user.is_active and user.is_superuser:
                login(request, user)
                return redirect("notifications:superadmin")
            error = "Invalid superadmin credentials."

    return render(
        request,
        "notifications/superadmin_login.html",
        {
            "error": error,
            "identifier": identifier,
        },
    )


def _smtp_error_message(exc):
    """Map SMTP exceptions to safe, actionable diagnostic copy for Superadmin."""
    if isinstance(exc, EmailCredentialError):
        return str(exc)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return (
            "SMTP rejected the credentials (SMTPAuthenticationError). "
            "Enable 2-Step Verification and paste a valid 16-character Google App Password."
        )
    return f"SMTP connection failed ({exc.__class__.__name__})."


@never_cache
def superadmin_view(request):
    """Hidden /superadmin/ console containing WhatsApp QR and Gmail SMTP config windows."""
    if not request.user.is_authenticated:
        return redirect("notifications:superadmin_login")
    if not request.user.is_superuser:
        messages.error(request, "Superadmin privileges are required for system configuration.")
        return redirect("notifications:admin_console" if request.user.is_staff else "rides:dashboard")

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action == "save_email_smtp":
            config = (
                GmailSMTPConfiguration.objects.filter(pk=1).first()
                or GmailSMTPConfiguration(pk=1)
            )
            smtp_host = (request.POST.get("smtp_host") or "smtp.gmail.com").strip()
            smtp_port_raw = (request.POST.get("smtp_port") or "587").strip()
            use_tls = (
                request.POST.get("use_tls") == "on"
                if "smtp_host" in request.POST
                else True
            )
            sender_email = request.POST.get("sender_email", "").strip().lower()
            raw_pw = request.POST.get("app_password", "")
            app_password = (
                "".join(raw_pw.split())
                if smtp_host.lower().endswith("gmail.com")
                else raw_pw.strip()
            )
            enabled = request.POST.get("smtp_enabled") == "on"

            try:
                if not smtp_host or any(ch.isspace() for ch in smtp_host) or len(smtp_host) > 255:
                    raise ValidationError("Enter a valid SMTP server hostname.")
                if not smtp_port_raw.isdigit() or not (1 <= int(smtp_port_raw) <= 65535):
                    raise ValidationError("SMTP port must be between 1 and 65535.")
                smtp_port = int(smtp_port_raw)
                if sender_email:
                    validate_email(sender_email)
                if enabled and not sender_email:
                    raise ValidationError("Enter the sender email address for SMTP.")
                if enabled and not app_password and not config.encrypted_app_password:
                    raise ValidationError("Enter the SMTP / Google App Password before enabling SMTP.")
                if len(app_password) > 256:
                    raise ValidationError("The SMTP password is too long.")
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                config.smtp_host = smtp_host
                config.smtp_port = smtp_port
                config.use_tls = use_tls
                config.sender_email = sender_email
                if app_password:
                    config.encrypted_app_password = encrypt_app_password(app_password)
                config.is_enabled = enabled
                config.save()
                messages.success(
                    request,
                    "SMTP settings saved. OTP emails will use this sender."
                    if enabled
                    else "SMTP settings saved and disabled.",
                )

        elif action == "save_whatsapp_config":
            wa_config = (
                WhatsAppGatewayConfiguration.objects.filter(pk=1).first()
                or WhatsAppGatewayConfiguration(pk=1)
            )
            display_name = (request.POST.get("display_name") or "RideSync WhatsApp").strip()
            sender_phone = (request.POST.get("sender_phone") or "").strip()
            gateway_url = (
                request.POST.get("gateway_url")
                or getattr(settings, "BAILEYS_GATEWAY_URL", "http://127.0.0.1:3100")
            ).strip()
            gateway_token = (request.POST.get("gateway_token") or "").strip()
            whatsapp_enabled = request.POST.get("whatsapp_enabled") == "on"

            try:
                if len(display_name) > 120:
                    raise ValidationError("WhatsApp label must be 120 characters or fewer.")
                if len(sender_phone) > 25:
                    raise ValidationError("WhatsApp phone number must be 25 characters or fewer.")
                parsed = urllib.parse.urlparse(gateway_url)
                if parsed.scheme not in ("http", "https") or parsed.hostname not in (
                    "127.0.0.1",
                    "localhost",
                    "::1",
                ):
                    raise ValidationError(
                        "Baileys gateway URL must use http(s) on loopback (127.0.0.1, localhost, or ::1)."
                    )
                if gateway_token and len(gateway_token) < 32:
                    raise ValidationError(
                        "Gateway token must be at least 32 characters (or leave blank to keep existing/env token)."
                    )
                if len(gateway_token) > 512:
                    raise ValidationError("Gateway token is too long.")
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                wa_config.display_name = display_name or "RideSync WhatsApp"
                wa_config.sender_phone = sender_phone
                wa_config.gateway_url = gateway_url.rstrip("/")
                if gateway_token:
                    wa_config.encrypted_gateway_token = encrypt_app_password(gateway_token)
                wa_config.is_enabled = whatsapp_enabled
                wa_config.save()
                if whatsapp_enabled:
                    trigger_gateway_action("reconnect")
                    messages.success(
                        request,
                        "WhatsApp Baileys settings saved. Scan the QR code below to link WhatsApp.",
                    )
                else:
                    messages.success(request, "WhatsApp OTP delivery disabled.")

        elif action == "check_smtp_connection":
            checked_at = timezone.localtime().strftime("%d %b %Y, %H:%M:%S")
            try:
                ok, detail = check_smtp_connection()
            except (EmailCredentialError, OSError, smtplib.SMTPException) as exc:
                ok, detail = False, _smtp_error_message(exc)
            request.session["superadmin_smtp_check"] = {
                "ok": ok,
                "mode": "handshake",
                "target": getattr(
                    GmailSMTPConfiguration.objects.filter(pk=1).first(), "sender_email", ""
                ),
                "detail": detail,
                "checked_at": checked_at,
            }
            if ok:
                messages.success(request, detail)
            else:
                messages.error(request, detail)

        elif action == "test_email_smtp":
            checked_at = timezone.localtime().strftime("%d %b %Y, %H:%M:%S")
            config = GmailSMTPConfiguration.objects.filter(pk=1, is_enabled=True).first()
            if not config or not config.sender_email or not config.encrypted_app_password:
                detail = "Save and enable SMTP settings before sending a test email."
                request.session["superadmin_smtp_check"] = {
                    "ok": False,
                    "mode": "email",
                    "target": "",
                    "detail": detail,
                    "checked_at": checked_at,
                }
                messages.error(request, detail)
            else:
                recipient = (request.POST.get("test_recipient") or config.sender_email).strip().lower()
                try:
                    validate_email(recipient)
                except ValidationError:
                    detail = "Enter a valid recipient email address for the SMTP test."
                    request.session["superadmin_smtp_check"] = {
                        "ok": False,
                        "mode": "email",
                        "target": recipient,
                        "detail": detail,
                        "checked_at": checked_at,
                    }
                    messages.error(request, detail)
                    return redirect("notifications:superadmin")

                error_detail = None
                test_code = f"{secrets.randbelow(900000) + 100000}"
                try:
                    sent, _ = send_email(
                        "RideSync SMTP Test Check",
                        f"Your RideSync SMTP configuration is working.\nSample test OTP: {test_code}",
                        recipient,
                    )
                except (EmailCredentialError, OSError, smtplib.SMTPException) as exc:
                    sent = 0
                    error_detail = _smtp_error_message(exc)

                if sent:
                    detail = (
                        f"Delivered test email (OTP check #{test_code}) to {recipient} "
                        f"via {config.smtp_host or 'smtp.gmail.com'}:{config.smtp_port or 587}."
                    )
                    request.session["superadmin_smtp_check"] = {
                        "ok": True,
                        "mode": "email",
                        "target": recipient,
                        "detail": detail,
                        "checked_at": checked_at,
                    }
                    messages.success(request, f"Test email sent to {recipient}.")
                else:
                    detail = error_detail or "SMTP test failed. Check your host, email, and App Password."
                    request.session["superadmin_smtp_check"] = {
                        "ok": False,
                        "mode": "email",
                        "target": recipient,
                        "detail": detail,
                        "checked_at": checked_at,
                    }
                    messages.error(request, detail)

        elif action in ("reconnect", "logout"):
            ok, msg = trigger_gateway_action(action)
            if ok:
                messages.success(request, msg)
            else:
                messages.error(request, msg)

        elif action == "test_whatsapp_otp":
            checked_at = timezone.localtime().strftime("%d %b %Y, %H:%M:%S")
            test_phone = (request.POST.get("test_phone") or "").strip()
            digits = "".join(ch for ch in test_phone if ch.isdigit())
            if len(digits) < 10 or len(digits) > 15:
                detail = "Enter a valid 10- to 15-digit WhatsApp mobile number (e.g. +91 98450 21890)."
                request.session["superadmin_wa_check"] = {
                    "ok": False,
                    "target": test_phone,
                    "detail": detail,
                    "checked_at": checked_at,
                }
                messages.error(request, detail)
            else:
                code = f"{secrets.randbelow(900000) + 100000}"
                OTPVerification.objects.create(
                    channel="mobile",
                    purpose="gateway_test",
                    target=test_phone,
                    code=make_password(code),
                    expires_at=timezone.now() + timedelta(minutes=10),
                )
                delivered, wa_code, wa_error, meta = send_whatsapp_otp_detailed(
                    test_phone, code, purpose="login"
                )
                if delivered:
                    jid = meta.get("jid") or ""
                    msg_id = meta.get("message_id") or ""
                    extra = " · ".join(part for part in (jid, msg_id and f"id:{msg_id}") if part)
                    detail = f"Delivered test OTP {code} to {test_phone} via Baileys" + (
                        f" ({extra})." if extra else "."
                    )
                    request.session["superadmin_wa_check"] = {
                        "ok": True,
                        "target": test_phone,
                        "detail": detail,
                        "checked_at": checked_at,
                    }
                    messages.success(request, detail)
                else:
                    detail = wa_error or f"Could not send WhatsApp OTP ({wa_code}). Scan QR first."
                    request.session["superadmin_wa_check"] = {
                        "ok": False,
                        "target": test_phone,
                        "detail": detail,
                        "checked_at": checked_at,
                    }
                    messages.error(request, detail)

        return redirect("notifications:superadmin")

    smtp_config = GmailSMTPConfiguration.objects.filter(pk=1).first()
    wa_config = WhatsAppGatewayConfiguration.objects.filter(pk=1).first()
    gateway = get_gateway_status()
    wa_check = request.session.pop("superadmin_wa_check", None)
    smtp_check = request.session.pop("superadmin_smtp_check", None)
    return render(
        request,
        "notifications/superadmin.html",
        {
            "smtp_config": smtp_config,
            "smtp_app_password_set": bool(smtp_config and smtp_config.encrypted_app_password),
            "env_smtp_configured": bool(os.getenv("EMAIL_HOST_USER", "").strip()),
            "email_backend": settings.EMAIL_BACKEND,
            "wa_config": wa_config,
            "wa_token_set": bool(
                (wa_config and wa_config.encrypted_gateway_token)
                or getattr(settings, "BAILEYS_GATEWAY_TOKEN", "").strip()
            ),
            "gateway": gateway,
            "gateway_url": (
                (wa_config.gateway_url if wa_config and wa_config.gateway_url else None)
                or getattr(settings, "BAILEYS_GATEWAY_URL", "http://127.0.0.1:3100")
            ),
            "wa_check": wa_check,
            "smtp_check": smtp_check,
        },
    )
