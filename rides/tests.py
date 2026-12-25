import json
from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import StudentUser
from notifications.models import Notification
from rides.models import RideBooking, RideFeedback, RidePool, Vehicle
from wallet.models import WalletAccount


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

        # Dashboard renders cleanly
        dash_res = self.client.get(reverse("rides:dashboard"))
        self.assertEqual(dash_res.status_code, 200)
        self.assertContains(dash_res, "Rohan Kulkarni")

        # Join pool via JSON endpoint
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

        booking = RideBooking.objects.get(id=payload["booking_id"])

        # Complete ride & submit rating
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

    def test_host_route_and_pillion_response(self):
        self.client.force_login(self.host)
        route_res = self.client.post(
            reverse("rides:host_route"),
            data=json.dumps(
                {
                    "origin": "Kothrud",
                    "destination": "Wakad",
                    "available_seats": "2 seats",
                    "fare_per_seat": 40,
                    "gender_match": "no",
                }
            ),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(route_res.status_code, 200)
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.origin, "Kothrud")
        self.assertEqual(self.pool.available_seats, 2)

        booking = RideBooking.objects.create(
            pool=self.pool,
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
        booking.refresh_from_db()
        self.assertEqual(booking.status, "confirmed")

    def test_garage_vehicle_save(self):
        self.client.force_login(self.rider)
        res = self.client.post(
            reverse("rides:garage"),
            {
                "action": "save_vehicle",
                "make_model": "TVS iQube",
                "vehicle_type": "Electric Scooter (EV)",
                "plate_number": "MH-12-EV-7777",
                "license_number": "MH12 20240011223",
                "spare_helmet_verified": "on",
            },
        )
        self.assertRedirects(res, reverse("rides:garage"))
        v = Vehicle.objects.get(owner=self.rider)
        self.assertTrue(v.is_ev)
        self.assertEqual(v.plate_number, "MH-12-EV-7777")

    def test_all_pages_render_without_template_errors(self):
        self.rider.is_staff = True
        self.rider.save(update_fields=["is_staff"])

        login_res = self.client.get(reverse("accounts:login"))
        self.assertEqual(login_res.status_code, 200)
        self.assertContains(login_res, "RideSync")

        self.client.force_login(self.rider)
        for url in [
            reverse("rides:dashboard"),
            reverse("rides:dashboard") + "?role=owner",
            reverse("rides:explore"),
            reverse("rides:explore") + "?role=host",
            reverse("rides:commutes"),
            reverse("rides:garage"),
            reverse("wallet:wallet"),
            reverse("accounts:profile"),
            reverse("notifications:admin_console"),
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Failed rendering {url}")
            self.assertContains(res, "RideSync")
