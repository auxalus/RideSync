from django.test import TestCase
from django.urls import reverse

from accounts.models import StudentUser
from notifications.models import ComplaintReport, Notification
from rides.models import Vehicle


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
            email="admin@imcc.edu.in",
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

    def test_notifications_mark_read_and_report_submission(self):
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

        # Staff sees student & vehicle in pending queue before verification
        self.client.force_login(self.staff)
        admin_pending_before = self.client.get(reverse("notifications:admin_console"))
        self.assertEqual(admin_pending_before.status_code, 200)
        self.assertIn(self.student, admin_pending_before.context["pending_students"])
        self.assertIn(self.vehicle, admin_pending_before.context["pending_vehicles"])

        # Verify student -> leaves pending_students and moves to reviewed_students
        self.client.post(
            reverse("notifications:admin_console"),
            {"action": "verify_student", "student_id": self.student.id, "decision": "verified", "tab": "pending"},
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.verification_status, "verified")

        # Approve vehicle -> leaves pending_vehicles and moves to reviewed_vehicles
        self.client.post(
            reverse("notifications:admin_console"),
            {"action": "verify_vehicle", "vehicle_id": self.vehicle.id, "decision": "verified", "tab": "pending"},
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
                "tab": "pending",
            },
        )
        report.refresh_from_db()
        self.assertEqual(report.status, "resolved")

        admin_after = self.client.get(reverse("notifications:admin_console"))
        self.assertNotIn(self.student, admin_after.context["pending_students"])
        self.assertIn(self.student, admin_after.context["reviewed_students"])
        self.assertNotIn(self.vehicle, admin_after.context["pending_vehicles"])
        self.assertIn(self.vehicle, admin_after.context["reviewed_vehicles"])
        self.assertNotIn(report, admin_after.context["open_reports"])
        self.assertIn(report, admin_after.context["resolved_reports"])
