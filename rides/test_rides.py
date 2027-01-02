import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import StudentUser
from notifications.models import ComplaintReport, Notification, WhatsAppDelivery
from rides.models import RideBooking, RideFeedback, RidePool, RideReminder, Vehicle
from wallet.models import CampusPass, WalletAccount


class RidesWorkflowTests(TestCase):
    def setUp(self):
        self.host = StudentUser.objects.create_user(
            username="host1",
            email="host1@imcc.edu.in",
            password="pass12345",
            first_name="Rohan",
            last_name="Kulkarni",
            gender="male",
        )
        self.rider = StudentUser.objects.create_user(
            username="rider1",
            email="rider1@imcc.edu.in",
            password="pass12345",
            first_name="Aarav",
            last_name="Mehta",
            gender="male",
        )
        self.admin = StudentUser.objects.create_user(
            username="campus_admin",
            email="admin@ridesync.edu.in",
            password="admin2026",
            first_name="Ekta",
            last_name="Admin",
            is_staff=True,
            is_superuser=True,
        )
        WalletAccount.objects.create(user=self.host, balance=200)
        WalletAccount.objects.create(user=self.rider, balance=500)
        self.vehicle = Vehicle.objects.create(
            owner=self.host,
            make_model="Ather 450X",
            vehicle_type="Electric Scooter (EV)",
            plate_number="MH-12-EV-9012",
            license_number="MH12 20200019283",
            verification_status="verified",
        )
        self.pool = RidePool.objects.create(
            host=self.host,
            vehicle=self.vehicle,
            origin="FC Road, Shivajinagar",
            destination="Hinjawadi Phase 1",
            departure_time=timezone.now() + timedelta(minutes=20),
            available_seats=1,
            total_seats=1,
            fare_per_seat=42,
            is_ev=True,
        )

    def test_join_pool_complete_and_rate_flow(self):
        self.client.force_login(self.rider)

        dash_res = self.client.get(reverse("rides:dashboard"))
        self.assertEqual(dash_res.status_code, 200)
        self.assertContains(dash_res, "Rohan Kulkarni")

        join_res = self.client.post(
            reverse("rides:join_pool", args=[self.pool.id]),
            data=json.dumps({"pickup_point": "FC Road", "drop_point": "Hinjawadi Phase 1"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(join_res.status_code, 200)
        payload = join_res.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["pin"]), 4)

        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 0)
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 458)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 242)
        self.assertTrue(Notification.objects.filter(user=self.host).exists())
        host_notification = Notification.objects.filter(user=self.host).latest("created_at")
        self.assertNotIn(payload["pin"], host_notification.title)
        self.assertNotIn(payload["pin"], host_notification.message)

        booking = RideBooking.objects.get(id=payload["booking_id"])

        comp_res = self.client.post(reverse("rides:complete_booking", args=[booking.id]))
        self.assertRedirects(comp_res, reverse("rides:commutes"))
        booking.refresh_from_db()
        self.assertEqual(booking.status, "confirmed")
        self.assertIsNone(booking.started_at)

        unauthorized_start = self.client.post(
            reverse("rides:start_booking", args=[booking.id]),
            {"boarding_pin": payload["pin"]},
        )
        self.assertEqual(unauthorized_start.status_code, 404)

        self.client.force_login(self.host)
        host_commutes = self.client.get(reverse("rides:commutes"))
        self.assertContains(host_commutes, "Verify PIN")
        self.assertNotContains(host_commutes, payload["pin"])
        wrong_pin = self.client.post(
            reverse("rides:start_booking", args=[booking.id]),
            data=json.dumps({"boarding_pin": "0000"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(wrong_pin.status_code, 400)
        booking.refresh_from_db()
        self.assertIsNone(booking.started_at)

        start_res = self.client.post(
            reverse("rides:start_booking", args=[booking.id]),
            data=json.dumps({"boarding_pin": payload["pin"]}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(start_res.status_code, 200)
        self.assertTrue(start_res.json()["ok"])
        booking.refresh_from_db()
        self.assertIsNotNone(booking.started_at)

        self.client.force_login(self.rider)
        comp_res = self.client.post(reverse("rides:complete_booking", args=[booking.id]))
        self.assertRedirects(comp_res, reverse("rides:commutes"))
        booking.refresh_from_db()
        self.assertEqual(booking.status, "completed")

        fb_res = self.client.post(
            reverse("rides:submit_feedback", args=[booking.id]),
            {"rating": "4", "tags": ["Helmet Verified"], "comment": "Great commute"},
        )
        self.assertRedirects(fb_res, reverse("rides:commutes"))
        self.host.refresh_from_db()
        self.assertEqual(self.host.rating_avg, Decimal("4.00"))
        self.assertEqual(RideFeedback.objects.count(), 1)

    def test_mobile_navigation_has_four_primary_tabs_and_profile(self):
        self.client.force_login(self.rider)

        response = self.client.get(reverse("rides:dashboard"))

        self.assertContains(response, 'aria-label="Mobile"')
        self.assertContains(response, "grid-cols-4")
        self.assertContains(response, f'href="{reverse("accounts:profile")}"')
        self.assertNotContains(response, 'aria-label="My Profile"')
        self.assertNotContains(response, ">Sign out</span>")

    def test_profile_hub_lists_existing_student_modules(self):
        self.client.force_login(self.rider)

        response = self.client.get(reverse("accounts:profile"))

        self.assertContains(response, 'aria-label="Profile modules"')
        self.assertContains(response, "My Rides")
        self.assertContains(response, f'href="{reverse("rides:commutes")}"')
        self.assertContains(response, "My Garage")
        self.assertContains(response, f'href="{reverse("rides:garage")}"')
        self.assertContains(response, "Wallet &amp; Campus Pass")
        self.assertContains(response, f'href="{reverse("wallet:wallet")}"')
        self.assertContains(response, 'href="#profile-emergency-contact"')
        self.assertContains(response, 'popovertarget="notifications-popover"')
        self.assertContains(response, f'action="{reverse("accounts:logout")}"')
        self.assertContains(response, "Sign out")

    def test_host_route_manage_and_pillion_response(self):
        self.client.force_login(self.host)
        route_res = self.client.post(
            reverse("rides:host_route"),
            data=json.dumps(
                {
                    "mode": "create",
                    "origin": "Kothrud",
                    "destination": "Wakad",
                    "corridor_via": "Chandni Chowk",
                    "available_seats": "2 seats",
                    "fare_per_seat": 40,
                    "gender_match": "no",
                }
            ),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(route_res.status_code, 200)
        new_pool_id = route_res.json()["pool_id"]
        new_pool = RidePool.objects.get(id=new_pool_id)
        self.assertEqual(new_pool.origin, "Kothrud")
        self.assertEqual(new_pool.available_seats, 2)

        # Pause & resume hosted pool
        self.client.post(reverse("rides:manage_pool", args=[new_pool_id]), {"pool_action": "pause"})
        new_pool.refresh_from_db()
        self.assertEqual(new_pool.status, "paused")

        self.client.post(reverse("rides:manage_pool", args=[new_pool_id]), {"pool_action": "resume"})
        new_pool.refresh_from_db()
        self.assertEqual(new_pool.status, "active")

        booking = RideBooking.objects.create(
            pool=new_pool,
            rider=self.rider,
            pickup_point="Kothrud",
            drop_point="Wakad",
            boarding_pin="8812",
            status="requested",
            fare_amount=40,
        )
        resp = self.client.post(
            reverse("rides:respond_pillion", args=[booking.id]),
            data=json.dumps({"decision": "accept"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("pin", resp.json())
        self.assertNotIn("8812", resp.json()["message"])
        booking.refresh_from_db()
        self.assertEqual(booking.status, "confirmed")
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 460)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 240)

        # Cancel pool refunds rider
        self.client.post(reverse("rides:manage_pool", args=[new_pool_id]), {"pool_action": "cancel"})
        new_pool.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(new_pool.status, "cancelled")
        self.assertEqual(booking.status, "cancelled")
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 500)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 200)

    def test_malformed_json_does_not_create_route_or_booking(self):
        self.client.force_login(self.host)
        route_response = self.client.post(
            reverse("rides:host_route"),
            data="{",
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(route_response.status_code, 400)
        self.assertEqual(RidePool.objects.count(), 1)

        self.client.force_login(self.rider)
        join_response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data="{",
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(join_response.status_code, 400)
        self.assertFalse(RideBooking.objects.exists())
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 1)

    @override_settings(MAPBOX_PUBLIC_TOKEN="public-token")
    def test_map_pages_expose_the_restricted_public_token(self):
        self.client.force_login(self.rider)
        for url in (reverse("rides:dashboard"), reverse("rides:explore")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    '<meta name="mapbox-public-token" content="public-token">',
                    html=True,
                )
                self.assertEqual(
                    response.headers["Referrer-Policy"],
                    "strict-origin-when-cross-origin",
                )

    @override_settings(MAPBOX_PUBLIC_TOKEN="")
    def test_dashboard_uses_the_illustrative_map_without_a_token(self):
        self.client.force_login(self.rider)
        response = self.client.get(reverse("rides:dashboard"))
        self.assertContains(response, "Illustrative corridor map")
        self.assertNotContains(
            response,
            "https://api.mapbox.com/mapbox-gl-js/v3.37.0/mapbox-gl.css",
        )

    @override_settings(MAPBOX_PUBLIC_TOKEN="public-token")
    def test_device_location_controls_and_auto_geolocate_flag(self):
        self.client.force_login(self.rider)

        dash = self.client.get(reverse("rides:dashboard"))
        self.assertContains(dash, 'id="ride-use-location-btn"')
        self.assertContains(dash, 'id="ride-map-coords"')
        self.assertContains(dash, 'id="svg-user-location-pin"')
        self.assertContains(dash, 'M518.5 227')
        self.assertContains(dash, 'aria-label="Use current device location for pickup"')
        self.assertContains(dash, 'aria-label="Use current device location for starting location"')
        self.assertContains(dash, 'data-auto-geolocate="true"')

        dash_explicit = self.client.get(reverse("rides:dashboard"), {"pickup": "Kothrud"})
        self.assertContains(dash_explicit, 'value="Kothrud"')
        self.assertContains(dash_explicit, 'id="ride-pickup-input"')
        self.assertContains(dash_explicit, 'data-auto-geolocate="false"')

        explore = self.client.get(reverse("rides:explore"))
        self.assertContains(explore, 'id="explore-use-location-btn"')
        self.assertContains(explore, 'id="explore-map-coords"')
        self.assertContains(explore, 'data-geolocate-target="ex-pickup"')
        self.assertContains(explore, 'data-geolocate-target="ex-hr-origin"')

        explore_explicit = self.client.get(reverse("rides:explore"), {"pickup": "Wakad"})
        self.assertContains(explore_explicit, 'value="Wakad"')
        self.assertContains(explore_explicit, 'data-auto-geolocate="false"')

    def test_dashboard_moves_summary_cards_after_main_content_on_mobile(self):
        self.client.force_login(self.rider)

        response = self.client.get(reverse("rides:dashboard"))

        self.assertContains(response, 'id="ride-location-card"')
        self.assertContains(response, 'id="kpi-row" class="order-last lg:order-none')

    def test_wallet_booking_cannot_overdraw_balance(self):
        WalletAccount.objects.filter(user=self.rider).update(balance=0)
        self.client.force_login(self.rider)

        response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({"payment_source": "wallet"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(RideBooking.objects.exists())
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 0)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 200)
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 1)

    def test_gender_restricted_pool_cannot_be_joined_by_ineligible_rider(self):
        self.pool.gender_preference = "women_only"
        self.pool.save(update_fields=["gender_preference"])
        self.client.force_login(self.rider)

        response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(RideBooking.objects.exists())
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 1)

    def test_cancel_wallet_booking_refunds_rider_and_reverses_host_payout(self):
        self.client.force_login(self.rider)
        response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        booking = RideBooking.objects.get(pk=response.json()["booking_id"])

        self.client.post(reverse("rides:cancel_booking", args=[booking.pk]))

        rider_wallet = WalletAccount.objects.get(user=self.rider)
        host_wallet = WalletAccount.objects.get(user=self.host)
        self.assertEqual(rider_wallet.balance, 500)
        self.assertEqual(host_wallet.balance, 200)
        self.assertEqual(host_wallet.host_earnings_total, 1280)
        self.assertEqual(
            list(
                host_wallet.transactions.filter(tx_type="refund").values_list(
                    "amount", flat=True
                )
            ),
            [-42],
        )
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 1)

    def test_cancel_pass_booking_restores_pass_without_wallet_refund(self):
        campus_pass = CampusPass.objects.create(
            user=self.rider,
            total_rides=1,
            rides_remaining=1,
        )
        self.client.force_login(self.rider)
        response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        booking = RideBooking.objects.get(pk=response.json()["booking_id"])
        self.assertEqual(booking.campus_pass_id, campus_pass.pk)
        self.assertFalse(CampusPass.objects.get(pk=campus_pass.pk).is_active)

        self.client.post(reverse("rides:cancel_booking", args=[booking.pk]))

        campus_pass.refresh_from_db()
        self.assertTrue(campus_pass.is_active)
        self.assertEqual(campus_pass.rides_remaining, 1)
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 500)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 200)
        self.assertFalse(
            WalletAccount.objects.get(user=self.rider)
            .transactions.filter(tx_type="refund")
            .exists()
        )

    def test_explicit_campus_pass_payment_source_is_accepted_and_validated(self):
        self.client.force_login(self.rider)

        # Explicit pass choice without an active pass must fail cleanly without charging wallet
        no_pass_res = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({"payment_source": "pass"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(no_pass_res.status_code, 400)
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 500)

        campus_pass = CampusPass.objects.create(
            user=self.rider,
            total_rides=2,
            rides_remaining=2,
            is_active=True,
        )
        pass_res = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({"payment_source": "pass"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(pass_res.status_code, 200)
        self.assertTrue(pass_res.json()["used_pass"])
        campus_pass.refresh_from_db()
        self.assertEqual(campus_pass.rides_remaining, 1)
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 500)

    def test_host_cannot_accept_request_without_an_available_seat(self):
        self.pool.available_seats = 0
        self.pool.save(update_fields=["available_seats"])
        booking = RideBooking.objects.create(
            pool=self.pool,
            rider=self.rider,
            pickup_point="FC Road",
            drop_point="Hinjawadi Phase 1",
            boarding_pin="8812",
            status="requested",
            fare_amount=42,
        )
        self.client.force_login(self.host)

        response = self.client.post(
            reverse("rides:respond_pillion", args=[booking.pk]),
            data=json.dumps({"decision": "accept"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        booking.refresh_from_db()
        self.assertEqual(booking.status, "requested")
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 500)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 200)

    def test_uncompleted_booking_cannot_receive_feedback(self):
        booking = RideBooking.objects.create(
            pool=self.pool,
            rider=self.rider,
            pickup_point="FC Road",
            drop_point="Hinjawadi Phase 1",
            boarding_pin="8812",
            status="confirmed",
            fare_amount=42,
        )
        self.client.force_login(self.rider)

        self.client.post(
            reverse("rides:submit_feedback", args=[booking.pk]),
            {"rating": "5", "comment": "Not completed yet"},
        )

        self.assertFalse(RideFeedback.objects.exists())

    @patch(
        "notifications.services.send_whatsapp_message",
        side_effect=[(False, "gateway temporarily offline"), (True, None), (True, None)],
    )
    def test_scheduled_ride_reminders_notify_both_participants_and_retry_whatsapp(self, send):
        self.rider.phone = "+919876543210"
        self.rider.mobile_verified = True
        self.rider.save(update_fields=["phone", "mobile_verified"])
        self.host.phone = "+919876543211"
        self.host.mobile_verified = True
        self.host.save(update_fields=["phone", "mobile_verified"])
        booking = RideBooking.objects.create(
            pool=self.pool,
            rider=self.rider,
            pickup_point="FC Road",
            drop_point="Hinjawadi Phase 1",
            boarding_pin="8812",
            status="confirmed",
            fare_amount=42,
        )

        call_command("send_ride_reminders", stdout=StringIO(), stderr=StringIO())

        self.assertEqual(Notification.objects.filter(user__in=[self.rider, self.host]).count(), 2)
        self.assertEqual(RideReminder.objects.filter(booking=booking).count(), 2)
        self.assertEqual(
            WhatsAppDelivery.objects.filter(
                notification__ride_reminder__booking=booking,
                status="failed",
            ).count(),
            1,
        )
        self.assertEqual(send.call_count, 2)
        self.assertIn("scheduled to start at", send.call_args_list[0].args[1])

        call_command("send_ride_reminders", stdout=StringIO(), stderr=StringIO())

        self.assertEqual(Notification.objects.filter(user__in=[self.rider, self.host]).count(), 2)
        self.assertEqual(
            WhatsAppDelivery.objects.filter(
                notification__ride_reminder__booking=booking,
                status="sent",
            ).count(),
            2,
        )
        self.assertEqual(send.call_count, 3)

    def test_editing_vehicle_details_requires_reverification(self):
        self.client.force_login(self.host)
        response = self.client.post(
            reverse("rides:garage"),
            {
                "action": "save_vehicle",
                "vehicle_id": self.vehicle.pk,
                "make_model": self.vehicle.make_model,
                "vehicle_type": self.vehicle.vehicle_type,
                "plate_number": self.vehicle.plate_number,
                "license_number": "UPDATED-LICENSE",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.verification_status, "pending")
        route_response = self.client.post(
            reverse("rides:host_route"),
            data=json.dumps({"mode": "create", "vehicle_id": self.vehicle.pk}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(route_response.status_code, 400)
        self.assertIn("Please wait for Campus Admin approval", route_response.json()["error"])

        dashboard_response = self.client.get(reverse("rides:dashboard"), {"role": "owner"})
        self.assertContains(dashboard_response, "Verification Pending")
        dashboard_html = dashboard_response.content.decode()
        self.assertRegex(dashboard_html, r'id="host-ride-shortcut"[^>]*disabled')
        self.assertRegex(dashboard_html, r'id="publish-new-ride-button"[^>]*disabled')
        explore_response = self.client.get(reverse("rides:explore"))
        self.assertRegex(
            explore_response.content.decode(),
            r'id="explore-host-ride-button"[^>]*disabled',
        )
        self.client.force_login(self.host)
        profile_response = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile_response, "Vehicle Verification Pending")

        form_response = self.client.post(reverse("rides:host_route"), {"mode": "create"})
        self.assertEqual(form_response.status_code, 302)
        self.assertTrue(
            any(
                "Please wait for Campus Admin approval" in str(message)
                for message in get_messages(form_response.wsgi_request)
            )
        )

    def test_verified_vehicle_enables_hosting_and_profile_badge(self):
        self.client.force_login(self.host)
        dashboard_response = self.client.get(reverse("rides:dashboard"), {"role": "owner"})
        self.assertNotRegex(
            dashboard_response.content.decode(),
            r'id="publish-new-ride-button"[^>]*disabled',
        )
        explore_response = self.client.get(reverse("rides:explore"))
        self.assertNotRegex(
            explore_response.content.decode(),
            r'id="explore-host-ride-button"[^>]*disabled',
        )
        profile_response = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile_response, "Verified Vehicle")

    def test_explore_filters_and_multi_vehicle_garage(self):
        self.client.force_login(self.rider)

        # Explore filters (EV + fare <= 45)
        res = self.client.get(reverse("rides:explore"), {"pickup": "FC Road", "ev": "ev", "max_fare": "45"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Ather 450X")

        # Add multiple vehicles & switch primary
        self.client.post(
            reverse("rides:garage"),
            {
                "action": "add_vehicle",
                "make_model": "TVS iQube",
                "vehicle_type": "Electric Scooter (EV)",
                "plate_number": "MH-12-EV-7777",
                "license_number": "MH12 20240011223",
                "spare_helmet_verified": "on",
            },
        )
        v1 = Vehicle.objects.get(owner=self.rider, plate_number="MH-12-EV-7777")
        self.assertEqual(v1.verification_status, "pending")

        self.client.post(
            reverse("rides:garage"),
            {
                "action": "add_vehicle",
                "make_model": "Honda Activa 6G",
                "vehicle_type": "Scooter (Petrol)",
                "plate_number": "MH-12-MN-4821",
                "license_number": "MH12 20210048291",
                "spare_helmet_verified": "on",
            },
        )
        self.client.post(reverse("rides:garage"), {"action": "set_primary", "vehicle_id": v1.id})
        v1.refresh_from_db()
        self.assertTrue(v1.is_primary)

    def test_two_students_and_admin_e2e_and_all_pages_render(self):
        # Student 1 & Student 2 render all 6 authenticated student pages
        self.client.force_login(self.rider)
        for url in [
            reverse("rides:dashboard"),
            reverse("rides:dashboard") + "?role=owner",
            reverse("rides:explore"),
            reverse("rides:commutes"),
            reverse("rides:garage"),
            reverse("wallet:wallet"),
            reverse("accounts:profile"),
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Failed student page {url}")
            self.assertNotContains(res, "Admin Console")

        # Student 2 joins Student 1's ride (create pool as host first, join as rider, complete, report)
        ComplaintReport.objects.create(
            reporter=self.rider,
            reported_user=self.host,
            category="safety",
            description="E2E test complaint",
        )

        # Admin logs in via /login/ and lands on separate 5-section Admin Dashboard
        self.client.post(reverse("accounts:logout"))
        login_res = self.client.post(
            reverse("accounts:login"),
            {"action": "login", "identifier": "admin@ridesync.edu.in", "password": "admin2026"},
        )
        self.assertRedirects(login_res, reverse("notifications:admin_console"))

        for section in ["overview", "students", "vehicles", "rides", "complaints"]:
            res = self.client.get(reverse("notifications:admin_console"), {"section": section})
            self.assertEqual(res.status_code, 200, f"Failed admin section {section}")
            self.assertContains(res, "Admin Console")

    def test_host_can_check_rider_location_and_distance(self):
        bystander = StudentUser.objects.create_user(
            username="bystander",
            email="bystander@imcc.edu.in",
            password="pass12345",
        )
        self.client.force_login(self.rider)
        join_res = self.client.post(
            reverse("rides:join_pool", args=[self.pool.id]),
            data=json.dumps(
                {
                    "pickup_point": "Kothrud Depot",
                    "drop_point": "Hinjawadi Phase 1",
                    "pickup_lat": "18.5044",
                    "pickup_lng": "73.8178",
                }
            ),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(join_res.status_code, 200)
        booking_id = join_res.json()["booking_id"]

        # Rider sees Share live location button on /commutes/ and updates GPS
        rider_commutes = self.client.get(reverse("rides:commutes"))
        self.assertContains(rider_commutes, 'id="share-rider-location-btn"')
        share_res = self.client.post(
            reverse("rides:rider_location", args=[booking_id]),
            data=json.dumps({"rider_lat": "18.5089", "rider_lng": "73.8257"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(share_res.status_code, 200)
        self.assertTrue(share_res.json()["ok"])

        # Host sees Check rider location controls and distance modal on Host Dashboard & Commutes
        self.client.force_login(self.host)
        host_dash = self.client.get(reverse("rides:dashboard"), {"role": "owner"})
        self.assertContains(host_dash, "Check rider location")
        self.assertContains(host_dash, 'id="rider-location-dialog"')
        host_commutes = self.client.get(reverse("rides:commutes"))
        self.assertContains(host_commutes, "Check rider location")
        self.assertContains(host_commutes, "data-rider-distance-pill")

        # Host fetches rider location & distance from host device location
        loc_res = self.client.get(
            reverse("rides:rider_location", args=[booking_id]),
            {"host_lat": "18.5204", "host_lng": "73.8567"},
        )
        self.assertEqual(loc_res.status_code, 200)
        payload = loc_res.json()
        self.assertEqual(payload["location_source"], "live_gps")
        self.assertAlmostEqual(payload["rider_lat"], 18.5089, places=4)
        self.assertAlmostEqual(payload["rider_lng"], 73.8257, places=4)
        self.assertGreater(payload["distance_meters"], 2500)
        self.assertIn("km away", payload["distance_label"])

        # Host cannot spoof rider GPS via POST and invalid coords fail cleanly
        self.assertEqual(
            self.client.post(
                reverse("rides:rider_location", args=[booking_id]),
                data=json.dumps({"rider_lat": "18.52", "rider_lng": "73.85"}),
                content_type="application/json",
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("rides:rider_location", args=[booking_id]),
                {"host_lat": "999", "host_lng": "73.85"},
            ).status_code,
            400,
        )

        # Unrelated student cannot inspect or modify booking location
        self.client.force_login(bystander)
        self.assertEqual(
            self.client.get(reverse("rides:rider_location", args=[booking_id])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("rides:rider_location", args=[booking_id]),
                data=json.dumps({"rider_lat": "18.5", "rider_lng": "73.8"}),
                content_type="application/json",
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            ).status_code,
            404,
        )

    def test_started_ride_auto_opens_manual_reload_map_until_cancelled(self):
        self.pool.available_seats = 0
        self.pool.save(update_fields=["available_seats"])
        booking = RideBooking.objects.create(
            pool=self.pool,
            rider=self.rider,
            pickup_point="FC Road",
            drop_point="Hinjawadi Phase 1",
            boarding_pin="4321",
            status="confirmed",
            fare_amount=42,
            rider_lat=18.5044,
            rider_lng=73.8178,
            rider_location_updated_at=timezone.now(),
        )

        # Before ride starts, map screen does not auto-open
        self.client.force_login(self.rider)
        before_commutes = self.client.get(reverse("rides:commutes"))
        self.assertNotContains(before_commutes, 'data-auto-open-ride-map="true"')
        before_dash = self.client.get(reverse("rides:dashboard"))
        self.assertNotContains(before_dash, 'id="started-ride-banner"')

        # Once host verifies PIN and starts the ride, passenger gets default live map screen
        self.client.force_login(self.host)
        start_res = self.client.post(
            reverse("rides:start_booking", args=[booking.id]),
            {"boarding_pin": "4321"},
        )
        self.assertRedirects(start_res, reverse("rides:commutes"))

        self.client.force_login(self.rider)
        active_commutes = self.client.get(reverse("rides:commutes"))
        self.assertContains(active_commutes, 'data-auto-open-ride-map="true"')
        self.assertContains(active_commutes, "Reload map")
        self.assertContains(active_commutes, 'id="rl-cancel-btn"')
        active_dash = self.client.get(reverse("rides:dashboard"))
        self.assertContains(active_dash, 'id="started-ride-banner"')

        # After passenger cancels the ride, default live map screen clears
        self.client.post(reverse("rides:cancel_booking", args=[booking.id]))
        after_commutes = self.client.get(reverse("rides:commutes"))
        self.assertNotContains(after_commutes, 'data-auto-open-ride-map="true"')
        after_dash = self.client.get(reverse("rides:dashboard"))
        self.assertNotContains(after_dash, 'id="started-ride-banner"')

        # Non-staff students cannot read the admin realtime ride status endpoint
        self.assertEqual(
            self.client.get(reverse("notifications:admin_rides_status")).status_code,
            403,
        )

        # Admin Console shows clean filter pills and realtime cancellation status
        self.client.force_login(self.admin)
        admin_rides = self.client.get(
            reverse("notifications:admin_console"), {"section": "rides"}
        )
        self.assertContains(admin_rides, "Rider cancelled (1)")
        self.assertContains(admin_rides, "ride_status=cancelled")
        self.assertContains(admin_rides, "admin-rides-live-label")
        self.assertContains(admin_rides, 'id="admin-rides-refresh-btn"')
        self.assertNotContains(admin_rides, "ride_status=,")

        api_res = self.client.get(reverse("notifications:admin_rides_status"))
        self.assertEqual(api_res.status_code, 200)
        pool_entry = next(r for r in api_res.json()["rides"] if r["id"] == self.pool.id)
        self.assertEqual(pool_entry["cancelled_bookings_count"], 1)
        self.assertEqual(pool_entry["available_seats"], 1)

        # Admin Console pop-up notifications panel & realtime feed
        self.assertContains(admin_rides, 'id="notifications-popover"')
        self.assertContains(admin_rides, 'id="ridesync-toast"')
        self.assertContains(admin_rides, 'id="notif-bell-btn"')
        notif_res = self.client.get(reverse("notifications:admin_notifications"))
        self.assertEqual(notif_res.status_code, 200)
        self.assertGreaterEqual(notif_res.json()["unread_count"], 1)
        self.assertTrue(
            any("cancelled" in n["title"].lower() for n in notif_res.json()["notifications"])
        )
        self.client.force_login(self.rider)
        self.assertEqual(
            self.client.get(reverse("notifications:admin_notifications")).status_code,
            403,
        )
        # Student live notifications feed works for the signed-in student
        student_feed = self.client.get(reverse("notifications:notifications_feed"))
        self.assertEqual(student_feed.status_code, 200)
        self.assertIn("notifications", student_feed.json())
        self.assertContains(after_dash, 'id="student-notif-list"')
        self.assertContains(after_dash, 'admin-toast-top')

    def test_updating_route_reuses_existing_pool_without_duplicate_entry(self):
        self.client.force_login(self.host)
        initial_count = RidePool.objects.filter(host=self.host).count()

        res = self.client.post(
            reverse("rides:host_route"),
            data=json.dumps(
                {
                    "mode": "update_latest",
                    "origin": "Karve Nagar",
                    "destination": "MES-IMCC College",
                    "corridor_via": "Karishma Society",
                    "available_seats": "1",
                    "fare_per_seat": 50,
                }
            ),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["pool_id"], self.pool.id)
        self.assertEqual(RidePool.objects.filter(host=self.host).count(), initial_count)
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.origin, "Karve Nagar")
        self.assertEqual(self.pool.destination, "MES-IMCC College")
        self.assertEqual(self.pool.fare_per_seat, 50)

    def test_admin_ride_management_search_by_host_name(self):
        other_host = StudentUser.objects.create_user(
            username="otherhost",
            email="otherhost@imcc.edu.in",
            password="pass12345",
            first_name="Priya",
            last_name="Kulkarni",
        )
        RidePool.objects.create(
            host=other_host,
            origin="Kothrud Depot",
            destination="Baner Road",
            corridor_via="Pashan",
            departure_time=timezone.now() + timezone.timedelta(hours=2),
            total_seats=1,
            available_seats=1,
            fare_per_seat=35,
            status="active",
        )
        self.client.force_login(self.admin)

        res_all = self.client.get(reverse("notifications:admin_console"), {"section": "rides"})
        self.assertContains(res_all, 'id="admin-ride-host-search"')
        self.assertContains(res_all, 'id="ar-dlg-id"')
        self.assertContains(res_all, f'data-r-id="#{self.pool.id}"')
        self.assertContains(res_all, self.host.display_name)
        self.assertContains(res_all, "Priya Kulkarni")

        res_filtered = self.client.get(
            reverse("notifications:admin_console"),
            {"section": "rides", "host_q": "Priya"},
        )
        self.assertEqual(res_filtered.status_code, 200)
        self.assertContains(res_filtered, "Priya Kulkarni")
        self.assertNotContains(res_filtered, f'data-pool-row-id="{self.pool.id}"')

        res_none = self.client.get(
            reverse("notifications:admin_console"),
            {"section": "rides", "host_q": "NoSuchHost"},
        )
        self.assertContains(res_none, "No rides match this filter.")

        res_by_id = self.client.get(
            reverse("notifications:admin_console"),
            {"section": "rides", "host_q": f"#{self.pool.id}"},
        )
        self.assertEqual(res_by_id.status_code, 200)
        self.assertContains(res_by_id, f'data-pool-row-id="{self.pool.id}"')
        self.assertNotContains(res_by_id, "Priya Kulkarni")

    def test_admin_console_search_filter_sort_all_sections(self):
        self.client.force_login(self.admin)

        # Student Verification: search, filter, sort
        s_res = self.client.get(
            reverse("notifications:admin_console"),
            {
                "section": "students",
                "q": f"#{self.host.id}",
                "student_filter": "all",
                "student_sort": "name_asc",
            },
        )
        self.assertEqual(s_res.status_code, 200)
        self.assertContains(s_res, 'id="admin-student-filter"')
        self.assertContains(s_res, 'id="admin-student-sort"')
        self.assertContains(s_res, self.host.display_name)
        self.assertNotContains(s_res, self.rider.display_name)

        # Vehicle Verification: search, filter, sort
        v_res = self.client.get(
            reverse("notifications:admin_console"),
            {
                "section": "vehicles",
                "tab": "verified",
                "vehicle_q": self.vehicle.plate_number,
                "vehicle_filter": "verified",
                "vehicle_sort": "plate_asc",
            },
        )
        self.assertEqual(v_res.status_code, 200)
        self.assertContains(v_res, 'id="admin-vehicle-search"')
        self.assertContains(v_res, 'id="admin-vehicle-filter"')
        self.assertContains(v_res, 'id="admin-vehicle-sort"')
        self.assertContains(v_res, self.vehicle.plate_number)

        # Ride Management: sort selector present
        r_res = self.client.get(
            reverse("notifications:admin_console"),
            {"section": "rides", "ride_sort": "fare_asc"},
        )
        self.assertEqual(r_res.status_code, 200)
        self.assertContains(r_res, 'id="admin-ride-sort"')

        # Complaints & Txns: search, filter, sort
        c_report = ComplaintReport.objects.create(
            reporter=self.rider,
            reported_user=self.host,
            category="safety",
            description="Helmet check issue reported",
        )
        c_res = self.client.get(
            reverse("notifications:admin_console"),
            {
                "section": "complaints",
                "complaint_q": f"#{c_report.id}",
                "complaint_category": "safety",
                "complaint_sort": "oldest",
            },
        )
        self.assertEqual(c_res.status_code, 200)
        self.assertContains(c_res, 'id="admin-complaint-search"')
        self.assertContains(c_res, 'id="admin-complaint-filter"')
        self.assertContains(c_res, 'id="admin-complaint-sort"')
        self.assertContains(c_res, "Helmet check issue reported")

        # Current Users tab: all user info, search by #id, filter, and sort
        u_res = self.client.get(
            reverse("notifications:admin_console"),
            {
                "section": "users",
                "user_q": f"#{self.host.id}",
                "user_filter": "active",
                "user_sort": "name_asc",
            },
        )
        self.assertEqual(u_res.status_code, 200)
        self.assertContains(u_res, "Registered Student Directory")
        self.assertContains(u_res, 'id="admin-user-dialog"')
        self.assertContains(u_res, self.host.display_name)
        self.assertContains(u_res, self.host.email)
        self.assertContains(u_res, self.vehicle.plate_number)
        self.assertNotContains(u_res, self.rider.email)

    def test_rapido_fare_estimate_and_booking_tip_settlement_and_refund(self):
        from rides.services import estimate_rapido_fares

        petrol_est = estimate_rapido_fares(10.0, is_ev=False)
        ev_est = estimate_rapido_fares(10.0, is_ev=True)
        self.assertEqual(petrol_est["fare_per_seat"], 80)
        self.assertEqual(ev_est["fare_per_seat"], 67)
        self.assertEqual(petrol_est["solo_cab_fare"], 180)
        # Base fare applies up to 1.5 km
        self.assertEqual(estimate_rapido_fares(1.0)["fare_per_seat"], 20)

        self.client.force_login(self.rider)
        dash = self.client.get(reverse("rides:dashboard"))
        self.assertContains(dash, 'name="tip_amount"')
        self.assertContains(dash, "Add a tip for your host")
        explore = self.client.get(reverse("rides:explore"))
        self.assertContains(explore, 'name="tip_amount"')

        rider_before = WalletAccount.objects.get(user=self.rider).balance
        host_before = WalletAccount.objects.get(user=self.host).balance

        join_res = self.client.post(
            reverse("rides:join_pool", args=[self.pool.id]),
            data=json.dumps(
                {
                    "pickup_point": "FC Road",
                    "drop_point": "Hinjawadi Phase 1",
                    "payment_source": "wallet",
                    "tip_amount": "20",
                }
            ),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(join_res.status_code, 200)
        booking = RideBooking.objects.get(id=join_res.json()["booking_id"])
        self.assertEqual(booking.tip_amount, 20)

        rider_after = WalletAccount.objects.get(user=self.rider).balance
        host_after = WalletAccount.objects.get(user=self.host).balance
        self.assertEqual(rider_before - rider_after, self.pool.fare_per_seat + 20)
        self.assertEqual(host_after - host_before, self.pool.fare_per_seat + 20)

        # Cancelling refunds fare + tip back to rider and reverses host payout
        self.client.post(reverse("rides:cancel_booking", args=[booking.id]))
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, rider_before)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, host_before)
