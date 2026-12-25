import json
from django.test import TestCase
from django.urls import reverse

from accounts.models import StudentUser
from wallet.models import CampusPass, WalletAccount, WalletTransaction


class WalletTests(TestCase):
    def setUp(self):
        self.user = StudentUser.objects.create_user(
            username="wuser",
            email="wuser@imcc.edu.in",
            password="pass12345",
        )
        self.wallet = WalletAccount.objects.create(user=self.user, balance=100)
        self.client.force_login(self.user)

    def test_topup_and_buy_campus_pass(self):
        # Insufficient balance for pass initially
        fail_pass = self.client.post(reverse("wallet:buy_pass"))
        self.assertRedirects(fail_pass, reverse("wallet:wallet"))
        self.assertFalse(CampusPass.objects.filter(user=self.user).exists())

        # Top up ₹250 via AJAX
        res = self.client.post(
            reverse("wallet:topup"),
            data=json.dumps({"amount": 250, "method": "GPay"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(res.status_code, 200)
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.balance, 350)

        # Now buy Weekly Student Bundle (₹199)
        ok_pass = self.client.post(reverse("wallet:buy_pass"))
        self.assertRedirects(ok_pass, reverse("wallet:wallet"))
        self.wallet.refresh_from_db()
        self.assertEqual(self.wallet.balance, 151)
        active_pass = CampusPass.objects.get(user=self.user, is_active=True)
        self.assertEqual(active_pass.rides_remaining, 10)
        self.assertEqual(WalletTransaction.objects.filter(wallet=self.wallet).count(), 2)
