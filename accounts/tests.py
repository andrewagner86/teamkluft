from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from tenants.models import Tenant

from .models import Membership, User

PASSWORD = "ein-sicheres-passwort"


def host(sub):
    return f"{sub}.{settings.BASE_DOMAIN}"


class LoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.b = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.user = User.objects.create_user("Max@Example.org", PASSWORD, first_name="Max", email_verified_at=timezone.now())
        cls.membership = Membership.objects.create(user=cls.user, tenant=cls.a, status=Membership.Status.ACTIVE)

    def login(self, sub, email="max@example.org"):
        return self.client.post(
            "/konto/anmelden/", {"username": email, "password": PASSWORD}, headers={"host": host(sub)}
        )

    def test_email_is_normalized(self):
        self.assertEqual(self.user.email, "max@example.org")

    def test_login_with_active_membership(self):
        response = self.login("verein-a", email="MAX@example.org")
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        home = self.client.get("/", headers={"host": host("verein-a")})
        self.assertContains(home, "Besteller")

    def test_login_without_membership_fails(self):
        response = self.login("verein-b")
        self.assertContains(response, "keinen Zugang zu diesem Shop")

    def test_login_with_pending_membership_fails(self):
        Membership.objects.create(user=self.user, tenant=self.b)
        response = self.login("verein-b")
        self.assertContains(response, "wartet noch auf die Freischaltung")

    def test_second_tenant_after_granting_access(self):
        Membership.objects.create(user=self.user, tenant=self.b, status=Membership.Status.ACTIVE)
        self.assertRedirects(self.login("verein-b"), "/", fetch_redirect_response=False)

    def test_blocking_ends_running_session(self):
        self.login("verein-a")
        self.membership.status = Membership.Status.BLOCKED
        self.membership.save()
        response = self.client.get("/", headers={"host": host("verein-a")})
        self.assertContains(response, "Sitzung wurde beendet")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_blocking_in_one_tenant_does_not_affect_other(self):
        Membership.objects.create(user=self.user, tenant=self.b, status=Membership.Status.BLOCKED)
        self.assertRedirects(self.login("verein-a"), "/", fetch_redirect_response=False)

    def test_unverified_email_cannot_log_in(self):
        self.user.email_verified_at = None
        self.user.save()
        response = self.login("verein-a")
        self.assertContains(response, "bestätige zuerst deine E-Mail-Adresse")
        self.assertContains(response, 'href="/konto/bestaetigen/"')  # Link wird nicht maskiert

    def test_wrong_password(self):
        response = self.client.post(
            "/konto/anmelden/", {"username": "max@example.org", "password": "falsch"}, headers={"host": host("verein-a")}
        )
        self.assertContains(response, "E-Mail oder Passwort ist falsch")
