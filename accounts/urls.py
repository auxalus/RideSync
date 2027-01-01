from django.urls import path
from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_register_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("api/auth/session-status/", views.session_status_api, name="session_status"),
    path("profile/", views.profile_view, name="profile"),
    path("api/auth/send-otp/", views.send_otp_api, name="send_otp"),
    path("api/auth/verify-otp/", views.verify_otp_api, name="verify_otp"),
    path("api/auth/password-reset/send-otp/", views.send_password_reset_otp_api, name="password_reset_send_otp"),
    path("api/auth/password-reset/confirm/", views.complete_password_reset_api, name="password_reset_confirm"),
    path("whatsapp-gateway/", views.whatsapp_gateway_view, name="whatsapp_gateway"),
    path("api/auth/whatsapp/status/", views.whatsapp_status_api, name="whatsapp_status"),
    path("api/auth/whatsapp/reconnect/", views.whatsapp_reconnect_api, name="whatsapp_reconnect"),
    path("api/auth/whatsapp/logout/", views.whatsapp_logout_api, name="whatsapp_logout"),
]
