import json
import re
import secrets
import smtplib
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from notifications.models import ComplaintReport, Notification
from notifications.email_delivery import EmailCredentialError, send_email
from rides.models import RidePool, Vehicle
from wallet.models import CampusPass, WalletAccount, WalletTransaction
from .models import OTPVerification, StudentUser
from .whatsapp_otp import get_gateway_status, send_whatsapp_otp, trigger_gateway_action


def _can_manage_whatsapp_gateway(request):
    """Baileys QR pairing and session controls belong strictly to Admin (is_staff)."""
    return bool(request.user.is_authenticated and request.user.is_staff)


def _parse_json_or_post(request):
    if request.content_type and "application/json" in request.content_type:
        try:
            return json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}
    return request.POST


def _ensure_student_wallet_and_welcome(user):
    wallet, created = WalletAccount.objects.get_or_create(
        user=user,
        defaults={
            "balance": 200,
            "host_earnings_total": 0,
            "total_saved_vs_cab": 0,
        },
    )
    if created:
        WalletTransaction.objects.create(
            wallet=wallet,
            tx_type="topup",
            title="Welcome Campus Bonus",
            subtitle="Verified student starter credit",
            method="RideSync Promo",
            amount=200,
            balance_after=200,
        )
        CampusPass.objects.create(
            user=user,
            plan_name="Starter Commute Trial",
            price=0,
            total_rides=3,
            rides_remaining=3,
            is_active=True,
        )
        Notification.objects.create(
            user=user,
            category="verification",
            title="Student account verified",
            message=f"Welcome to RideSync, {user.first_name or user.username}! Your Pune campus grid access is active.",
            link_url="/dashboard/",
        )
    return wallet


def _normalize_digits(value):
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _find_user_by_phone_digits(phone):
    """Return an existing StudentUser matching the last 10 digits of phone."""
    digits = _normalize_digits(phone)
    if len(digits) < 7:
        return None
    tail = digits[-10:]
    for candidate in StudentUser.objects.exclude(phone=""):
        if _normalize_digits(candidate.phone).endswith(tail):
            return candidate
    return None


def _find_user_by_identifier(identifier):
    cleaned = (identifier or "").strip()
    if not cleaned:
        return None
    user = StudentUser.objects.filter(
        Q(email__iexact=cleaned) | Q(username__iexact=cleaned) | Q(phone__iexact=cleaned)
    ).first()
    if user:
        return user
    return _find_user_by_phone_digits(cleaned)


def _find_latest_otp(channel, target, code=None, verified_only=False):
    """Locate the newest OTPVerification matching target (normalized for email/phone)."""
    qs = OTPVerification.objects.filter(channel=channel)
    if verified_only:
        qs = qs.filter(is_verified=True)
    if code is not None:
        qs = qs.filter(code=code)

    if channel == "college_email":
        return qs.filter(target__iexact=(target or "").strip().lower()).order_by("-created_at").first()

    raw_target = (target or "").strip()
    exact = qs.filter(target=raw_target).order_by("-created_at").first()
    if exact:
        return exact

    digits = _normalize_digits(raw_target)
    if len(digits) < 7:
        return None
    tail = digits[-10:]
    for otp in qs.order_by("-created_at")[:25]:
        if _normalize_digits(otp.target).endswith(tail):
            return otp
    return None


def _ensure_otp_verified(channel, target, submitted_code=""):
    """Return True if target is already OTP-verified or submitted_code matches an active OTP."""
    existing = _find_latest_otp(channel, target, verified_only=True)
    if existing and not existing.is_expired():
        return True
    cleaned_code = (submitted_code or "").strip()
    if len(cleaned_code) >= 4:
        otp = _find_latest_otp(channel, target, code=cleaned_code)
        if otp and not otp.is_expired():
            otp.is_verified = True
            otp.save(update_fields=["is_verified"])
            return True
    return False


def login_register_view(request):
    """Unified Sign-In & OTP Student Registration view."""
    if request.user.is_authenticated:
        return redirect("notifications:admin_console" if request.user.is_staff else "rides:dashboard")

    initial_mode = "register" if request.GET.get("mode") == "register" else "login"
    initial_otp_login = False
    notice = None
    error = None
    form_data = {}
    email_otp_verified = False
    mobile_otp_verified = False

    if request.method == "POST":
        action = request.POST.get("action", "login")

        if action == "login":
            identifier = request.POST.get("identifier", "").strip()
            form_data = {"identifier": identifier}
            password = request.POST.get("password", "")
            login_role = request.POST.get("login_role", "rider")
            matched_user = _find_user_by_identifier(identifier)
            if matched_user and not matched_user.is_active:
                error = "Your account has been suspended by Campus Admin. Contact IMCC support."
            else:
                user = (
                    authenticate(request, username=matched_user.username, password=password)
                    if matched_user
                    else None
                )
                if user is not None:
                    login(request, user)
                    if user.is_staff:
                        default_dest = "notifications:admin_console"
                    elif login_role == "owner":
                        default_dest = "/dashboard/?role=owner"
                    else:
                        default_dest = "rides:dashboard"
                    next_url = request.POST.get("next") or request.GET.get("next") or default_dest
                    return redirect(next_url)
                error = "Invalid credentials. Use the demo buttons below or check your email/password."

        elif action == "register":
            first_name = request.POST.get("first_name", "").strip()
            last_name = request.POST.get("last_name", "").strip()
            gender = request.POST.get("gender", "prefer_not").strip() or "prefer_not"
            campus = request.POST.get("campus", "").strip() or "IMCC, Pune"
            student_id_number = request.POST.get("student_id_number", "").strip()
            college_email = request.POST.get("college_email", "").strip().lower()
            mobile = request.POST.get("mobile", "").strip()
            preferred_role = request.POST.get("preferred_role", "rider").strip()
            if preferred_role not in ("rider", "owner"):
                preferred_role = "rider"
            password = request.POST.get("password", "")
            email_otp_code = request.POST.get("email_otp", "").strip()
            mobile_otp_code = request.POST.get("mobile_otp", "").strip()
            initial_mode = "register"

            form_data = {
                "first_name": first_name,
                "last_name": last_name,
                "gender": gender,
                "campus": campus,
                "student_id_number": student_id_number,
                "college_email": college_email,
                "mobile": mobile,
                "preferred_role": preferred_role,
                "email_otp": email_otp_code,
                "mobile_otp": mobile_otp_code,
            }

            email_otp_verified = _ensure_otp_verified("college_email", college_email, email_otp_code)
            mobile_otp_verified = _ensure_otp_verified("mobile", mobile, mobile_otp_code)

            if not (first_name and last_name and college_email and mobile and password):
                error = "Please complete all required registration fields."
            elif len(password) < 6:
                error = "Password must be at least 6 characters long."
            elif StudentUser.objects.filter(email__iexact=college_email).exists():
                error = "An account with this college email already exists. Please sign in instead."
            elif _find_user_by_phone_digits(mobile):
                error = "An account with this mobile number already exists. Please sign in instead."
            elif not email_otp_verified:
                error = "Please send and verify your college email OTP before registering."
            elif not mobile_otp_verified:
                error = "Please send and verify your mobile OTP before registering."
            else:
                raw_local = college_email.split("@")[0]
                base_username = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_local).strip("_")[:24] or "student"
                username = base_username
                suffix = 1
                while StudentUser.objects.filter(username=username).exists():
                    suffix += 1
                    username = f"{base_username[:20]}_{suffix}"

                with transaction.atomic():
                    user = StudentUser.objects.create_user(
                        username=username,
                        email=college_email,
                        password=password,
                        first_name=first_name,
                        last_name=last_name,
                        phone=mobile,
                        gender=gender,
                        campus=campus,
                        student_id_number=student_id_number,
                        preferred_role=preferred_role,
                        college_email_verified=True,
                        mobile_verified=True,
                        verification_status="verified",
                    )
                    _ensure_student_wallet_and_welcome(user)
                login(request, user)
                messages.success(request, "Student registered & verified — welcome to RideSync!")
                return redirect("/dashboard/?role=owner" if preferred_role == "owner" else "rides:dashboard")

        elif action == "otp_login":
            identifier = request.POST.get("identifier", "").strip()
            otp_code = request.POST.get("login_otp", "").strip()
            login_role = request.POST.get("login_role", "rider")
            initial_otp_login = True
            form_data = {"identifier": identifier}
            user = _find_user_by_identifier(identifier)
            if not user:
                error = "No registered student matched that phone or email."
            elif not user.is_active:
                error = "Your account has been suspended by Campus Admin."
            else:
                target = user.email if "@" in identifier else (user.phone or user.email)
                channel = "college_email" if "@" in target else "mobile"
                otp_record = _find_latest_otp(channel, target, code=otp_code) or _find_latest_otp(
                    channel, identifier, code=otp_code
                )
                if not otp_record or otp_record.is_expired():
                    error = "Invalid or expired OTP code. Request a new OTP and try again."
                else:
                    otp_record.is_verified = True
                    otp_record.save(update_fields=["is_verified"])
                    login(request, user)
                    if user.is_staff:
                        return redirect("notifications:admin_console")
                    return redirect("/dashboard/?role=owner" if login_role == "owner" else "rides:dashboard")

    return render(
        request,
        "accounts/login.html",
        {
            "initial_mode": initial_mode,
            "initial_otp_login": initial_otp_login,
            "notice": notice,
            "error": error,
            "next_url": request.GET.get("next", ""),
            "form_data": form_data,
            "email_otp_verified": email_otp_verified,
            "mobile_otp_verified": mobile_otp_verified,
        },
    )


@require_POST
def send_otp_api(request):
    """Issue a 6-digit OTP for college email or WhatsApp (Baileys QR) mobile delivery."""
    data = _parse_json_or_post(request)
    channel = data.get("channel", "")
    purpose = (data.get("purpose") or "").strip().lower()
    target = (data.get("target") or "").strip()

    if channel not in ("college_email", "mobile"):
        return JsonResponse({"ok": False, "error": "Invalid verification channel."}, status=400)

    if channel == "college_email":
        target = target.lower()
        if "@" not in target or "." not in target.split("@")[-1]:
            return JsonResponse({"ok": False, "error": "Enter a valid college email address."}, status=400)
        if purpose == "register" and StudentUser.objects.filter(email__iexact=target).exists():
            return JsonResponse(
                {"ok": False, "error": "This college email is already registered. Sign in instead."},
                status=400,
            )
    else:
        digits = _normalize_digits(target)
        if len(digits) < 7:
            return JsonResponse({"ok": False, "error": "Enter a valid mobile number."}, status=400)
        if purpose == "register" and _find_user_by_phone_digits(target):
            return JsonResponse(
                {"ok": False, "error": "This mobile number is already registered. Sign in instead."},
                status=400,
            )

    if purpose == "login" and not _find_user_by_identifier(target):
        return JsonResponse(
            {"ok": False, "error": "No registered student matched that phone or email."},
            status=404,
        )

    code = f"{secrets.randbelow(900000) + 100000}"
    otp_record = OTPVerification.objects.create(
        channel=channel,
        target=target,
        code=code,
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    if channel == "mobile":
        wa_delivered, wa_code, wa_error = send_whatsapp_otp(
            target, code, purpose=purpose or "login"
        )
        if wa_delivered:
            return JsonResponse(
                {
                    "ok": True,
                    "delivery": "whatsapp",
                    "message": f"WhatsApp OTP sent to {target}.",
                }
            )
        if wa_code == "not_on_whatsapp":
            otp_record.delete()
            return JsonResponse(
                {"ok": False, "error": wa_error or "This number is not registered on WhatsApp."},
                status=400,
            )

        payload = {
            "ok": True,
            "delivery": "fallback",
            "gateway_status": wa_code,
            "message": f"Verification OTP generated for {target}.",
        }
        if settings.DEBUG:
            payload["dev_otp"] = code
            payload["message"] = f"Verification OTP for {target} (Demo OTP: {code})."
        return JsonResponse(payload)

    purpose_text = "student registration" if purpose == "register" else "account sign-in"
    try:
        sent, email_delivery = send_email(
            "RideSync verification code",
            f"Your RideSync OTP for {purpose_text} is {code}. "
            "It expires in 10 minutes. Do not share this code with anyone.",
            target,
        )
    except (EmailCredentialError, OSError, smtplib.SMTPException):
        otp_record.delete()
        return JsonResponse(
            {"ok": False, "error": "Could not deliver the email OTP. Please try again."},
            status=503,
        )
    if not sent:
        otp_record.delete()
        return JsonResponse(
            {"ok": False, "error": "Could not deliver the email OTP. Please try again."},
            status=503,
        )

    payload = {
        "ok": True,
        "delivery": email_delivery,
        "message": f"Verification OTP sent to {target}.",
    }
    if settings.DEBUG and email_delivery == "console":
        payload["dev_otp"] = code
        payload["message"] = f"Verification OTP sent to {target} (Demo OTP: {code})."
    return JsonResponse(payload)


@require_POST
def send_password_reset_otp_api(request):
    """Send independent password-reset OTPs to a verified email and WhatsApp number."""
    data = _parse_json_or_post(request)
    identifier = (data.get("identifier") or "").strip()
    user = _find_user_by_identifier(identifier)
    if (
        not user
        or not user.is_active
        or not user.email
        or not user.phone
        or not user.college_email_verified
        or not user.mobile_verified
    ):
        return JsonResponse(
            {"ok": False, "error": "No eligible account matched those details."},
            status=400,
        )

    email_code = f"{secrets.randbelow(900000) + 100000}"
    mobile_code = f"{secrets.randbelow(900000) + 100000}"
    expires_at = timezone.now() + timedelta(minutes=10)
    email_otp = OTPVerification.objects.create(
        channel="college_email",
        target=user.email.lower(),
        code=email_code,
        expires_at=expires_at,
    )
    mobile_otp = OTPVerification.objects.create(
        channel="mobile",
        target=user.phone,
        code=mobile_code,
        expires_at=expires_at,
    )

    wa_delivered, _, _ = send_whatsapp_otp(
        user.phone, mobile_code, purpose="password_reset"
    )
    if not wa_delivered:
        OTPVerification.objects.filter(pk__in=(email_otp.pk, mobile_otp.pk)).delete()
        return JsonResponse(
            {"ok": False, "error": "Could not deliver the WhatsApp OTP. Please try again."},
            status=503,
        )

    try:
        sent, email_delivery = send_email(
            "RideSync password reset code",
            f"Your RideSync password reset OTP is {email_code}. It expires in 10 minutes. "
            "Do not share this code with anyone.",
            user.email,
        )
    except (EmailCredentialError, OSError, smtplib.SMTPException):
        sent = 0
        email_delivery = "unavailable"

    if not sent:
        OTPVerification.objects.filter(pk__in=(email_otp.pk, mobile_otp.pk)).delete()
        return JsonResponse(
            {"ok": False, "error": "Could not deliver the email OTP. Please try again."},
            status=503,
        )

    message = (
        "Separate password-reset codes were sent to your registered email and WhatsApp."
    )
    if email_delivery == "console":
        message = (
            "WhatsApp OTP sent. Email OTP is in the development server output; "
            "configure SMTP to receive it in your inbox."
        )

    return JsonResponse(
        {
            "ok": True,
            "message": message,
        }
    )


@require_POST
def complete_password_reset_api(request):
    """Change a student's password only after both latest reset OTPs are supplied."""
    data = _parse_json_or_post(request)
    identifier = (data.get("identifier") or "").strip()
    email_code = (data.get("email_code") or "").strip()
    mobile_code = (data.get("mobile_code") or "").strip()
    password = data.get("password") or ""
    password_confirm = data.get("password_confirm") or ""
    user = _find_user_by_identifier(identifier)

    if (
        not user
        or not user.is_active
        or not user.college_email_verified
        or not user.mobile_verified
    ):
        return JsonResponse({"ok": False, "error": "The reset request is invalid or expired."}, status=400)
    if len(email_code) != 6 or len(mobile_code) != 6:
        return JsonResponse({"ok": False, "error": "Enter both 6-digit OTPs."}, status=400)
    if not password or password != password_confirm:
        return JsonResponse({"ok": False, "error": "The new passwords do not match."}, status=400)

    try:
        validate_password(password, user)
    except ValidationError as exc:
        return JsonResponse({"ok": False, "error": " ".join(exc.messages)}, status=400)

    with transaction.atomic():
        locked_user = StudentUser.objects.select_for_update().get(pk=user.pk)
        email_otp = (
            OTPVerification.objects.select_for_update()
            .filter(channel="college_email", target__iexact=locked_user.email)
            .order_by("-created_at")
            .first()
        )
        mobile_otp = (
            OTPVerification.objects.select_for_update()
            .filter(channel="mobile", target=locked_user.phone)
            .order_by("-created_at")
            .first()
        )
        if (
            not email_otp
            or not mobile_otp
            or email_otp.code != email_code
            or mobile_otp.code != mobile_code
            or email_otp.is_expired()
            or mobile_otp.is_expired()
        ):
            return JsonResponse(
                {"ok": False, "error": "The reset codes are incorrect or expired. Request new codes."},
                status=400,
            )

        locked_user.set_password(password)
        locked_user.save(update_fields=["password"])
        email_otp.delete()
        mobile_otp.delete()

    return JsonResponse({"ok": True, "message": "Password reset successfully. Sign in with your new password."})


@require_POST
def verify_otp_api(request):
    """Verify a 6-digit OTP for college email or mobile number."""
    data = _parse_json_or_post(request)
    channel = data.get("channel", "")
    target = (data.get("target") or "").strip()
    if channel == "college_email":
        target = target.lower()
    code = (data.get("code") or "").strip()

    if channel not in ("college_email", "mobile"):
        return JsonResponse({"ok": False, "error": "Invalid verification channel."}, status=400)
    if len(code) < 4:
        return JsonResponse({"ok": False, "error": "Enter the 6-digit OTP code."}, status=400)

    otp = _find_latest_otp(channel, target, code=code)
    if not otp:
        return JsonResponse({"ok": False, "error": "Incorrect OTP code. Please check and retry."}, status=400)
    if otp.is_expired():
        return JsonResponse({"ok": False, "error": "This OTP has expired. Please request a new one."}, status=400)

    otp.is_verified = True
    otp.save(update_fields=["is_verified"])
    return JsonResponse({"ok": True, "message": "OTP verified successfully."})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("accounts:login")


@login_required
def profile_view(request):
    """Student profile, campus verification status, and SOS emergency settings."""
    user = request.user
    if request.method == "POST":
        user.first_name = request.POST.get("first_name", user.first_name).strip() or user.first_name
        user.last_name = request.POST.get("last_name", user.last_name).strip() or user.last_name
        user.campus = request.POST.get("campus", user.campus).strip() or user.campus
        user.student_id_number = request.POST.get("student_id_number", user.student_id_number).strip()
        user.gender = request.POST.get("gender", user.gender)
        user.preferred_role = request.POST.get("preferred_role", user.preferred_role)
        user.sos_contact_name = request.POST.get("sos_contact_name", user.sos_contact_name).strip()
        user.sos_contact_phone = request.POST.get("sos_contact_phone", user.sos_contact_phone).strip()
        user.save()
        messages.success(request, "Student profile & safety settings updated.")
        return redirect("accounts:profile")

    feedbacks = user.received_feedbacks.select_related("reviewer", "booking__pool")[:6]
    return render(
        request,
        "accounts/profile.html",
        {
            "active_nav": "profile",
            "feedbacks": feedbacks,
        },
    )


def whatsapp_gateway_view(request):
    """Admin-only Baileys QR setup & live WhatsApp OTP gateway section."""
    if not request.user.is_authenticated:
        return redirect(f"{reverse('accounts:login')}?next={request.path}")
    if not request.user.is_staff:
        messages.error(request, "Admin access is required to manage the WhatsApp OTP gateway.")
        return redirect("rides:dashboard")

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action in ("reconnect", "logout"):
            ok, msg = trigger_gateway_action(action)
            if ok:
                messages.success(request, msg)
            else:
                messages.error(request, msg)
        elif action == "test_otp":
            test_phone = (request.POST.get("test_phone") or "").strip()
            if len(_normalize_digits(test_phone)) < 10:
                messages.error(request, "Enter a valid 10-digit or +91 WhatsApp mobile number.")
            else:
                code = f"{secrets.randbelow(900000) + 100000}"
                OTPVerification.objects.create(
                    channel="mobile",
                    target=test_phone,
                    code=code,
                    expires_at=timezone.now() + timedelta(minutes=10),
                )
                delivered, wa_code, wa_error = send_whatsapp_otp(
                    test_phone, code, purpose="login"
                )
                if delivered:
                    messages.success(
                        request, f"Test WhatsApp OTP {code} sent to {test_phone} via Baileys!"
                    )
                else:
                    messages.error(
                        request,
                        wa_error or f"Could not send WhatsApp OTP ({wa_code}). Scan QR first.",
                    )
        return redirect("accounts:whatsapp_gateway")

    gateway = get_gateway_status()
    stats = {
        "pending_students": StudentUser.objects.filter(
            is_staff=False, verification_status="pending"
        ).count(),
        "pending_vehicles": Vehicle.objects.filter(verification_status="pending").count(),
        "open_reports": ComplaintReport.objects.filter(status__in=["open", "investigating"]).count(),
    }
    return render(
        request,
        "accounts/whatsapp_gateway.html",
        {
            "active_section": "whatsapp",
            "stats": stats,
            "gateway": gateway,
            "gateway_url": getattr(settings, "BAILEYS_GATEWAY_URL", "http://127.0.0.1:3100"),
        },
    )


def whatsapp_status_api(request):
    """JSON status endpoint polled by the QR pairing UI & login screen."""
    gateway = get_gateway_status()
    can_manage = _can_manage_whatsapp_gateway(request)
    data = {
        "ok": True,
        "reachable": gateway["reachable"],
        "status": gateway["status"],
        "connected": gateway["status"] == "connected",
        "can_manage": can_manage,
    }
    if can_manage:
        data.update(
            {
                "qr_data_url": gateway["qr_data_url"],
                "connected_phone": gateway["connected_phone"],
                "connected_name": gateway["connected_name"],
                "last_error": gateway["last_error"],
            }
        )
    return JsonResponse(data)


@require_POST
def whatsapp_reconnect_api(request):
    """Trigger fresh QR generation on the Baileys WhatsApp gateway."""
    if not _can_manage_whatsapp_gateway(request):
        return JsonResponse({"ok": False, "error": "Admin access required."}, status=403)
    ok, msg = trigger_gateway_action("reconnect")
    return JsonResponse({"ok": ok, "message": msg}, status=200 if ok else 503)


@require_POST
def whatsapp_logout_api(request):
    """Unlink the currently paired WhatsApp session and generate a fresh QR code."""
    if not _can_manage_whatsapp_gateway(request):
        return JsonResponse({"ok": False, "error": "Admin access required."}, status=403)
    ok, msg = trigger_gateway_action("logout")
    return JsonResponse({"ok": ok, "message": msg}, status=200 if ok else 503)
