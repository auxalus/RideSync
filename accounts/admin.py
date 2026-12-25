from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import OTPVerification, StudentUser


@admin.register(StudentUser)
class StudentUserAdmin(UserAdmin):
    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "campus",
        "verification_status",
        "college_email_verified",
        "mobile_verified",
        "rating_avg",
    )
    list_filter = ("verification_status", "gender", "campus", "is_staff")
    fieldsets = UserAdmin.fieldsets + (
        (
            "RideSync Student Profile",
            {
                "fields": (
                    "phone",
                    "gender",
                    "campus",
                    "student_id_number",
                    "college_email_verified",
                    "mobile_verified",
                    "verification_status",
                    "preferred_role",
                    "rating_avg",
                    "total_pools",
                    "green_streak_days",
                    "co2_saved_kg",
                    "sos_contact_name",
                    "sos_contact_phone",
                )
            },
        ),
    )


@admin.register(OTPVerification)
class OTPVerificationAdmin(admin.ModelAdmin):
    list_display = ("channel", "target", "code", "is_verified", "created_at", "expires_at")
    list_filter = ("channel", "is_verified")
    search_fields = ("target",)
