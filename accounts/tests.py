import json
from django.test import TestCase
from django.urls import reverse

from accounts.models import OTPVerification, StudentUser
from wallet.models import WalletAccount


class AccountsFlowTests(TestCase):
    def test_otp_registration_and_login_flow(self):
        # Send email OTP
        res_email = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "college_email", "target": "new.student@imcc.edu.in"}),
            content_type="application/json",
        )
        self.assertEqual(res_email.status_code, 200)
        email_otp = OTPVerification.objects.get(channel="college_email", target="new.student@imcc.edu.in")

        # Send mobile OTP
        res_mob = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 98000 11223"}),
            content_type="application/json",
        )
        self.assertEqual(res_mob.status_code, 200)
        mob_otp = OTPVerification.objects.get(channel="mobile", target="+91 98000 11223")

        # Registration should fail before OTP verification
        res_fail = self.client.post(
            reverse("accounts:login"),
            {
                "action": "register",
                "first_name": "Kiran",
                "last_name": "Patil",
                "gender": "male",
                "campus": "IMCC, Pune",
                "college_email": "new.student@imcc.edu.in",
                "mobile": "+91 98000 11223",
                "password": "securepassword123",
            },
        )
        self.assertEqual(res_fail.status_code, 200)
        self.assertFalse(StudentUser.objects.filter(email="new.student@imcc.edu.in").exists())

        # Verify both OTPs
        self.assertEqual(
            self.client.post(
                reverse("accounts:verify_otp"),
                data=json.dumps(
                    {
                        "channel": "college_email",
                        "target": "new.student@imcc.edu.in",
                        "code": email_otp.code,
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                reverse("accounts:verify_otp"),
                data=json.dumps(
                    {
                        "channel": "mobile",
                        "target": "+91 98000 11223",
                        "code": mob_otp.code,
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )

        # Register succeeds
        res_ok = self.client.post(
            reverse("accounts:login"),
            {
                "action": "register",
                "first_name": "Kiran",
                "last_name": "Patil",
                "gender": "male",
                "campus": "IMCC, Pune",
                "college_email": "new.student@imcc.edu.in",
                "mobile": "+91 98000 11223",
                "password": "securepassword123",
            },
        )
        self.assertRedirects(res_ok, reverse("rides:dashboard"))
        user = StudentUser.objects.get(email="new.student@imcc.edu.in")
        self.assertTrue(user.college_email_verified)
        self.assertTrue(user.mobile_verified)
        self.assertEqual(user.verification_status, "verified")
        self.assertTrue(WalletAccount.objects.filter(user=user).exists())

        # Logout and login by phone with Ride Host role tab
        self.client.post(reverse("accounts:logout"))
        res_phone_login = self.client.post(
            reverse("accounts:login"),
            {
                "action": "login",
                "identifier": "+91 98000 11223",
                "password": "securepassword123",
                "login_role": "owner",
            },
        )
        self.assertRedirects(res_phone_login, "/dashboard/?role=owner")

        # Logout and verify OTP login works end-to-end
        self.client.post(reverse("accounts:logout"))
        self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "college_email", "target": "new.student@imcc.edu.in"}),
            content_type="application/json",
        )
        login_otp = OTPVerification.objects.filter(
            channel="college_email", target="new.student@imcc.edu.in"
        ).first()
        res_otp_login = self.client.post(
            reverse("accounts:login"),
            {
                "action": "otp_login",
                "identifier": "new.student@imcc.edu.in",
                "login_otp": login_otp.code,
                "login_role": "rider",
            },
        )
        self.assertRedirects(res_otp_login, reverse("rides:dashboard"))

    def test_profile_update(self):
        user = StudentUser.objects.create_user(
            username="tester",
            email="tester@imcc.edu.in",
            password="pass12345",
            first_name="Test",
            last_name="User",
        )
        self.client.force_login(user)
        res = self.client.post(
            reverse("accounts:profile"),
            {
                "first_name": "Tanvi",
                "last_name": "Kulkarni",
                "campus": "COEP Pune",
                "student_id_number": "COEP-99",
                "gender": "female",
                "preferred_role": "owner",
                "sos_contact_name": "Campus Guard",
                "sos_contact_phone": "+91 20 1111 2222",
            },
        )
        self.assertRedirects(res, reverse("accounts:profile"))
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Tanvi")
        self.assertEqual(user.preferred_role, "owner")

    def test_inline_otp_registration_prn_role_and_duplicate_checks(self):
        res_get = self.client.get(reverse("accounts:login") + "?mode=register")
        self.assertEqual(res_get.status_code, 200)
        self.assertContains(res_get, "Student registration")

        # Issue OTPs for email and formatted mobile number
        self.assertEqual(
            self.client.post(
                reverse("accounts:send_otp"),
                data=json.dumps({
                    "channel": "college_email",
                    "target": "Sneha.Patel@imcc.edu.in",
                    "purpose": "register",
                }),
                content_type="application/json",
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                reverse("accounts:send_otp"),
                data=json.dumps({
                    "channel": "mobile",
                    "target": "+91 98220 55441",
                    "purpose": "register",
                }),
                content_type="application/json",
            ).status_code,
            200,
        )
        email_otp = OTPVerification.objects.get(channel="college_email", target="sneha.patel@imcc.edu.in")
        mob_otp = OTPVerification.objects.get(channel="mobile", target="+91 98220 55441")

        # Submit registration directly with inline OTP codes & normalized phone format
        res = self.client.post(
            reverse("accounts:login"),
            {
                "action": "register",
                "first_name": "Sneha",
                "last_name": "Patel",
                "gender": "female",
                "campus": "IMCC, Pune",
                "student_id_number": "IMCC-MCA-2026-099",
                "preferred_role": "owner",
                "college_email": "Sneha.Patel@imcc.edu.in",
                "mobile": "9822055441",
                "email_otp": email_otp.code,
                "mobile_otp": mob_otp.code,
                "password": "hostpassword99",
            },
        )
        self.assertRedirects(res, "/dashboard/?role=owner")
        created = StudentUser.objects.get(email="sneha.patel@imcc.edu.in")
        self.assertEqual(created.student_id_number, "IMCC-MCA-2026-099")
        self.assertEqual(created.preferred_role, "owner")
        self.assertTrue(WalletAccount.objects.filter(user=created, balance=200).exists())

        # Sending registration OTP for existing email or normalized phone should reject
        self.client.post(reverse("accounts:logout"))
        dup_email_otp = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                "channel": "college_email",
                "target": "sneha.patel@imcc.edu.in",
                "purpose": "register",
            }),
            content_type="application/json",
        )
        self.assertEqual(dup_email_otp.status_code, 400)

        dup_phone_otp = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                "channel": "mobile",
                "target": "+91 98220-55441",
                "purpose": "register",
            }),
            content_type="application/json",
        )
        self.assertEqual(dup_phone_otp.status_code, 400)
