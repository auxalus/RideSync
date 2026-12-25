import json
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from notifications.models import Notification
from wallet.models import CampusPass, WalletAccount, WalletTransaction
from .models import OTPVerification, StudentUser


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
    notice = None
    error = None
    form_data = {}
    email_otp_verified = False
    mobile_otp_verified = False

    if request.method == "POST":
        action = request.POST.get("action", "login")

        if action == "login":
            identifier = request.POST.get("identifier", "").strip()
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
    """Issue a 6-digit OTP for college email or mobile verification."""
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

    code = f"{secrets.randbelow(900000) + 100000}"
    OTPVerification.objects.create(
        channel=channel,
        target=target,
        code=code,
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    payload = {
        "ok": True,
        "message": f"Verification OTP sent to {target}.",
    }
    if settings.DEBUG:
        payload["dev_otp"] = code
        payload["message"] = f"Verification OTP sent to {target} (Demo OTP: {code})."
    return JsonResponse(payload)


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
