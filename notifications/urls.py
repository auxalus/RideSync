from django.urls import path
from . import views

app_name = "notifications"

urlpatterns = [
    path("notifications/mark-read/", views.mark_notifications_read, name="mark_read"),
    path("reports/submit/", views.submit_report_view, name="submit_report"),
    path("admin-panel/", views.admin_console_view, name="admin_console"),
]
