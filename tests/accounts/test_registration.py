import re
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from shop.models import ShopSettings

from accounts.models import User
from accounts.tokens import make_verification_token

PASSWORD = "ein-sicheres-passwort"


def registration_data(**overrides):
    data = {
        "first_name": "Lena",
        "last_name": "Muster",
        "email": "Lena@Example.org",
        "password1": PASSWORD,
        "password2": PASSWORD,
        "privacy_accepted": "on",
    }
    data.update(overrides)
    return data


class RegistrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ShopSettings(name="Verein A").save()
        cls.admin = User.objects.create_user(
            "admin@example.org", PASSWORD, email_verified_at=timezone.now(), role=User.Role.ADMIN, status=User.Status.ACTIVE
        )

    def register(self, **overrides):
        return self.client.post("/account/register/", registration_data(**overrides))

    def verification_link(self):
        match = re.search(r"https?://[^/\s]+(/account/verify/[^\s]+/)", mail.outbox[-1].body)
        return match.group(1)

    # --- Registrierung -------------------------------------------------------

    def test_registration_creates_unverified_pending_user(self):
        response = self.register()
        self.assertRedirects(response, "/account/register/sent/", fetch_redirect_response=False)

        user = User.objects.get(email="lena@example.org")
        self.assertFalse(user.email_verified)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.status, User.Status.PENDING)
        self.assertEqual(user.role, User.Role.CUSTOMER)

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["lena@example.org"])
        self.assertIn("Verein A", message.from_email)
        self.assertIn("http://testserver/account/verify/", message.body)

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
        self.assertRedirects(response, "/account/register/sent/", fetch_redirect_response=False)
        self.assertEqual(User.objects.filter(email="admin@example.org").count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("bereits ein Konto", mail.outbox[0].body)
        self.assertIn("/account/login/", mail.outbox[0].body)

    def test_registration_closed(self):
        ShopSettings.objects.update(registration_open=False)
        self.assertEqual(self.client.get("/account/register/").status_code, 403)
        self.assertEqual(self.register().status_code, 403)
        self.assertFalse(User.objects.filter(email="lena@example.org").exists())

    # --- E-Mail-Bestätigung --------------------------------------------------

    def test_verification_marks_email_and_notifies_admins(self):
        self.register()
        link = self.verification_link()
        mail.outbox.clear()

        response = self.client.get(link)
        self.assertContains(response, "prüft jetzt deine Registrierung")
        self.assertTrue(User.objects.get(email="lena@example.org").email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["admin@example.org"])
        self.assertIn("Lena Muster", mail.outbox[0].body)
        self.assertIn("/manage/members/?status=pending", mail.outbox[0].body)

        # Zweiter Klick: keine weitere Benachrichtigung
        self.client.get(link)
        self.assertEqual(len(mail.outbox), 1)

    def test_admin_notification_falls_back_to_contact_email(self):
        ShopSettings.objects.update(contact_email="vorstand@verein-a.de")
        self.register()
        # Kein Admin mehr erreichbar (etwa gesperrt), bevor Lena ihre Adresse bestätigt
        User.objects.filter(pk=self.admin.pk).update(role=User.Role.CUSTOMER)
        self.client.get(self.verification_link())
        self.assertEqual(mail.outbox[-1].to, ["vorstand@verein-a.de"])

    def test_invalid_token(self):
        response = self.client.get("/account/verify/kaputt/")
        self.assertEqual(response.status_code, 400)

    def test_expired_token(self):
        self.register()
        link = self.verification_link()
        with mock.patch("accounts.tokens.MAX_AGE", -1):
            self.assertEqual(self.client.get(link).status_code, 400)

    def test_token_invalid_after_email_change(self):
        user = User.objects.create_user("alt@example.org", PASSWORD)
        token = make_verification_token(user)
        User.objects.filter(pk=user.pk).update(email="neu@example.org")
        self.assertEqual(self.client.get(f"/account/verify/{token}/").status_code, 400)

    def test_resend_verification(self):
        self.register()
        mail.outbox.clear()
        self.client.post("/account/verify/", {"email": "lena@example.org"})
        self.assertEqual(len(mail.outbox), 1)
        # Unbekannte Adresse: gleiche Antwort, keine Mail
        response = self.client.post("/account/verify/", {"email": "niemand@example.org"})
        self.assertRedirects(response, "/account/register/sent/", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)

    # --- Ganzer Ablauf -------------------------------------------------------

    def test_full_flow_register_verify_approve_login(self):
        self.register()
        self.client.get(self.verification_link())

        login = {"username": "lena@example.org", "password": PASSWORD}
        self.assertContains(self.client.post("/account/login/", login), "wartet noch auf die Freischaltung")

        lena = User.objects.get(email="lena@example.org")
        self.client.force_login(self.admin)
        self.client.post(f"/manage/members/{lena.pk}/approve/", {})
        self.client.logout()
        self.assertIn("freigeschaltet", mail.outbox[-1].subject)

        self.assertRedirects(self.client.post("/account/login/", login), "/", fetch_redirect_response=False)


class PasswordResetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ShopSettings(name="Verein A").save()
        User.objects.create_user("max@example.org", PASSWORD, first_name="Max", email_verified_at=timezone.now())

    def test_reset_mail_uses_shop_name_and_host(self):
        response = self.client.post("/account/password/reset/", {"email": "max@example.org"})
        self.assertRedirects(response, "/account/password/reset/sent/", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertIn("Verein A", message.from_email)
        self.assertIn("Verein A: Passwort zurücksetzen", message.subject)
        self.assertIn("http://testserver/account/password/reset/", message.body)
