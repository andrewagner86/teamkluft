from smtplib import SMTPException
from unittest import mock

from django.core import mail

from shop.models import ShopSettings

from .base import BackofficeTestCase, Role, Status


class AccessControlTests(BackofficeTestCase):
    def test_anonymous_redirected_to_login(self):
        response = self.get("/manage/members/")
        self.assertRedirects(response, "/account/login/?next=/manage/members/", fetch_redirect_response=False)

    def test_customer_forbidden(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.get("/manage/members/").status_code, 403)
        self.assertEqual(self.action(self.pending, "approve").status_code, 403)

    def test_actions_require_post(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.get(f"/manage/members/{self.pending.pk}/approve/").status_code, 405)

    def test_admin_link_in_header_only_for_admins(self):
        self.client.force_login(self.customer)
        self.assertNotContains(self.get("/"), "/manage/")
        self.client.force_login(self.admin)
        self.assertContains(self.get("/"), "/manage/")


class MemberListTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_pending_shown_first_when_present(self):
        response = self.get("/manage/members/")
        self.assertEqual(response.context["status"], Status.PENDING)
        self.assertContains(response, "Nina Neu")
        self.assertNotContains(response, "Karl Kunde")

    def test_filter_and_counts(self):
        response = self.get("/manage/members/?status=active")
        self.assertContains(response, "Karl Kunde")
        self.assertNotContains(response, "Nina Neu")
        counts = {value: count for value, _, count in response.context["tabs"]}
        self.assertEqual(counts[Status.ACTIVE], 2)
        self.assertEqual(counts[Status.PENDING], 1)


class MemberActionTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_approve_sends_mail_and_records_decision(self):
        self.action(self.pending, "approve")
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Status.ACTIVE)
        self.assertEqual(self.pending.decided_by, self.admin)
        self.assertIsNotNone(self.pending.decided_at)
        self.assertEqual(mail.outbox[-1].to, ["neu@example.org"])
        self.assertIn("http://testserver/account/login/", mail.outbox[-1].body)

    def test_reject(self):
        self.action(self.pending, "reject")
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Status.REJECTED)
        self.assertIn("nicht freigeschaltet", mail.outbox[-1].body)

    def test_block_and_unblock(self):
        self.action(self.customer, "block")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.status, Status.BLOCKED)
        self.action(self.customer, "unblock")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.status, Status.ACTIVE)

    def test_invalid_transition_rejected(self):
        response = self.action(self.customer, "reject")
        self.assertEqual(response.status_code, 302)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.status, Status.ACTIVE)

    def test_unknown_action_404(self):
        self.assertEqual(self.action(self.customer, "delete").status_code, 404)

    def test_role_changes(self):
        self.action(self.customer, "make_admin")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.role, Role.ADMIN)
        self.action(self.customer, "make_customer")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.role, Role.CUSTOMER)

    def test_admin_cannot_lock_out_themselves(self):
        for action in ["block", "make_customer", "reject"]:
            with self.subTest(action=action):
                self.action(self.admin, action)
                self.admin.refresh_from_db()
                self.assertEqual(self.admin.status, Status.ACTIVE)
                self.assertEqual(self.admin.role, Role.ADMIN)


class VerifyByAdminTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        type(self.pending).objects.filter(pk__in=[self.pending.pk, self.customer.pk]).update(email_verified_at=None)
        self.pending.refresh_from_db()
        self.customer.refresh_from_db()

    def test_actions_only_for_unverified(self):
        page = self.get("/manage/members/?status=pending")
        self.assertContains(page, f"/manage/members/{self.pending.pk}/resend_verification/")
        self.assertContains(page, f"/manage/members/{self.pending.pk}/verify_email/")
        self.assertContains(page, "Gehört die Adresse neu@example.org sicher zu dieser Person?")
        self.action(self.pending, "verify_email")
        self.assertNotContains(self.get("/manage/members/?status=pending"), "verify_email")

    def test_verify_keeps_status(self):
        self.action(self.pending, "verify_email")
        self.pending.refresh_from_db()
        self.assertTrue(self.pending.email_verified)
        self.assertEqual(self.pending.status, Status.PENDING)
        self.assertEqual(mail.outbox, [])
        self.assertContains(self.get("/manage/members/"), "wartet noch auf die Freischaltung")

    def test_verified_active_account_can_log_in(self):
        self.customer.set_password("ein-langes-Passwort-1")
        self.customer.save()
        login = {"username": self.customer.email, "password": "ein-langes-Passwort-1"}
        self.client.logout()
        self.assertEqual(self.post("/account/login/", login).status_code, 200)
        self.client.force_login(self.admin)
        self.action(self.customer, "verify_email")
        self.client.logout()
        self.assertEqual(self.post("/account/login/", login).status_code, 302)

    def test_resend_link_works_and_is_limited(self):
        for _ in range(4):
            self.action(self.pending, "resend_verification")
        self.assertEqual([m.to for m in mail.outbox], [["neu@example.org"]] * 3)
        self.assertContains(self.get("/manage/members/"), "gingen gerade schon mehrere E-Mails")
        link = next(word for word in mail.outbox[0].body.split() if "/account/verify/" in word)
        self.assertEqual(self.get(link.replace("http://testserver", "")).status_code, 200)
        self.pending.refresh_from_db()
        self.assertTrue(self.pending.email_verified)

    def test_mail_server_error_is_reported(self):
        with mock.patch("accounts.emails.send_mail", side_effect=SMTPException):
            self.assertEqual(self.action(self.pending, "resend_verification").status_code, 302)
        self.assertContains(self.get("/manage/members/"), "konnte nicht verschickt werden")

    def test_not_for_verified_or_closed_accounts(self):
        for status in (Status.REJECTED, Status.BLOCKED):
            type(self.pending).objects.filter(pk=self.pending.pk).update(status=status)
            for action in ("verify_email", "resend_verification"):
                self.action(self.pending, action)
        self.pending.refresh_from_db()
        self.assertFalse(self.pending.email_verified)
        self.action(self.admin, "resend_verification")
        self.assertEqual(mail.outbox, [])

    def test_customer_forbidden(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.action(self.pending, "verify_email").status_code, 403)
        self.pending.refresh_from_db()
        self.assertFalse(self.pending.email_verified)


class ShopSettingsTests(BackofficeTestCase):
    def test_customer_forbidden(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.get("/manage/settings/").status_code, 403)

    def test_admin_changes_settings(self):
        self.client.force_login(self.admin)
        self.assertContains(self.get("/manage/settings/"), 'value="Verein A"')
        response = self.post(
            "/manage/settings/",
            {"name": "TSV Neustadt", "contact_email": "vorstand@tsv.example", "privacy_policy": "Datenschutztext",
             "imprint": "TSV Neustadt e. V.", "brand_color": "#1f4e8c", "theme": "auto",
             "font": "system", "logo_size": "medium"},
        )
        self.assertRedirects(response, "/manage/settings/", fetch_redirect_response=False)
        shop = ShopSettings.load()
        self.assertEqual(shop.name, "TSV Neustadt")
        self.assertFalse(shop.registration_open)  # Häkchen nicht gesetzt

        home = self.get("/")
        self.assertContains(home, "TSV Neustadt")
        self.assertContains(self.get("/imprint/"), "TSV Neustadt e. V.")
        self.assertContains(self.get("/privacy/"), "Datenschutztext")
