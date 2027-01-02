import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.mail import EmailMessage, get_connection

from .models import GmailSMTPConfiguration


class EmailCredentialError(Exception):
    """Raised when an encrypted SMTP credential cannot be read."""


def _credential_cipher():
    digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_app_password(password):
    return _credential_cipher().encrypt(password.encode("utf-8")).decode("ascii")


def decrypt_app_password(encrypted_password):
    try:
        return _credential_cipher().decrypt(encrypted_password.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise EmailCredentialError(
            "The saved Gmail app password cannot be decrypted. Check the Django secret key."
        ) from exc


def _build_smtp_connection(gmail_config):
    return get_connection(
        backend="django.core.mail.backends.smtp.EmailBackend",
        host=gmail_config.smtp_host or "smtp.gmail.com",
        port=gmail_config.smtp_port or 587,
        username=gmail_config.sender_email,
        password=decrypt_app_password(gmail_config.encrypted_app_password),
        use_tls=bool(gmail_config.use_tls),
        timeout=10,
        fail_silently=False,
    )


def check_smtp_connection():
    """Verify SMTP TLS handshake and login using the enabled Superadmin SMTP config."""
    gmail_config = GmailSMTPConfiguration.objects.filter(pk=1, is_enabled=True).first()
    if not gmail_config or not gmail_config.sender_email or not gmail_config.encrypted_app_password:
        return False, "Save and enable SMTP settings before checking the connection."

    connection = _build_smtp_connection(gmail_config)
    opened = connection.open()
    try:
        connection.close()
    except Exception:
        pass
    host = gmail_config.smtp_host or "smtp.gmail.com"
    port = gmail_config.smtp_port or 587
    if opened:
        return True, f"SMTP TLS login succeeded on {host}:{port} as {gmail_config.sender_email}."
    return False, f"SMTP server {host}:{port} did not open cleanly."


def send_email(subject, body, recipient):
    """Send an email using the Superadmin SMTP account or configured Django backend."""
    gmail_config = GmailSMTPConfiguration.objects.filter(pk=1, is_enabled=True).first()
    if gmail_config:
        connection = _build_smtp_connection(gmail_config)
        from_email = gmail_config.sender_email
        delivery = "smtp"
    else:
        connection = get_connection(fail_silently=False)
        from_email = settings.DEFAULT_FROM_EMAIL
        delivery = (
            "console"
            if settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend"
            else "smtp"
        )

    message = EmailMessage(
        subject=subject,
        body=body,
        from_email=from_email,
        to=[recipient],
        connection=connection,
    )
    return message.send(fail_silently=False), delivery
