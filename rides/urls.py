from django.urls import path
from . import views

app_name = "rides"

urlpatterns = [
    path("", views.dashboard_view, name="home"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("explore/", views.explore_view, name="explore"),
    path("commutes/", views.commutes_view, name="commutes"),
    path("garage/", views.garage_view, name="garage"),
    path("pools/host-route/", views.host_route_view, name="host_route"),
    path("pools/<int:pool_id>/manage/", views.manage_host_pool_view, name="manage_pool"),
    path("pools/<int:pool_id>/join/", views.join_pool_view, name="join_pool"),
    path("bookings/<int:booking_id>/respond/", views.respond_pillion_request, name="respond_pillion"),
    path("bookings/<int:booking_id>/rider-location/", views.booking_rider_location_view, name="rider_location"),
    path("bookings/<int:booking_id>/cancel/", views.cancel_booking_view, name="cancel_booking"),
    path("bookings/<int:booking_id>/start/", views.start_booking_view, name="start_booking"),
    path("bookings/<int:booking_id>/complete/", views.complete_booking_view, name="complete_booking"),
    path("bookings/<int:booking_id>/feedback/", views.submit_feedback_view, name="submit_feedback"),
]
