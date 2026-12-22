from django.core import mail
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from shop.models import ShopSettings

PASSWORD = "ein-sicheres-passwort"
Status = User.Status
Role = User.Role


def make_user(email, **extra):
    """Bestätigtes Konto; ohne Angabe von `status` wartet es auf Freischaltung."""
    return User.objects.create_user(email, PASSWORD, email_verified_at=timezone.now(), **extra)


class BackofficeTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        ShopSettings(name="Verein A").save()
        cls.admin = make_user("admin@example.org", first_name="Anna", last_name="Admin", role=Role.ADMIN, status=Status.ACTIVE)
        cls.customer = make_user("kunde@example.org", first_name="Karl", last_name="Kunde", status=Status.ACTIVE)
        cls.pending = make_user("neu@example.org", first_name="Nina", last_name="Neu")

    def get(self, path):
        return self.client.get(path)

    def post(self, path, data=None):
        return self.client.post(path, data or {})

    def action(self, user, action):
        return self.post(f"/manage/members/{user.pk}/{action}/")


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
             "imprint": "TSV Neustadt e. V."},
        )
        self.assertRedirects(response, "/manage/settings/", fetch_redirect_response=False)
        shop = ShopSettings.load()
        self.assertEqual(shop.name, "TSV Neustadt")
        self.assertFalse(shop.registration_open)  # Häkchen nicht gesetzt

        home = self.get("/")
        self.assertContains(home, "TSV Neustadt")
        self.assertContains(self.get("/imprint/"), "TSV Neustadt e. V.")
        self.assertContains(self.get("/privacy/"), "Datenschutztext")
