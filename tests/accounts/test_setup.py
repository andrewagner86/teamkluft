"""Einrichtung eines neuen Shops: erstes Admin-Konto über /setup/ mit Einrichtungscode."""

import io
import re

from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts import setup
from accounts.models import User
from shop.models import ShopSettings

PASSWORD = "Vorstand-Passwort-1"


class SetupTestCase(TestCase):
    def data(self, **overrides):
        return {
            "code": setup.code(), "shop_name": "TSV Neustadt", "first_name": "Vera", "last_name": "Vorstand",
            "email": "Vorstand@Verein.example", "password1": PASSWORD, "password2": PASSWORD, **overrides,
        }


class CodeTests(TestCase):
    def test_format_and_check(self):
        code = setup.code()
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertEqual(code, setup.code())  # in jedem Worker gleich
        self.assertTrue(setup.check(code.lower().replace("-", " ")))
        self.assertFalse(setup.check("AAAA-AAAA-AAAA"))
        self.assertFalse(setup.check(""))

    def test_depends_on_secret_key(self):
        with override_settings(SECRET_KEY="ein-anderer-schluessel"):
            other = setup.code()
        self.assertNotEqual(other, setup.code())


class RedirectTests(SetupTestCase):
    def test_entry_pages_lead_to_setup_without_admin(self):
        for url in ("/", "/account/login/", "/account/register/"):
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), "/setup/")
        # Ein Besteller allein zählt nicht als eingerichtet
        User.objects.create_user("anna@example.org", PASSWORD, status=User.Status.ACTIVE)
        self.assertRedirects(self.client.get("/"), "/setup/")

    def test_no_setup_once_an_admin_exists(self):
        User.objects.create_superuser("admin@example.org", PASSWORD)
        self.assertRedirects(self.client.get("/setup/"), "/")
        self.assertEqual(self.client.get("/account/login/").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        response = self.client.post("/setup/", self.data())
        self.assertRedirects(response, "/")
        self.assertEqual(User.objects.count(), 1)


class SetupPageTests(SetupTestCase):
    def test_page(self):
        page = self.client.get("/setup/")
        self.assertContains(page, "Shop einrichten")
        self.assertContains(page, "docker compose logs web")
        self.assertNotContains(page, setup.code())  # der Code steht nur im Log

    def test_creates_admin_and_logs_in(self):
        response = self.client.post("/setup/", self.data())
        self.assertRedirects(response, "/manage/settings/")
        user = User.objects.get()
        self.assertEqual((user.email, user.first_name, user.last_name), ("vorstand@verein.example", "Vera", "Vorstand"))
        self.assertTrue(user.is_shop_admin and user.is_superuser and user.is_staff and user.email_verified)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
        shop = ShopSettings.load()
        self.assertEqual((shop.name, shop.contact_email), ("TSV Neustadt", "vorstand@verein.example"))
        self.assertRedirects(self.client.get("/setup/"), "/")

    def test_existing_registration_becomes_admin(self):
        User.objects.create_user("vorstand@verein.example", "altes-Passwort-99", first_name="V")
        self.client.post("/setup/", self.data())
        user = User.objects.get()
        self.assertTrue(user.is_shop_admin and user.email_verified)
        self.assertTrue(user.check_password(PASSWORD))

    def test_wrong_code_is_counted(self):
        for _ in range(10):
            response = self.client.post("/setup/", self.data(code="AAAA-AAAA-AAAA"))
            self.assertContains(response, "Der Einrichtungscode stimmt nicht.", status_code=400)
        response = self.client.post("/setup/", self.data())  # auch der richtige Code wird jetzt abgelehnt
        self.assertContains(response, "Zu viele falsche Einrichtungscodes", status_code=400)
        self.assertFalse(User.objects.exists())

    def test_invalid_password(self):
        response = self.client.post("/setup/", self.data(password2="anders-Passwort-2"))
        self.assertContains(response, "Die Passwörter stimmen nicht überein.", status_code=400)
        response = self.client.post("/setup/", self.data(password1="kurz", password2="kurz"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.exists())


class SetupCodeCommandTests(TestCase):
    def run_command(self):
        out = io.StringIO()
        call_command("setup_code", stdout=out)
        return out.getvalue()

    @override_settings(DEBUG=False, SHOP_DOMAIN="shop.verein.example")
    def test_prints_code_until_admin_exists(self):
        output = self.run_command()
        self.assertIn(setup.code(), output)
        self.assertIn("https://shop.verein.example/setup/", output)
        User.objects.create_superuser("admin@example.org", PASSWORD)
        output = self.run_command()
        self.assertNotIn(setup.code(), output)
        self.assertIn("eingerichtet", output)

    @override_settings(DEBUG=True, SHOP_DOMAIN="localhost")
    def test_local_url_with_port(self):
        self.assertTrue(re.search(r"http://localhost:\d+/setup/", self.run_command()))
