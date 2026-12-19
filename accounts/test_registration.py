import re
from unittest import mock

from django.conf import settings
from django.core import mail
from django.test import TestCase
from django.utils import timezone

from tenants.models import Tenant

from .models import Membership, User
from .tokens import make_verification_token

PASSWORD = "ein-sicheres-passwort"


def host(sub):
    return f"{sub}.{settings.BASE_DOMAIN}"


def registration_data(**overrides):
    data = {
        "first_name": "Lena",
        "last_name": "Muster",
        "email": "Lena@Example.org",
        "password1": PASSWORD,
        "password2": PASSWORD,
        "team": "U12",
        "note": "Mutter von Tim",
        "privacy_accepted": "on",
    }
    data.update(overrides)
    return data


class RegistrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.admin = User.objects.create_user("admin@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(
            user=cls.admin, tenant=cls.tenant, role=Membership.Role.ADMIN, status=Membership.Status.ACTIVE
        )

    def post(self, path, data, sub="verein-a"):
        return self.client.post(path, data, headers={"host": host(sub)})

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

    def register(self, **overrides):
        return self.post("/konto/registrieren/", registration_data(**overrides))

    def verification_link(self):
        match = re.search(r"https?://[^/\s]+(/konto/bestaetigen/[^\s]+/)", mail.outbox[-1].body)
        return match.group(1)

    # --- Registrierung -------------------------------------------------------

    def test_registration_creates_unverified_user_and_pending_membership(self):
        response = self.register()
        self.assertRedirects(response, "/konto/registrieren/gesendet/", fetch_redirect_response=False)

        user = User.objects.get(email="lena@example.org")
        self.assertFalse(user.email_verified)
        self.assertTrue(user.check_password(PASSWORD))
        membership = Membership.objects.get(user=user)
        self.assertEqual(membership.tenant, self.tenant)
        self.assertEqual(membership.status, Membership.Status.PENDING)
        self.assertEqual(membership.role, Membership.Role.CUSTOMER)
        self.assertEqual((membership.team, membership.note), ("U12", "Mutter von Tim"))

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["lena@example.org"])
        self.assertIn("Verein A", message.from_email)
        self.assertIn(f"http://{host('verein-a')}/konto/bestaetigen/", message.body)

    def test_registration_requires_privacy_and_matching_passwords(self):
        response = self.register(privacy_accepted="", password2="anders-als-vorher")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "stimmen nicht überein")
        self.assertFalse(User.objects.filter(email="lena@example.org").exists())

    def test_weak_password_rejected(self):
        response = self.register(password1="12345678", password2="12345678")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email="lena@example.org").exists())

    def test_existing_email_does_not_reveal_account(self):
        response = self.register(email="ADMIN@example.org")
        self.assertRedirects(response, "/konto/registrieren/gesendet/", fetch_redirect_response=False)
        self.assertEqual(User.objects.filter(email="admin@example.org").count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("bereits ein Konto", mail.outbox[0].body)

    def test_existing_account_of_other_tenant_gets_hint_but_no_membership(self):
        response = self.post("/konto/registrieren/", registration_data(email="admin@example.org"), sub="verein-b")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Membership.objects.filter(user=self.admin, tenant=self.other).exists())
        self.assertIn("noch keinen Zugang", mail.outbox[0].body)

    def test_registration_closed(self):
        Tenant.objects.filter(pk=self.tenant.pk).update(registration_open=False)
        self.assertEqual(self.get("/konto/registrieren/").status_code, 403)
        self.assertEqual(self.register().status_code, 403)
        self.assertFalse(User.objects.filter(email="lena@example.org").exists())

    # --- E-Mail-Bestätigung --------------------------------------------------

    def test_verification_marks_email_and_notifies_admins(self):
        self.register()
        link = self.verification_link()
        mail.outbox.clear()

        response = self.get(link)
        self.assertContains(response, "prüft jetzt deine Registrierung")
        self.assertTrue(User.objects.get(email="lena@example.org").email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["admin@example.org"])
        self.assertIn("Lena Muster", mail.outbox[0].body)
        self.assertIn("/verwaltung/zugaenge/?status=pending", mail.outbox[0].body)

        # Zweiter Klick: keine weitere Benachrichtigung
        self.get(link)
        self.assertEqual(len(mail.outbox), 1)

    def test_admin_notification_falls_back_to_contact_email(self):
        Tenant.objects.filter(pk=self.other.pk).update(contact_email="vorstand@verein-b.de")
        self.post("/konto/registrieren/", registration_data(), sub="verein-b")
        link = self.verification_link()
        self.get(link, sub="verein-b")
        self.assertEqual(mail.outbox[-1].to, ["vorstand@verein-b.de"])

    def test_invalid_token(self):
        response = self.get("/konto/bestaetigen/kaputt/")
        self.assertEqual(response.status_code, 400)

    def test_expired_token(self):
        self.register()
        link = self.verification_link()
        with mock.patch("accounts.tokens.MAX_AGE", -1):
            self.assertEqual(self.get(link).status_code, 400)

    def test_token_of_other_tenant_rejected(self):
        self.register()
        link = self.verification_link()
        self.assertEqual(self.get(link, sub="verein-b").status_code, 404)

    def test_token_invalid_after_email_change(self):
        user = User.objects.create_user("alt@example.org", PASSWORD)
        token = make_verification_token(user, self.tenant)
        User.objects.filter(pk=user.pk).update(email="neu@example.org")
        self.assertEqual(self.get(f"/konto/bestaetigen/{token}/").status_code, 400)

    def test_resend_verification(self):
        self.register()
        mail.outbox.clear()
        self.post("/konto/bestaetigen/", {"email": "lena@example.org"})
        self.assertEqual(len(mail.outbox), 1)
        # Unbekannte Adresse: gleiche Antwort, keine Mail
        response = self.post("/konto/bestaetigen/", {"email": "niemand@example.org"})
        self.assertRedirects(response, "/konto/registrieren/gesendet/", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)

    # --- Ganzer Ablauf -------------------------------------------------------

    def test_full_flow_register_verify_approve_login(self):
        self.register()
        self.get(self.verification_link())

        login = {"username": "lena@example.org", "password": PASSWORD}
        self.assertContains(self.post("/konto/anmelden/", login), "wartet noch auf die Freischaltung")

        membership = Membership.objects.get(user__email="lena@example.org")
        self.client.force_login(self.admin)
        self.post(f"/verwaltung/zugaenge/{membership.pk}/approve/", {})
        self.client.logout()
        self.assertIn("freigeschaltet", mail.outbox[-1].subject)

        self.assertRedirects(self.post("/konto/anmelden/", login), "/", fetch_redirect_response=False)


class PasswordResetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Tenant.objects.create(name="Verein A", slug="verein-a")
        User.objects.create_user("max@example.org", PASSWORD, first_name="Max", email_verified_at=timezone.now())

    def test_reset_mail_uses_tenant_host_and_sender(self):
        response = self.client.post(
            "/konto/passwort/vergessen/", {"email": "max@example.org"}, headers={"host": host("verein-a")}
        )
        self.assertRedirects(response, "/konto/passwort/vergessen/gesendet/", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertIn("Verein A", message.from_email)
        self.assertIn("Verein A: Passwort zurücksetzen", message.subject)
        self.assertIn(f"http://{host('verein-a')}/konto/passwort/neu/", message.body)
