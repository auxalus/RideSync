from django.test import TestCase
from django.urls import reverse

from accounts.models import StudentUser
from notifications.models import ComplaintReport, Notification


class NotificationsAndAdminTests(TestCase):
    def setUp(self):
        self.student = StudentUser.objects.create_user(
            username="student_a",
            email="a@imcc.edu.in",
            password="pass12345",
            verification_status="pending",
        )
        self.staff = StudentUser.objects.create_user(
            username="admin_u",
            email="admin@imcc.edu.in",
            password="pass12345",
            is_staff=True,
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

        # Staff verifies student and updates report
        self.client.force_login(self.staff)
        admin_page = self.client.get(reverse("notifications:admin_console"))
        self.assertEqual(admin_page.status_code, 200)

        self.client.post(
            reverse("notifications:admin_console"),
            {"action": "verify_student", "student_id": self.student.id, "decision": "verified"},
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.verification_status, "verified")

        report = ComplaintReport.objects.first()
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "update_report",
                "report_id": report.id,
                "status": "resolved",
                "admin_notes": "Replaced spare helmet liner.",
            },
        )
        report.refresh_from_db()
        self.assertEqual(report.status, "resolved")
