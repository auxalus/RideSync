import json
import os
import re
import secrets
import smtplib
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache

from ridesync_project.http_security import safe_redirect_target
from notifications.email_delivery import EmailCredentialError, send_email
from notifications.services import create_user_notification, notify_staff_admins
from wallet.models import CampusPass, WalletAccount, WalletTransaction
from .models import OTPVerification, StudentUser
from .rate_limits import login_rate_limited, rate_limit_api
from .whatsapp_otp import get_gateway_status, send_whatsapp_otp, trigger_gateway_action

MAX_OTP_ATTEMPTS = 5
GENERIC_LOGIN_OTP_MESSAGE = "If an eligible account exists, a verification code will be sent."
GENERIC_PASSWORD_RESET_ERROR = "The reset request is invalid or expired."


def _can_manage_whatsapp_gateway(request):
    """Baileys QR pairing and session controls belong strictly to Superadmin (is_superuser)."""
    return bool(request.user.is_authenticated and request.user.is_superuser)


def _parse_json_or_post(request):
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
        create_user_notification(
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


def _find_latest_otp(channel, target, purpose=None):
    """Locate the newest OTPVerification matching target (normalized for email/phone)."""
    qs = OTPVerification.objects.filter(channel=channel)
    if purpose:
        qs = qs.filter(purpose=purpose)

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
    """Return True only when the latest unexpired challenge is verified."""
    otp = _find_latest_otp(channel, target, purpose="register")
    if not otp:
        return False

    cleaned_code = (submitted_code or "").strip()
    with transaction.atomic():
        otp = OTPVerification.objects.select_for_update().get(pk=otp.pk)
        if otp.is_expired() or otp.failed_attempts >= MAX_OTP_ATTEMPTS:
            return False
        if otp.is_verified:
            return True
        if not re.fullmatch(r"[0-9]{6}", cleaned_code):
            return False
        if not check_password(cleaned_code, otp.code):
            _record_failed_otp_attempt(otp)
            return False
        otp.is_verified = True
        otp.save(update_fields=["is_verified"])
        return True


def _record_failed_otp_attempt(otp):
    otp.failed_attempts += 1
    fields = ["failed_attempts"]
    if otp.failed_attempts >= MAX_OTP_ATTEMPTS:
        otp.expires_at = timezone.now()
        fields.append("expires_at")
    otp.save(update_fields=fields)


def _otp_code_matches_locked(otp, submitted_code):
    if not otp or otp.is_expired() or otp.failed_attempts >= MAX_OTP_ATTEMPTS:
        return False
    if not check_password(submitted_code, otp.code):
        _record_failed_otp_attempt(otp)
        return False
    return True


def _verify_otp_challenge(channel, target, submitted_code, purpose):
    otp = _find_latest_otp(channel, target, purpose=purpose)
    if not otp:
        return False

    with transaction.atomic():
        otp = OTPVerification.objects.select_for_update().get(pk=otp.pk)
        if otp.is_expired() or otp.failed_attempts >= MAX_OTP_ATTEMPTS:
            return False
        if not re.fullmatch(r"[0-9]{6}", submitted_code):
            _record_failed_otp_attempt(otp)
            return False
        if otp.is_verified:
            if check_password(submitted_code, otp.code):
                return True
            _record_failed_otp_attempt(otp)
            return False
        if not check_password(submitted_code, otp.code):
            _record_failed_otp_attempt(otp)
            return False
        otp.is_verified = True
        otp.save(update_fields=["is_verified"])
        return True


def _post_login_destination(user, login_role=""):
    """Route authenticated users by account role after unified sign-in."""
    if user.is_staff:
        return "notifications:admin_console"
    if login_role == "owner" or (not login_role and user.preferred_role == "owner"):
        return "/dashboard/?role=owner"
    return "rides:dashboard"


@never_cache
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
        if login_rate_limited(request):
            error = "Too many sign-in attempts. Please wait before trying again."
            action = ""
        else:
            action = request.POST.get("action", "login")

        if action == "login":
            identifier = request.POST.get("identifier", "").strip()
            form_data = {"identifier": identifier}
            password = request.POST.get("password", "")
            login_role = request.POST.get("login_role", "").strip()
            matched_user = _find_user_by_identifier(identifier)
            if matched_user and not matched_user.is_active:
                error = "Invalid credentials or unavailable account."
            else:
                user = (
                    authenticate(request, username=matched_user.username, password=password)
                    if matched_user
                    else None
                )
                if user is not None:
                    login(request, user)
                    default_dest = _post_login_destination(user, login_role)
                    next_url = safe_redirect_target(
                        request,
                        request.POST.get("next") or request.GET.get("next"),
                        default_dest,
                    )
                    return redirect(next_url)
                error = "Invalid credentials or unavailable account."

        elif action == "register":
            first_name = request.POST.get("first_name", "").strip()
            last_name = request.POST.get("last_name", "").strip()
            gender = request.POST.get("gender", "prefer_not").strip() or "prefer_not"
            campus = request.POST.get("campus", "").strip() or "IMCC, Pune"
            student_id_number = request.POST.get("student_id_number", "").strip()
            college_email = request.POST.get("college_email", "").strip().lower()
            mobile = request.POST.get("mobile", "").strip()
            preferred_role = request.POST.get("preferred_role", "rider").strip()
            password = request.POST.get("password", "")
            email_otp_code = request.POST.get("email_otp", "").strip()
            mobile_otp_code = request.POST.get("mobile_otp", "").strip()
            initial_mode = "register"
            try:
                validate_email(college_email)
                email_is_valid = True
            except ValidationError:
                email_is_valid = False

            password_validation_error = ""
            if password:
                candidate = StudentUser(
                    username=college_email.split("@")[0][:150] or "student",
                    email=college_email,
                    first_name=first_name,
                    last_name=last_name,
                )
                try:
                    validate_password(password, candidate)
                except ValidationError as exc:
                    password_validation_error = " ".join(exc.messages)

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
            elif len(first_name) > 150 or len(last_name) > 150:
                error = "Names must be 150 characters or fewer."
            elif len(campus) > 120 or len(student_id_number) > 40:
                error = "Campus or student ID is too long."
            elif gender not in dict(StudentUser.GENDER_CHOICES):
                error = "Choose a valid gender option."
            elif preferred_role not in ("rider", "owner"):
                error = "Choose a valid account role."
            elif not email_is_valid:
                error = "Enter a valid college email address."
            elif len(mobile) > 20 or not 7 <= len(_normalize_digits(mobile)) <= 15:
                error = "Enter a valid mobile number."
            elif password_validation_error:
                error = password_validation_error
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
            login_role = request.POST.get("login_role", "").strip()
            initial_otp_login = True
            form_data = {"identifier": identifier}
            user = _find_user_by_identifier(identifier)
            if not user:
                error = "Invalid or expired sign-in code."
            elif not user.is_active:
                error = "Invalid or expired sign-in code."
            else:
                target = user.email if "@" in identifier else (user.phone or user.email)
                channel = "college_email" if "@" in target else "mobile"
                verified = _verify_otp_challenge(channel, target, otp_code, purpose="login")
                if not verified:
                    error = "Invalid or expired OTP code. Request a new OTP and try again."
                else:
                    login(request, user)
                    OTPVerification.objects.filter(
                        channel=channel,
                        target__iexact=target if channel == "college_email" else target,
                        purpose="login",
                        is_verified=True,
                    ).delete()
                    default_dest = _post_login_destination(user, login_role)
                    next_url = safe_redirect_target(
                        request,
                        request.POST.get("next") or request.GET.get("next"),
                        default_dest,
                    )
                    return redirect(next_url)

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


@never_cache
@require_POST
@rate_limit_api(
    "otp-send",
    (("ip", 30, 3600), ("identity", 5, 3600)),
    identity_fields=("channel", "target", "purpose"),
)
def send_otp_api(request):
    """Issue a 6-digit OTP for college email or WhatsApp (Baileys QR) mobile delivery."""
    try:
        data = _parse_json_or_post(request)
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
    channel = data.get("channel", "")
    purpose = (data.get("purpose") or "register").strip().lower()
    target = (data.get("target") or "").strip()

    if channel not in ("college_email", "mobile"):
        return JsonResponse({"ok": False, "error": "Invalid verification channel."}, status=400)
    if purpose not in ("register", "login"):
        return JsonResponse({"ok": False, "error": "Invalid OTP purpose."}, status=400)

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
            {
                "ok": True,
                "message": GENERIC_LOGIN_OTP_MESSAGE,
            }
        )

    code = f"{secrets.randbelow(900000) + 100000}"
    otp_record = OTPVerification.objects.create(
        channel=channel,
        purpose=purpose,
        target=target,
        code=make_password(code),
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    if channel == "mobile":
        wa_delivered, wa_code, wa_error = send_whatsapp_otp(
            target, code, purpose=purpose or "login"
        )
        if wa_delivered:
            if purpose == "login" and not settings.DEBUG:
                return JsonResponse({"ok": True, "message": GENERIC_LOGIN_OTP_MESSAGE})
            return JsonResponse(
                {
                    "ok": True,
                    "delivery": "whatsapp",
                    "message": f"WhatsApp OTP sent to {target}.",
                }
            )
        if wa_code == "not_on_whatsapp":
            otp_record.delete()
            if purpose == "login":
                return JsonResponse({"ok": True, "message": GENERIC_LOGIN_OTP_MESSAGE})
            return JsonResponse(
                {"ok": False, "error": wa_error or "This number is not registered on WhatsApp."},
                status=400,
            )

        if not settings.DEBUG:
            otp_record.delete()
            return JsonResponse(
                {"ok": False, "error": "WhatsApp OTP delivery is unavailable. Please try again later."},
                status=503,
            )

        if purpose == "login":
            payload = {
                "ok": True,
                "delivery": "fallback",
                "gateway_status": wa_code,
                "message": GENERIC_LOGIN_OTP_MESSAGE,
            }
            if settings.DEBUG:
                payload["dev_otp"] = code
            return JsonResponse(payload)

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

    payload = (
        {"ok": True, "message": GENERIC_LOGIN_OTP_MESSAGE}
        if purpose == "login"
        else {
            "ok": True,
            "delivery": email_delivery,
            "message": f"Verification OTP sent to {target}.",
        }
    )
    if settings.DEBUG and email_delivery == "console":
        payload["dev_otp"] = code
        payload["message"] = f"Verification OTP sent to {target} (Demo OTP: {code})."
    return JsonResponse(payload)


def _reset_channel_for_identifier(identifier):
    """Determine which single OTP delivery channel to use for password reset."""
    return "college_email" if "@" in (identifier or "") else "mobile"


@never_cache
@require_POST
@rate_limit_api(
    "password-reset-send",
    (("ip", 30, 3600), ("identity", 5, 3600), ("identity", 1, 60)),
    identity_fields=("identifier",),
)
def send_password_reset_otp_api(request):
    """Send a password-reset OTP strictly to the identifier channel entered (email OR mobile)."""
    try:
        data = _parse_json_or_post(request)
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
    identifier = (data.get("identifier") or "").strip()
    channel = _reset_channel_for_identifier(identifier)
    user = _find_user_by_identifier(identifier)

    eligible = bool(user and user.is_active)
    if eligible and channel == "college_email":
        eligible = bool(user.email and user.college_email_verified)
    elif eligible:
        eligible = bool(user.phone and user.mobile_verified)

    if not eligible:
        return JsonResponse(
            {
                "ok": True,
                "channel": channel,
                "message": "If an eligible account exists, a password-reset OTP will be sent.",
            }
        )

    code = f"{secrets.randbelow(900000) + 100000}"
    expires_at = timezone.now() + timedelta(minutes=10)

    if channel == "mobile":
        mobile_otp = OTPVerification.objects.create(
            channel="mobile",
            purpose="password_reset",
            target=user.phone,
            code=make_password(code),
            expires_at=expires_at,
        )
        wa_delivered, _, _ = send_whatsapp_otp(
            user.phone, code, purpose="password_reset"
        )
        if not wa_delivered:
            mobile_otp.delete()
            return JsonResponse(
                {"ok": False, "error": "Could not deliver the WhatsApp OTP. Please try again."},
                status=503,
            )
        return JsonResponse(
            {
                "ok": True,
                "channel": "mobile",
                "message": "If an eligible account exists, a WhatsApp OTP will be sent.",
            }
        )

    email_otp = OTPVerification.objects.create(
        channel="college_email",
        purpose="password_reset",
        target=user.email.lower(),
        code=make_password(code),
        expires_at=expires_at,
    )
    try:
        sent, email_delivery = send_email(
            "RideSync password reset code",
            f"Your RideSync password reset OTP is {code}. It expires in 10 minutes. "
            "Do not share this code with anyone.",
            user.email,
        )
    except (EmailCredentialError, OSError, smtplib.SMTPException):
        sent = 0
        email_delivery = "unavailable"

    if not sent:
        email_otp.delete()
        return JsonResponse(
            {"ok": False, "error": "Could not deliver the email OTP. Please try again."},
            status=503,
        )

    message = "If an eligible account exists, an email OTP will be sent."
    if email_delivery == "console":
        message = (
            "Email OTP is in the development server output; "
            "configure SMTP to receive it in your inbox."
        )

    return JsonResponse(
        {
            "ok": True,
            "channel": "college_email",
            "message": message,
        }
    )


@never_cache
@require_POST
@rate_limit_api(
    "password-reset-confirm",
    (("ip", 30, 3600), ("identity", 10, 3600), ("identity", 5, 60)),
    identity_fields=("identifier",),
)
def complete_password_reset_api(request):
    """Change a student's password after verifying only the active channel's reset OTP."""
    try:
        data = _parse_json_or_post(request)
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
    identifier = (data.get("identifier") or "").strip()
    channel = _reset_channel_for_identifier(identifier)
    submitted_code = (
        (data.get("email_code") if channel == "college_email" else data.get("mobile_code"))
        or data.get("code")
        or ""
    ).strip()
    password = data.get("password") or ""
    password_confirm = data.get("password_confirm") or ""
    user = _find_user_by_identifier(identifier)

    channel_verified = bool(
        user
        and user.is_active
        and (
            (channel == "college_email" and user.college_email_verified and user.email)
            or (channel == "mobile" and user.mobile_verified and user.phone)
        )
    )
    if not channel_verified:
        return JsonResponse({"ok": False, "error": GENERIC_PASSWORD_RESET_ERROR}, status=400)
    if not re.fullmatch(r"[0-9]{6}", submitted_code):
        return JsonResponse({"ok": False, "error": GENERIC_PASSWORD_RESET_ERROR}, status=400)
    if not password or password != password_confirm:
        return JsonResponse({"ok": False, "error": GENERIC_PASSWORD_RESET_ERROR}, status=400)

    try:
        validate_password(password, user)
    except ValidationError:
        return JsonResponse({"ok": False, "error": GENERIC_PASSWORD_RESET_ERROR}, status=400)

    with transaction.atomic():
        locked_user = StudentUser.objects.select_for_update().get(pk=user.pk)
        otp_filter = (
            {"channel": "college_email", "purpose": "password_reset", "target__iexact": locked_user.email}
            if channel == "college_email"
            else {"channel": "mobile", "purpose": "password_reset", "target": locked_user.phone}
        )
        otp_record = (
            OTPVerification.objects.select_for_update()
            .filter(**otp_filter)
            .order_by("-created_at")
            .first()
        )
        if not otp_record:
            return JsonResponse(
                {"ok": False, "error": "The reset code is incorrect or expired. Request a new code."},
                status=400,
            )
        if not _otp_code_matches_locked(otp_record, submitted_code):
            return JsonResponse(
                {"ok": False, "error": GENERIC_PASSWORD_RESET_ERROR},
                status=400,
            )

        locked_user.set_password(password)
        locked_user.save(update_fields=["password"])
        otp_record.delete()

    return JsonResponse({"ok": True, "message": "Password reset successfully. Sign in with your new password."})


@never_cache
@require_POST
@rate_limit_api(
    "otp-verify",
    (("ip", 60, 3600), ("identity", 15, 3600), ("identity", 5, 60)),
    identity_fields=("channel", "target"),
)
def verify_otp_api(request):
    """Verify a 6-digit OTP for college email or mobile number."""
    try:
        data = _parse_json_or_post(request)
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
    channel = data.get("channel", "")
    purpose = (data.get("purpose") or "register").strip().lower()
    target = (data.get("target") or "").strip()
    if channel == "college_email":
        target = target.lower()
    code = (data.get("code") or "").strip()

    if channel not in ("college_email", "mobile"):
        return JsonResponse({"ok": False, "error": "Invalid verification channel."}, status=400)
    if purpose != "register":
        return JsonResponse({"ok": False, "error": "Invalid verification purpose."}, status=400)
    if not re.fullmatch(r"[0-9]{6}", code):
        return JsonResponse({"ok": False, "error": "Enter the 6-digit OTP code."}, status=400)

    if not _verify_otp_challenge(channel, target, code, purpose="register"):
        return JsonResponse(
            {"ok": False, "error": "Incorrect or expired OTP. Request a new code if needed."},
            status=400,
        )
    return JsonResponse({"ok": True, "message": "OTP verified successfully."})


@never_cache
@require_POST
def logout_view(request):
    logout(request)
    response = redirect("accounts:login")
    response.delete_cookie(
        settings.SESSION_COOKIE_NAME,
        path=settings.SESSION_COOKIE_PATH,
        domain=settings.SESSION_COOKIE_DOMAIN,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )
    response["Clear-Site-Data"] = '"cookies", "storage", "cache"'
    return response


@never_cache
def session_status_api(request):
    """Return minimal uncached authentication status for history/bfcache guards."""
    return JsonResponse({"authenticated": bool(request.user.is_authenticated)})


ALLOWED_ID_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}
MAX_ID_UPLOAD_BYTES = 5 * 1024 * 1024


def _validate_id_upload(uploaded_file, label):
    """Validate uploaded College ID photo/scan type and size."""
    if not uploaded_file:
        return None
    ext = os.path.splitext(uploaded_file.name or "")[1].lower()
    if ext not in ALLOWED_ID_EXTENSIONS:
        return f"{label} must be a JPG, PNG, WEBP, or PDF file."
    if uploaded_file.size > MAX_ID_UPLOAD_BYTES:
        return f"{label} must be 5 MB or smaller."
    return None


@login_required
@never_cache
def profile_view(request):
    """Student profile, campus verification status, and SOS emergency settings."""
    user = request.user
    if request.method == "POST":
        action = request.POST.get("action", "update_profile")
        if action == "submit_verification":
            student_id_number = request.POST.get(
                "student_id_number", user.student_id_number
            ).strip()
            campus = request.POST.get("campus", user.campus).strip()
            front_file = request.FILES.get("student_id_front")
            back_file = request.FILES.get("student_id_back")

            if not student_id_number or len(student_id_number) > 40:
                messages.error(request, "Enter a valid Student ID number (up to 40 characters).")
                return redirect("accounts:profile")
            if len(campus) > 120:
                messages.error(request, "Campus name must be 120 characters or fewer.")
                return redirect("accounts:profile")
            if not front_file and not user.student_id_front:
                messages.error(request, "Please upload a photo of the front of your college ID.")
                return redirect("accounts:profile")
            if not back_file and not user.student_id_back:
                messages.error(request, "Please upload a photo of the back of your college ID.")
                return redirect("accounts:profile")

            for file_obj, label in (
                (front_file, "College ID front"),
                (back_file, "College ID back"),
            ):
                err = _validate_id_upload(file_obj, label)
                if err:
                    messages.error(request, err)
                    return redirect("accounts:profile")

            user.student_id_number = student_id_number
            if campus:
                user.campus = campus
            if front_file:
                user.student_id_front = front_file
            if back_file:
                user.student_id_back = back_file
            user.verification_status = "pending"
            user.verification_rejection_reason = ""
            user.verification_submitted_at = timezone.now()
            user.save(
                update_fields=[
                    "student_id_number",
                    "campus",
                    "student_id_front",
                    "student_id_back",
                    "verification_status",
                    "verification_rejection_reason",
                    "verification_submitted_at",
                ]
            )
            notify_staff_admins(
                category="verification",
                title="Student ID submitted for review",
                message=f"{user.display_name} ({student_id_number}) uploaded front & back college ID photos.",
                link_url="/admin-panel/?section=students&tab=pending",
                exclude_user_id=user.id,
            )
            messages.success(
                request,
                "College ID front & back submitted for verification. Campus Admin will review shortly.",
            )
            return redirect("accounts:profile")

        gender = request.POST.get("gender", user.gender)
        preferred_role = request.POST.get("preferred_role", user.preferred_role)
        first_name = request.POST.get("first_name", user.first_name).strip()
        last_name = request.POST.get("last_name", user.last_name).strip()
        campus = request.POST.get("campus", user.campus).strip()
        student_id_number = request.POST.get("student_id_number", user.student_id_number).strip()
        sos_contact_name = request.POST.get("sos_contact_name", user.sos_contact_name).strip()
        sos_contact_phone = request.POST.get("sos_contact_phone", user.sos_contact_phone).strip()
        if (
            gender not in dict(StudentUser.GENDER_CHOICES)
            or preferred_role not in ("rider", "owner")
            or len(first_name) > 150
            or len(last_name) > 150
            or len(campus) > 120
            or len(student_id_number) > 40
            or len(sos_contact_name) > 100
            or len(sos_contact_phone) > 20
        ):
            messages.error(request, "Check the profile fields and try again.")
            return redirect("accounts:profile")

        user.first_name = first_name or user.first_name
        user.last_name = last_name or user.last_name
        user.campus = campus or user.campus
        user.student_id_number = student_id_number
        user.gender = gender
        user.preferred_role = preferred_role
        user.sos_contact_name = sos_contact_name
        user.sos_contact_phone = sos_contact_phone
        user.save()
        messages.success(request, "Student profile & safety settings updated.")
        return redirect("accounts:profile")

    feedbacks = user.received_feedbacks.select_related("reviewer", "booking__pool")[:6]
    vehicle_statuses = set(user.vehicles.values_list("verification_status", flat=True))
    if "verified" in vehicle_statuses:
        vehicle_verification_status = "verified"
    elif "pending" in vehicle_statuses:
        vehicle_verification_status = "pending"
    elif "rejected" in vehicle_statuses:
        vehicle_verification_status = "rejected"
    else:
        vehicle_verification_status = "none"
    return render(
        request,
        "accounts/profile.html",
        {
            "active_nav": "profile",
            "feedbacks": feedbacks,
            "vehicle_verification_status": vehicle_verification_status,
        },
    )


def whatsapp_gateway_view(request):
    """Superadmin-only Baileys QR setup route redirecting to /superadmin/."""
    if not request.user.is_authenticated:
        return redirect("notifications:superadmin_login")
    if not request.user.is_superuser:
        messages.error(request, "Superadmin access is required to manage the WhatsApp OTP gateway.")
        return redirect("notifications:admin_console" if request.user.is_staff else "rides:dashboard")
    return redirect("notifications:superadmin")


@never_cache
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
