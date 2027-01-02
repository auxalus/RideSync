from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import StudentUser
from notifications.email_delivery import decrypt_app_password
from notifications.models import (
    ComplaintReport,
    GmailSMTPConfiguration,
    Notification,
    WhatsAppDelivery,
    WhatsAppGatewayConfiguration,
)
from notifications.services import dispatch_pending_whatsapp_notifications
from rides.models import RideBooking, RidePool, Vehicle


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
        self.superadmin = StudentUser.objects.create_superuser(
            username="superadmin_u",
            email="superadmin.u@ridesync.edu.in",
            password="SuperSecurePassword!99",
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

    def test_report_requires_booking_participant_and_valid_category(self):
        participant = StudentUser.objects.create_user(
            username="ride_participant",
            email="participant@imcc.edu.in",
            password="pass12345",
        )
        attacker = StudentUser.objects.create_user(
            username="unrelated_student",
            email="unrelated@imcc.edu.in",
            password="pass12345",
        )
        pool = RidePool.objects.create(
            host=self.student,
            origin="IMCC Kothrud",
            destination="FC Road",
            departure_time=timezone.now() + timedelta(days=1),
        )
        booking = RideBooking.objects.create(
            pool=pool,
            rider=participant,
            pickup_point="IMCC Kothrud",
            drop_point="FC Road",
            boarding_pin="1234",
            fare_amount=35,
        )
        self.client.force_login(attacker)

        unrelated_report = self.client.post(
            reverse("notifications:submit_report"),
            {
                "booking_id": booking.pk,
                "category": "safety",
                "description": "Unrelated booking report.",
            },
        )
        invalid_category = self.client.post(
            reverse("notifications:submit_report"),
            {"category": "arbitrary", "description": "Invalid category."},
            HTTP_REFERER="https://attacker.example",
        )

        self.assertEqual(unrelated_report.status_code, 302)
        self.assertEqual(invalid_category.status_code, 302)
        self.assertEqual(invalid_category["Location"], reverse("rides:commutes"))
        self.assertFalse(ComplaintReport.objects.exists())

    @patch("notifications.services.send_whatsapp_message", return_value=(True, None))
    def test_admin_verification_decisions_send_separate_whatsapp_messages(self, send):
        self.student.phone = "+919876543210"
        self.student.mobile_verified = True
        self.student.save(update_fields=["phone", "mobile_verified"])
        self.client.force_login(self.staff)

        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "verify_student",
                "student_id": self.student.pk,
                "decision": "verified",
                "section": "students",
            },
        )
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "verify_vehicle",
                "vehicle_id": self.vehicle.pk,
                "decision": "rejected",
                "rejection_reason": "Upload a clearer registration document.",
                "section": "vehicles",
            },
        )

        deliveries = WhatsAppDelivery.objects.filter(
            notification__user=self.student
        ).order_by("pk")
        self.assertEqual(deliveries.count(), 2)
        self.assertEqual(dispatch_pending_whatsapp_notifications(), {"sent": 2, "failed": 0})

        self.assertEqual(send.call_count, 2)
        messages = [call.args[1] for call in send.call_args_list]
        self.assertIn("Student ID verified", messages[0])
        self.assertIn("Verified Student", messages[0])
        self.assertIn("Vehicle MH-14-AB-2290 rejected", messages[1])
        self.assertIn("Upload a clearer registration document.", messages[1])
        self.assertEqual(
            WhatsAppDelivery.objects.filter(
                notification__user=self.student,
                status="sent",
            ).count(),
            2,
        )

    @patch("notifications.views.send_email", return_value=(1, "smtp"))
    @patch(
        "notifications.views.get_gateway_status",
        return_value={
            "reachable": True,
            "status": "qr_ready",
            "qr_data_url": "data:image/png;base64,FAKEQR",
            "connected_phone": None,
            "connected_name": None,
            "last_error": None,
        },
    )
    def test_superadmin_can_save_encrypted_gmail_settings_and_send_test(
        self, _mock_gateway, mock_send_email
    ):
        superadmin_url = reverse("notifications:superadmin")

        # Regular Campus Admin (is_staff) cannot save SMTP via admin_console or access /superadmin/
        self.client.force_login(self.staff)
        self.assertRedirects(
            self.client.get(superadmin_url),
            reverse("notifications:admin_console"),
        )
        self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "save_email_smtp",
                "section": "email",
                "sender_email": "blocked@gmail.com",
                "app_password": "abcd efgh ijkl mnop",
                "smtp_enabled": "on",
            },
        )
        self.assertFalse(GmailSMTPConfiguration.objects.exists())

        # Superadmin manages both WhatsApp Config & SMTP Config windows at /superadmin/
        self.client.force_login(self.superadmin)
        page = self.client.get(superadmin_url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "WhatsApp Config (Baileys QR)")
        self.assertContains(page, "SMTP Config (Email OTP)")
        self.assertContains(page, "Add / Configure WhatsApp Gateway")

        app_password = "abcd efgh ijkl mnop"
        saved = self.client.post(
            superadmin_url,
            {
                "action": "save_email_smtp",
                "sender_email": "ridesync.sender@gmail.com",
                "app_password": app_password,
                "smtp_enabled": "on",
            },
        )
        self.assertRedirects(saved, superadmin_url)

        config = GmailSMTPConfiguration.objects.get(pk=1)
        self.assertTrue(config.is_enabled)
        self.assertNotIn(app_password, config.encrypted_app_password)
        self.assertEqual(
            decrypt_app_password(config.encrypted_app_password),
            "abcdefghijklmnop",
        )

        page = self.client.get(superadmin_url)
        self.assertContains(page, "Saved securely")
        self.assertNotContains(page, app_password)

        tested = self.client.post(
            superadmin_url,
            {
                "action": "test_email_smtp",
                "test_recipient": "ridesync.sender@gmail.com",
            },
            follow=True,
        )
        self.assertEqual(tested.status_code, 200)
        self.assertEqual(mock_send_email.call_count, 1)
        self.assertEqual(mock_send_email.call_args.args[0], "RideSync SMTP Test Check")
        self.assertIn("Sample test OTP:", mock_send_email.call_args.args[1])
        self.assertEqual(mock_send_email.call_args.args[2], "ridesync.sender@gmail.com")
        self.assertContains(tested, 'id="smtp-check-result"')
        self.assertContains(tested, "PASS (EMAIL)")

    @patch(
        "notifications.views.check_smtp_connection",
        return_value=(True, "SMTP TLS login succeeded on smtp.gmail.com:587 as ridesync.sender@gmail.com."),
    )
    @patch(
        "notifications.views.send_whatsapp_otp_detailed",
        return_value=(True, "whatsapp", None, {"jid": "919845021890@s.whatsapp.net", "message_id": "MSG123"}),
    )
    @patch(
        "notifications.views.get_gateway_status",
        return_value={
            "reachable": True,
            "status": "connected",
            "qr_data_url": None,
            "connected_phone": "919845021890",
            "connected_name": "RideSync WhatsApp",
            "last_error": None,
        },
    )
    def test_superadmin_test_message_checking_panels(
        self, _mock_gw, mock_wa_test, mock_smtp_check
    ):
        superadmin_url = reverse("notifications:superadmin")
        self.client.force_login(self.superadmin)

        wa_res = self.client.post(
            superadmin_url,
            {"action": "test_whatsapp_otp", "test_phone": "+91 98450 21890"},
            follow=True,
        )
        self.assertEqual(wa_res.status_code, 200)
        self.assertEqual(mock_wa_test.call_count, 1)
        self.assertContains(wa_res, 'id="wa-check-result"')
        self.assertContains(wa_res, "919845021890@s.whatsapp.net")
        self.assertContains(wa_res, "id:MSG123")

        smtp_res = self.client.post(
            superadmin_url,
            {"action": "check_smtp_connection"},
            follow=True,
        )
        self.assertEqual(smtp_res.status_code, 200)
        mock_smtp_check.assert_called_once_with()
        self.assertContains(smtp_res, 'id="smtp-check-result"')
        self.assertContains(smtp_res, "PASS (HANDSHAKE)")

    @patch("notifications.views.trigger_gateway_action", return_value=(True, "Reconnecting..."))
    @patch(
        "notifications.views.get_gateway_status",
        return_value={
            "reachable": True,
            "status": "qr_ready",
            "qr_data_url": "data:image/png;base64,FAKEQR",
            "connected_phone": None,
            "connected_name": None,
            "last_error": None,
        },
    )
    def test_superadmin_can_configure_whatsapp_and_rejects_non_loopback_urls(
        self, _mock_gateway, mock_reconnect
    ):
        superadmin_url = reverse("notifications:superadmin")

        # Non-superuser cannot submit WhatsApp config
        self.client.force_login(self.staff)
        self.client.post(
            superadmin_url,
            {
                "action": "save_whatsapp_config",
                "display_name": "Blocked",
                "gateway_url": "http://127.0.0.1:3100",
                "whatsapp_enabled": "on",
            },
        )
        self.assertFalse(WhatsAppGatewayConfiguration.objects.exists())

        self.client.force_login(self.superadmin)
        # Non-loopback gateway URL is rejected
        bad_token = "T" * 40
        self.client.post(
            superadmin_url,
            {
                "action": "save_whatsapp_config",
                "display_name": "External Host",
                "gateway_url": "https://evil.example:3100",
                "gateway_token": bad_token,
                "whatsapp_enabled": "on",
            },
        )
        self.assertFalse(WhatsAppGatewayConfiguration.objects.exists())

        # Valid loopback URL + token saves encrypted token and triggers reconnect for QR
        good_token = "R" * 48
        res = self.client.post(
            superadmin_url,
            {
                "action": "save_whatsapp_config",
                "display_name": "Campus Baileys Desk",
                "sender_phone": "+91 98450 21890",
                "gateway_url": "http://127.0.0.1:3100",
                "gateway_token": good_token,
                "whatsapp_enabled": "on",
            },
        )
        self.assertRedirects(res, superadmin_url)
        cfg = WhatsAppGatewayConfiguration.objects.get(pk=1)
        self.assertTrue(cfg.is_enabled)
        self.assertEqual(cfg.display_name, "Campus Baileys Desk")
        self.assertEqual(cfg.sender_phone, "+91 98450 21890")
        self.assertEqual(cfg.gateway_url, "http://127.0.0.1:3100")
        self.assertNotIn(good_token, cfg.encrypted_gateway_token)
        self.assertEqual(decrypt_app_password(cfg.encrypted_gateway_token), good_token)
        mock_reconnect.assert_called_once_with("reconnect")

    def test_vehicle_rejection_comment_shown_to_student_and_cleared_on_resubmit(self):
        reason = "RC scan is blurry and plate sticker is unreadable."
        self.client.force_login(self.staff)
        res = self.client.post(
            reverse("notifications:admin_console"),
            {
                "action": "verify_vehicle",
                "vehicle_id": self.vehicle.id,
                "decision": "rejected",
                "rejection_reason": reason,
                "section": "vehicles",
                "tab": "pending",
            },
            follow=True,
        )
        self.assertEqual(res.status_code, 200)
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.verification_status, "rejected")
        self.assertEqual(self.vehicle.rejection_reason, reason)

        notif = Notification.objects.filter(user=self.student).first()
        self.assertIsNotNone(notif)
        self.assertIn(reason, notif.message)

        reviewed = self.client.get(
            reverse("notifications:admin_console"), {"section": "vehicles", "tab": "verified"}
        )
        self.assertContains(reviewed, reason)

        # Student sees the rejection comment in My Garage and Host Mode on Dashboard
        self.client.force_login(self.student)
        garage_res = self.client.get(reverse("rides:garage"))
        self.assertContains(garage_res, reason)
        dash_res = self.client.get(reverse("rides:dashboard") + "?role=owner")
        self.assertContains(dash_res, reason)

        # Updating vehicle details in My Garage clears rejection reason and resets to pending
        self.client.post(
            reverse("rides:garage"),
            {
                "action": "save_vehicle",
                "vehicle_id": self.vehicle.id,
                "make_model": "Suzuki Access 125",
                "vehicle_type": "Scooter (Petrol)",
                "plate_number": "MH-14-AB-2291",
                "license_number": self.vehicle.license_number,
                "spare_helmet_verified": "on",
            },
        )
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.verification_status, "pending")
        self.assertEqual(self.vehicle.rejection_reason, "")
