from django.urls import path
from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_register_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("profile/", views.profile_view, name="profile"),
    path("api/auth/send-otp/", views.send_otp_api, name="send_otp"),
    path("api/auth/verify-otp/", views.verify_otp_api, name="verify_otp"),
]
