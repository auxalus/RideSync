import smtplib

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import StudentUser
from .email_delivery import EmailCredentialError, encrypt_app_password, send_email
from rides.models import RideBooking, RidePool, Vehicle
from wallet.models import WalletAccount, WalletTransaction
from .models import ComplaintReport, GmailSMTPConfiguration, Notification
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
    Notification.objects.create(
        user=request.user,
        category="alert",
        title="Safety report logged",
        message="Your report has been queued for RideSync Campus Admin review.",
        link_url="/commutes/",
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
    if active_section == "whatsapp":
        return redirect("accounts:whatsapp_gateway")
    if active_section not in ("overview", "students", "vehicles", "rides", "complaints", "email"):
        active_section = "overview"

    active_tab = request.GET.get("tab", "pending")
    if active_tab not in ("pending", "verified"):
        active_tab = "pending"

    student_query = request.GET.get("q", "").strip()
    ride_status_filter = request.GET.get("ride_status", "all").lower()

    if request.method == "POST":
        action = request.POST.get("action")
        return_section = request.POST.get("section", active_section)
        return_tab = request.POST.get("tab", "pending")
        if return_section not in ("overview", "students", "vehicles", "rides", "complaints", "email"):
            return_section = "overview"
        if return_tab not in ("pending", "verified"):
            return_tab = "pending"

        if action == "verify_student":
            student = get_object_or_404(StudentUser, id=request.POST.get("student_id"))
            decision = request.POST.get("decision", "verified")
            if decision in ("verified", "rejected", "pending"):
                student.verification_status = decision
                student.save(update_fields=["verification_status"])
                Notification.objects.create(
                    user=student,
                    category="verification",
                    title=f"Student ID {decision}",
                    message=f"Your campus verification status is now: {student.get_verification_status_display()}.",
                    link_url="/profile/",
                )
                messages.success(request, f"{student.display_name} marked as {decision}.")

        elif action == "toggle_suspend":
            student = get_object_or_404(StudentUser, id=request.POST.get("student_id"))
            if student.id == request.user.id:
                messages.error(request, "You cannot suspend your own admin account.")
            else:
                student.is_active = not student.is_active
                student.save(update_fields=["is_active"])
                state_lbl = "reactivated" if student.is_active else "suspended"
                Notification.objects.create(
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
            if decision in ("verified", "rejected", "pending"):
                vehicle.verification_status = decision
                vehicle.save(update_fields=["verification_status"])
                Notification.objects.create(
                    user=vehicle.owner,
                    category="verification",
                    title=f"Vehicle {vehicle.plate_number} {decision}",
                    message=f"RC & DL review status updated to {decision}.",
                    link_url="/garage/",
                )
                messages.success(request, f"{vehicle.plate_number} marked as {decision}.")

        elif action == "manage_ride":
            with transaction.atomic():
                pool = get_object_or_404(RidePool.objects.select_for_update(), id=request.POST.get("pool_id"))
                decision = request.POST.get("decision", "paused")
                if decision in ("active", "paused", "cancelled"):
                    pool.status = decision
                    pool.save(update_fields=["status"])
                    if decision == "cancelled":
                        for b in RideBooking.objects.select_related("rider").filter(
                            pool=pool, status__in=["requested", "confirmed"]
                        ):
                            was_confirmed = b.status == "confirmed"
                            b.status = "cancelled"
                            b.save(update_fields=["status"])
                            if was_confirmed:
                                w, _ = WalletAccount.objects.get_or_create(user=b.rider)
                                w.balance += b.fare_amount
                                w.save(update_fields=["balance", "updated_at"])
                                WalletTransaction.objects.create(
                                    wallet=w,
                                    tx_type="refund",
                                    title=f"Admin cancelled refund · {b.pickup_point}",
                                    subtitle=f"{timezone.localtime().strftime('%d %b')} · PIN {b.boarding_pin}",
                                    method="Wallet Refund",
                                    amount=b.fare_amount,
                                    balance_after=w.balance,
                                )
                            Notification.objects.create(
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

        elif action == "save_email_smtp":
            config, _ = GmailSMTPConfiguration.objects.get_or_create(pk=1)
            sender_email = request.POST.get("sender_email", "").strip().lower()
            app_password = "".join(request.POST.get("app_password", "").split())
            enabled = request.POST.get("smtp_enabled") == "on"

            try:
                if sender_email:
                    validate_email(sender_email)
                if enabled and not sender_email:
                    raise ValidationError("Enter the Gmail address used to send OTP emails.")
                if enabled and not app_password and not config.encrypted_app_password:
                    raise ValidationError("Enter a Google App Password before enabling SMTP.")
                if len(app_password) > 256:
                    raise ValidationError("The Google App Password is too long.")
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                config.sender_email = sender_email
                if app_password:
                    config.encrypted_app_password = encrypt_app_password(app_password)
                config.is_enabled = enabled
                config.save()
                messages.success(
                    request,
                    "Gmail SMTP settings saved. OTP emails will use this sender."
                    if enabled
                    else "Gmail SMTP settings saved and disabled.",
                )

        elif action == "test_email_smtp":
            config = GmailSMTPConfiguration.objects.filter(pk=1, is_enabled=True).first()
            if not config or not config.sender_email or not config.encrypted_app_password:
                messages.error(request, "Save and enable Gmail SMTP settings before sending a test email.")
            else:
                try:
                    sent, _ = send_email(
                        "RideSync SMTP test",
                        "Your Gmail SMTP configuration is working.",
                        config.sender_email,
                    )
                except (EmailCredentialError, OSError, smtplib.SMTPException):
                    sent = 0
                if sent:
                    messages.success(request, f"Test email sent to {config.sender_email}.")
                else:
                    messages.error(
                        request,
                        "SMTP test failed. Check the Gmail address and Google App Password.",
                    )

        return redirect(f"{reverse('notifications:admin_console')}?section={return_section}&tab={return_tab}")

    all_students = StudentUser.objects.filter(is_staff=False).order_by("-date_joined")
    if student_query:
        filtered_students = all_students.filter(
            Q(first_name__icontains=student_query)
            | Q(last_name__icontains=student_query)
            | Q(email__icontains=student_query)
            | Q(campus__icontains=student_query)
            | Q(student_id_number__icontains=student_query)
        )
    else:
        filtered_students = all_students

    pending_students = filtered_students.filter(verification_status="pending")
    reviewed_students = filtered_students.exclude(verification_status="pending")

    all_vehicles = Vehicle.objects.select_related("owner").order_by("-updated_at")
    pending_vehicles = all_vehicles.filter(verification_status="pending")
    reviewed_vehicles = all_vehicles.exclude(verification_status="pending")

    rides_qs = RidePool.objects.select_related("host", "vehicle").prefetch_related("bookings__rider").order_by("-created_at")
    if ride_status_filter in ("active", "paused", "completed", "cancelled"):
        rides_qs = rides_qs.filter(status=ride_status_filter)

    all_reports = ComplaintReport.objects.select_related("reporter", "reported_user", "booking").order_by("-created_at")
    open_reports = all_reports.filter(status__in=["open", "investigating"])
    resolved_reports = all_reports.filter(status__in=["resolved", "dismissed"])

    recent_transactions = WalletTransaction.objects.select_related("wallet__user").order_by("-created_at")[:15]
    total_co2 = StudentUser.objects.aggregate(total=Sum("co2_saved_kg"))["total"] or 0
    total_wallet_volume = WalletTransaction.objects.aggregate(total=Sum("amount"))["total"] or 0
    smtp_config = GmailSMTPConfiguration.objects.filter(pk=1).first()

    stats = {
        "total_students": all_students.count(),
        "pending_students": all_students.filter(verification_status="pending").count(),
        "reviewed_students": all_students.exclude(verification_status="pending").count(),
        "suspended_students": all_students.filter(is_active=False).count(),
        "pending_vehicles": pending_vehicles.count(),
        "reviewed_vehicles": reviewed_vehicles.count(),
        "active_pools": RidePool.objects.filter(status="active").count(),
        "cancelled_pools": RidePool.objects.filter(status="cancelled").count(),
        "completed_rides": RideBooking.objects.filter(status="completed").count(),
        "open_reports": open_reports.count(),
        "resolved_reports": resolved_reports.count(),
        "total_co2_kg": total_co2,
        "total_wallet_volume": total_wallet_volume,
        "pending_total": all_students.filter(verification_status="pending").count()
        + pending_vehicles.count()
        + open_reports.count(),
        "reviewed_total": all_students.exclude(verification_status="pending").count()
        + reviewed_vehicles.count()
        + resolved_reports.count(),
    }

    return render(
        request,
        "notifications/admin_console.html",
        {
            "active_section": active_section,
            "active_tab": active_tab,
            "student_query": student_query,
            "ride_status_filter": ride_status_filter,
            "stats": stats,
            "pending_students": pending_students,
            "reviewed_students": reviewed_students,
            "pending_vehicles": pending_vehicles,
            "reviewed_vehicles": reviewed_vehicles,
            "rides_list": rides_qs,
            "open_reports": open_reports,
            "resolved_reports": resolved_reports,
            "recent_transactions": recent_transactions,
            "smtp_config": smtp_config,
            "smtp_app_password_set": bool(smtp_config and smtp_config.encrypted_app_password),
        },
    )
