from django.test import TestCase
from django.urls import reverse

from accounts.models import StudentUser
from notifications.models import ComplaintReport, Notification
from rides.models import RidePool, Vehicle


class NotificationsAndAdminTests(TestCase):
    def setUp(self):
        self.student = StudentUser.objects.create_user(
            username="student_a",
            email="a@imcc.edu.in",
            password="pass12345",
            first_name="Priya",
            last_name="Sharma",
            verification_status="pending",
        )
        self.staff = StudentUser.objects.create_user(
            username="admin_u",
            email="admin@ridesync.edu.in",
            password="pass12345",
            is_staff=True,
        )
        self.vehicle = Vehicle.objects.create(
            owner=self.student,
            make_model="Suzuki Access 125",
            plate_number="MH-14-AB-2290",
            license_number="MH14 20230011204",
            verification_status="pending",
        )

    def test_notifications_mark_read_and_admin_5_sections(self):
        Notification.objects.create(
            user=self.student,
            title="Test",
            message="Hello",
        )
        self.client.force_login(self.student)

        res = self.client.post(
            reverse("notifications:mark_read"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Notification.objects.filter(user=self.student, is_read=False).count(), 0)

        # Non-staff cannot access admin console
        guard = self.client.get(reverse("notifications:admin_console"))
        self.assertRedirects(guard, reverse("rides:dashboard"))

        # Submit report
        rep = self.client.post(
            reverse("notifications:submit_report"),
            {"category": "safety", "description": "Spare helmet strap was loose."},
        )
        self.assertEqual(rep.status_code, 302)
        self.assertEqual(ComplaintReport.objects.count(), 1)

        # Staff views student & vehicle in pending queues
        self.client.force_login(self.staff)
        students_before = self.client.get(
            reverse("notifications:admin_console"), {"section": "students", "tab": "pending"}
        )
        self.assertIn(self.student, students_before.context["pending_students"])

        vehicles_before = self.client.get(
            reverse("notifications:admin_console"), {"section": "vehicles", "tab": "pending"}
        )
        self.assertIn(self.vehicle, vehicles_before.context["pending_vehicles"])

        # Verify student -> leaves pending_students and moves to reviewed_students
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "verify_student",
                "student_id": self.student.id,
                "decision": "verified",
                "section": "students",
                "tab": "pending",
            },
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.verification_status, "verified")

        # Suspend & reactivate student
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "toggle_suspend",
                "student_id": self.student.id,
                "section": "students",
                "tab": "verified",
            },
        )
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_active)

        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "toggle_suspend",
                "student_id": self.student.id,
                "section": "students",
                "tab": "verified",
            },
        )
        self.student.refresh_from_db()
        self.assertTrue(self.student.is_active)

        # Approve vehicle -> leaves pending_vehicles and moves to reviewed_vehicles
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "verify_vehicle",
                "vehicle_id": self.vehicle.id,
                "decision": "verified",
                "section": "vehicles",
                "tab": "pending",
            },
        )
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.verification_status, "verified")

        # Resolve report -> leaves open_reports and moves to resolved_reports
        report = ComplaintReport.objects.first()
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "update_report",
                "report_id": report.id,
                "status": "resolved",
                "admin_notes": "Replaced spare helmet liner.",
                "section": "complaints",
                "tab": "pending",
            },
        )
        report.refresh_from_db()
        self.assertEqual(report.status, "resolved")

        students_after = self.client.get(
            reverse("notifications:admin_console"), {"section": "students", "tab": "pending"}
        )
        self.assertNotIn(self.student, students_after.context["pending_students"])
        self.assertIn(self.student, students_after.context["reviewed_students"])

        vehicles_after = self.client.get(
            reverse("notifications:admin_console"), {"section": "vehicles", "tab": "pending"}
        )
        self.assertNotIn(self.vehicle, vehicles_after.context["pending_vehicles"])
        self.assertIn(self.vehicle, vehicles_after.context["reviewed_vehicles"])

        complaints_after = self.client.get(
            reverse("notifications:admin_console"), {"section": "complaints", "tab": "pending"}
        )
        self.assertNotIn(report, complaints_after.context["open_reports"])
        self.assertIn(report, complaints_after.context["resolved_reports"])

        # Admin Ride Management pause
        from django.utils import timezone
        pool = RidePool.objects.create(
            host=self.student,
            vehicle=self.vehicle,
            origin="IMCC Kothrud",
            destination="FC Road",
            departure_time=timezone.now(),
        )
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "manage_ride",
                "pool_id": pool.id,
                "decision": "paused",
                "section": "rides",
            },
        )
        pool.refresh_from_db()
        self.assertEqual(pool.status, "paused")
