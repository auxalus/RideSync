from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import StudentUser
from rides.models import RideBooking, RidePool, Vehicle
from .models import ComplaintReport, Notification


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
    return redirect(request.META.get("HTTP_REFERER") or "rides:dashboard")


@login_required
@require_POST
def submit_report_view(request):
    """Submit a safety, fare, or verification complaint to RideSync Admin."""
    category = request.POST.get("category", "other")
    description = request.POST.get("description", "").strip()
    booking_id = request.POST.get("booking_id") or None
    booking = None
    reported_user = None

    if booking_id:
        booking = RideBooking.objects.select_related("pool__host", "rider").filter(id=booking_id).first()
        if booking:
            reported_user = booking.pool.host if booking.rider_id == request.user.id else booking.rider

    if not description:
        messages.error(request, "Please describe the issue before submitting your report.")
        return redirect(request.META.get("HTTP_REFERER") or "rides:commutes")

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
    return redirect(request.META.get("HTTP_REFERER") or "rides:commutes")


@login_required
def admin_console_view(request):
    """RideSync Admin Management console for student verifications, vehicles, and complaints."""
    if not request.user.is_staff:
        messages.error(request, "Admin Management Console requires staff privileges.")
        return redirect("rides:dashboard")

    if request.method == "POST":
        action = request.POST.get("action")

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

        elif action == "update_report":
            report = get_object_or_404(ComplaintReport, id=request.POST.get("report_id"))
            new_status = request.POST.get("status", report.status)
            if new_status in ("open", "investigating", "resolved", "dismissed"):
                report.status = new_status
                report.admin_notes = request.POST.get("admin_notes", "").strip()
                report.save(update_fields=["status", "admin_notes", "updated_at"])
                messages.success(request, f"Report #{report.id} updated to {new_status}.")

        return redirect("notifications:admin_console")

    students = StudentUser.objects.all().order_by("verification_status", "-date_joined")
    vehicles = Vehicle.objects.select_related("owner").order_by("verification_status", "-updated_at")
    reports = ComplaintReport.objects.select_related("reporter", "reported_user").order_by("status", "-created_at")
    total_co2 = StudentUser.objects.aggregate(total=Sum("co2_saved_kg"))["total"] or 0

    stats = {
        "total_students": students.count(),
        "pending_students": students.filter(verification_status="pending").count(),
        "pending_vehicles": vehicles.filter(verification_status="pending").count(),
        "active_pools": RidePool.objects.filter(status="active").count(),
        "completed_rides": RideBooking.objects.filter(status="completed").count(),
        "open_reports": reports.filter(status__in=["open", "investigating"]).count(),
        "total_co2_kg": total_co2,
    }

    return render(
        request,
        "notifications/admin_console.html",
        {
            "active_nav": "admin",
            "stats": stats,
            "students": students,
            "vehicles": vehicles,
            "reports": reports,
        },
    )
