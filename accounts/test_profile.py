import re

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from tenants.models import Tenant

from .models import Membership, ThrottleEvent, User
from .test_registration import PASSWORD, host
from .tokens import make_email_change_token


class ProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.user = User.objects.create_user(
            "karl@example.org", PASSWORD, first_name="Karl", last_name="Kunde", email_verified_at=timezone.now()
        )
        for tenant in (cls.tenant, cls.other):
            Membership.objects.create(user=cls.user, tenant=tenant, status=Membership.Status.ACTIVE)

    def setUp(self):
        self.client.force_login(self.user)

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

    def post(self, data, sub="verein-a"):
        return self.client.post("/account/profile/", data, headers={"host": host(sub)})

    def confirm_link(self):
        return re.search(r"https?://[^/\s]+(/account/email/[^\s]+/)", mail.outbox[-1].body).group(1)

    def test_login_required(self):
        self.client.logout()
        response = self.get("/account/profile/")
        self.assertRedirects(response, "/account/login/?next=/account/profile/", fetch_redirect_response=False)

    def test_header_links_to_profile_and_page_shows_other_shops(self):
        response = self.get("/account/profile/")
        self.assertContains(response, 'href="/account/profile/"')
        self.assertContains(response, "Dein Konto gilt auch für Verein B")

    def test_change_name(self):
        response = self.post({"action": "name", "name-first_name": "Karla", "name-last_name": "Muster"})
        self.assertRedirects(response, "/account/profile/", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.get_full_name(), "Karla Muster")

    def test_name_required(self):
        response = self.post({"action": "name", "name-first_name": "", "name-last_name": "Muster"})
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Karl")

    def test_change_email_after_confirmation(self):
        response = self.post({"action": "email", "email-new_email": "Neu@Example.org", "email-password": PASSWORD})
        self.assertRedirects(response, "/account/profile/", fetch_redirect_response=False)
        self.assertEqual(mail.outbox[-1].to, ["neu@example.org"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "karl@example.org")  # noch nicht geändert

        link = self.confirm_link()
        mail.outbox.clear()
        self.client.logout()
        response = self.get(link)
        self.assertContains(response, "neu@example.org")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "neu@example.org")
        self.assertTrue(self.user.email_verified)
        self.assertEqual(mail.outbox[0].to, ["karl@example.org"])
        self.assertIn("wurde auf neu@example.org geändert", mail.outbox[0].body)

        # Ein zweiter Klick ändert nichts mehr und verschickt nichts
        self.assertEqual(self.get(link).status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        # Anmelden mit der neuen Adresse
        response = self.client.post(
            "/account/login/", {"username": "neu@example.org", "password": PASSWORD}, headers={"host": host("verein-a")}
        )
        self.assertEqual(response.status_code, 302)

    def test_email_change_needs_correct_password(self):
        response = self.post({"action": "email", "email-new_email": "neu@example.org", "email-password": "falsch"})
        self.assertContains(response, "Passwort ist nicht richtig")
        self.assertEqual(mail.outbox, [])
        self.assertEqual(ThrottleEvent.objects.filter(scope="login_account").count(), 1)

    def test_email_change_rejects_taken_or_same_address(self):
        User.objects.create_user("belegt@example.org", PASSWORD)
        response = self.post({"action": "email", "email-new_email": "belegt@example.org", "email-password": PASSWORD})
        self.assertContains(response, "schon von einem anderen Konto")
        response = self.post({"action": "email", "email-new_email": "karl@example.org", "email-password": PASSWORD})
        self.assertContains(response, "bereits deine E-Mail-Adresse")

    def test_confirmation_fails_if_address_taken_meanwhile(self):
        token = make_email_change_token(self.user, "neu@example.org", self.tenant)
        User.objects.create_user("neu@example.org", PASSWORD)
        response = self.get(f"/account/email/{token}/")
        self.assertContains(response, "von einem anderen Konto verwendet", status_code=400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "karl@example.org")

    def test_invalid_or_foreign_tenant_token(self):
        self.assertEqual(self.get("/account/email/kaputt/").status_code, 400)
        token = make_email_change_token(self.user, "neu@example.org", self.other)
        self.assertEqual(self.get(f"/account/email/{token}/").status_code, 404)

    def test_old_link_invalid_after_another_change(self):
        token = make_email_change_token(self.user, "erst@example.org", self.tenant)
        User.objects.filter(pk=self.user.pk).update(email="zwischen@example.org")
        self.assertEqual(self.get(f"/account/email/{token}/").status_code, 400)

    def test_change_password_keeps_session_and_notifies(self):
        new = "ein-neues-passwort-42"
        response = self.post({
            "action": "password", "password-old_password": PASSWORD,
            "password-new_password1": new, "password-new_password2": new,
        })
        self.assertRedirects(response, "/account/profile/", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new))
        self.assertEqual(self.get("/account/profile/").status_code, 200)  # weiter angemeldet
        self.assertIn("Passwort deines Kontos wurde gerade geändert", mail.outbox[-1].body)

    def test_change_password_validation(self):
        response = self.post({
            "action": "password", "password-old_password": "falsch",
            "password-new_password1": "ein-neues-passwort-42", "password-new_password2": "anders-passwort-42",
        })
        self.assertContains(response, "Passwort ist nicht richtig")
        self.assertContains(response, "stimmen nicht überein")
        response = self.post({
            "action": "password", "password-old_password": PASSWORD,
            "password-new_password1": "123", "password-new_password2": "123",
        })
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
