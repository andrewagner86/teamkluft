from django.conf import settings
from django.core import mail
from django.test import TestCase
from django.utils import timezone

from accounts.models import Membership, User
from tenants.models import Tenant

PASSWORD = "ein-sicheres-passwort"
Status = Membership.Status
Role = Membership.Role


def host(sub):
    return f"{sub}.{settings.BASE_DOMAIN}"


def make_user(email, **extra):
    return User.objects.create_user(email, PASSWORD, email_verified_at=timezone.now(), **extra)


class BackofficeTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.b = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.admin = make_user("admin@example.org", first_name="Anna", last_name="Admin")
        cls.admin_membership = Membership.objects.create(user=cls.admin, tenant=cls.a, role=Role.ADMIN, status=Status.ACTIVE)
        cls.customer = make_user("kunde@example.org", first_name="Karl", last_name="Kunde")
        cls.customer_membership = Membership.objects.create(user=cls.customer, tenant=cls.a, status=Status.ACTIVE)
        cls.pending = make_user("neu@example.org", first_name="Nina", last_name="Neu")
        cls.pending_membership = Membership.objects.create(user=cls.pending, tenant=cls.a, note="U12")

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

    def post(self, path, data=None, sub="verein-a"):
        return self.client.post(path, data or {}, headers={"host": host(sub)})

    def action(self, membership, action):
        return self.post(f"/verwaltung/zugaenge/{membership.pk}/{action}/")


class AccessControlTests(BackofficeTestCase):
    def test_anonymous_redirected_to_login(self):
        response = self.get("/verwaltung/zugaenge/")
        self.assertRedirects(response, "/konto/anmelden/?next=/verwaltung/zugaenge/", fetch_redirect_response=False)

    def test_customer_forbidden(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.get("/verwaltung/zugaenge/").status_code, 403)
        self.assertEqual(self.action(self.pending_membership, "approve").status_code, 403)

    def test_admin_of_other_tenant_forbidden(self):
        Membership.objects.create(user=self.customer, tenant=self.b, role=Role.ADMIN, status=Status.ACTIVE)
        self.client.force_login(self.customer)
        # Admin bei B, aber nur Besteller bei A
        self.assertEqual(self.get("/verwaltung/zugaenge/").status_code, 403)
        self.assertEqual(self.get("/verwaltung/zugaenge/", sub="verein-b").status_code, 200)

    def test_cannot_touch_membership_of_other_tenant(self):
        foreign = Membership.objects.create(user=self.pending, tenant=self.b)
        self.client.force_login(self.admin)
        self.assertEqual(self.action(foreign, "approve").status_code, 404)
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, Status.PENDING)

    def test_actions_require_post(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.get(f"/verwaltung/zugaenge/{self.pending_membership.pk}/approve/").status_code, 405)

    def test_admin_link_in_header_only_for_admins(self):
        self.client.force_login(self.customer)
        self.assertNotContains(self.get("/"), "/verwaltung/")
        self.client.force_login(self.admin)
        self.assertContains(self.get("/"), "/verwaltung/")


class MemberListTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_pending_shown_first_when_present(self):
        response = self.get("/verwaltung/zugaenge/")
        self.assertEqual(response.context["status"], Status.PENDING)
        self.assertContains(response, "Nina Neu")
        self.assertNotContains(response, "Karl Kunde")

    def test_filter_and_counts(self):
        response = self.get("/verwaltung/zugaenge/?status=active")
        self.assertContains(response, "Karl Kunde")
        self.assertNotContains(response, "Nina Neu")
        counts = {value: count for value, _, count in response.context["tabs"]}
        self.assertEqual(counts[Status.ACTIVE], 2)
        self.assertEqual(counts[Status.PENDING], 1)

    def test_other_tenants_members_not_listed(self):
        stranger = make_user("fremd@example.org", first_name="Fritz", last_name="Fremd")
        Membership.objects.create(user=stranger, tenant=self.b, status=Status.ACTIVE)
        self.assertNotContains(self.get("/verwaltung/zugaenge/?status=all"), "Fritz Fremd")


class MemberActionTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_approve_sends_mail_and_records_decision(self):
        self.action(self.pending_membership, "approve")
        self.pending_membership.refresh_from_db()
        self.assertEqual(self.pending_membership.status, Status.ACTIVE)
        self.assertEqual(self.pending_membership.decided_by, self.admin)
        self.assertIsNotNone(self.pending_membership.decided_at)
        self.assertEqual(mail.outbox[-1].to, ["neu@example.org"])
        self.assertIn(f"http://{host('verein-a')}/konto/anmelden/", mail.outbox[-1].body)

    def test_reject(self):
        self.action(self.pending_membership, "reject")
        self.pending_membership.refresh_from_db()
        self.assertEqual(self.pending_membership.status, Status.REJECTED)
        self.assertIn("nicht freigeschaltet", mail.outbox[-1].body)

    def test_block_and_unblock(self):
        self.action(self.customer_membership, "block")
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.status, Status.BLOCKED)
        self.action(self.customer_membership, "unblock")
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.status, Status.ACTIVE)

    def test_invalid_transition_rejected(self):
        response = self.action(self.customer_membership, "reject")
        self.assertEqual(response.status_code, 302)
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.status, Status.ACTIVE)

    def test_unknown_action_404(self):
        self.assertEqual(self.action(self.customer_membership, "delete").status_code, 404)

    def test_role_changes(self):
        self.action(self.customer_membership, "make_admin")
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.role, Role.ADMIN)
        self.action(self.customer_membership, "make_customer")
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.role, Role.CUSTOMER)

    def test_admin_cannot_lock_out_themselves(self):
        for action in ["block", "make_customer", "reject"]:
            with self.subTest(action=action):
                self.action(self.admin_membership, action)
                self.admin_membership.refresh_from_db()
                self.assertEqual(self.admin_membership.status, Status.ACTIVE)
                self.assertEqual(self.admin_membership.role, Role.ADMIN)


class GrantAccessTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_grant_existing_account_of_other_tenant(self):
        other_user = make_user("andere@example.org", first_name="Olga")
        Membership.objects.create(user=other_user, tenant=self.b, status=Status.ACTIVE)

        response = self.post("/verwaltung/zugaenge/berechtigen/", {"email": "Andere@Example.org", "role": Role.CUSTOMER})
        self.assertRedirects(response, "/verwaltung/zugaenge/", fetch_redirect_response=False)
        membership = Membership.objects.get(user=other_user, tenant=self.a)
        self.assertEqual(membership.status, Status.ACTIVE)
        self.assertEqual(membership.decided_by, self.admin)
        self.assertEqual(mail.outbox[-1].to, ["andere@example.org"])
        self.assertIn("bestehendes Konto", mail.outbox[-1].body)

    def test_grant_as_admin_role(self):
        other_user = make_user("andere@example.org")
        self.post("/verwaltung/zugaenge/berechtigen/", {"email": "andere@example.org", "role": Role.ADMIN})
        self.assertEqual(Membership.objects.get(user=other_user, tenant=self.a).role, Role.ADMIN)

    def test_grant_approves_pending_membership(self):
        self.post("/verwaltung/zugaenge/berechtigen/", {"email": "neu@example.org", "role": Role.CUSTOMER})
        self.pending_membership.refresh_from_db()
        self.assertEqual(self.pending_membership.status, Status.ACTIVE)

    def test_unknown_email(self):
        response = self.post("/verwaltung/zugaenge/berechtigen/", {"email": "gibtsnicht@example.org", "role": Role.CUSTOMER})
        self.assertContains(response, "kein Konto")

    def test_already_active(self):
        response = self.post("/verwaltung/zugaenge/berechtigen/", {"email": "kunde@example.org", "role": Role.ADMIN})
        self.assertContains(response, "bereits einen aktiven Zugang")
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.role, Role.CUSTOMER)

    def test_blocked_not_reactivated_by_grant(self):
        self.customer_membership.status = Status.BLOCKED
        self.customer_membership.save()
        response = self.post("/verwaltung/zugaenge/berechtigen/", {"email": "kunde@example.org", "role": Role.CUSTOMER})
        self.assertContains(response, "gesperrt")
        self.customer_membership.refresh_from_db()
        self.assertEqual(self.customer_membership.status, Status.BLOCKED)
