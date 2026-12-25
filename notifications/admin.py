from django.contrib import admin
from .models import ComplaintReport, Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "category", "title", "is_read", "created_at")
    list_filter = ("category", "is_read")
    search_fields = ("title", "message", "user__username")


@admin.register(ComplaintReport)
class ComplaintReportAdmin(admin.ModelAdmin):
    list_display = ("category", "reporter", "reported_user", "status", "created_at")
    list_filter = ("status", "category")
    search_fields = ("description", "reporter__username")
