from django.contrib import admin
from .models import RideBooking, RideFeedback, RidePool, Vehicle


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ("make_model", "vehicle_type", "plate_number", "owner", "verification_status", "spare_helmet_verified")
    list_filter = ("vehicle_type", "verification_status", "spare_helmet_verified")
    search_fields = ("make_model", "plate_number", "license_number", "owner__username")


@admin.register(RidePool)
class RidePoolAdmin(admin.ModelAdmin):
    list_display = ("origin", "destination", "host", "fare_per_seat", "available_seats", "gender_preference", "is_ev", "status")
    list_filter = ("status", "gender_preference", "is_ev", "is_recurring")
    search_fields = ("origin", "destination", "corridor_via", "host__username")


@admin.register(RideBooking)
class RideBookingAdmin(admin.ModelAdmin):
    list_display = ("boarding_pin", "pool", "rider", "status", "fare_amount", "booked_at")
    list_filter = ("status", "carries_own_helmet")
    search_fields = ("boarding_pin", "rider__username", "pickup_point", "drop_point")


@admin.register(RideFeedback)
class RideFeedbackAdmin(admin.ModelAdmin):
    list_display = ("booking", "reviewer", "reviewee", "rating", "created_at")
    list_filter = ("rating",)
