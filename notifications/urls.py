from django.urls import path
from . import views

app_name = "notifications"

urlpatterns = [
    path("notifications/mark-read/", views.mark_notifications_read, name="mark_read"),
    path("notifications/feed/", views.user_notifications_api, name="notifications_feed"),
    path("reports/submit/", views.submit_report_view, name="submit_report"),
    path("admin-panel/", views.admin_console_view, name="admin_console"),
    path("admin-panel/rides-status/", views.admin_rides_status_api, name="admin_rides_status"),
    path("admin-panel/notifications/", views.admin_notifications_api, name="admin_notifications"),
    path("superadmin/", views.superadmin_view, name="superadmin"),
    path("superadmin/login/", views.superadmin_login_view, name="superadmin_login"),
]
