from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from tests.helpers import create_admin

PASSWORD = "ein-sicheres-passwort"


class LoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_admin()
        cls.user = User.objects.create_user(
            "Max@Example.org", PASSWORD, first_name="Max", email_verified_at=timezone.now(), status=User.Status.ACTIVE
        )

    def login(self, email="max@example.org"):
        return self.client.post("/account/login/", {"username": email, "password": PASSWORD})

    def set_status(self, status):
        User.objects.filter(pk=self.user.pk).update(status=status)

    def test_email_is_normalized(self):
        self.assertEqual(self.user.email, "max@example.org")

    def test_login_when_approved(self):
        response = self.login(email="MAX@example.org")
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/"), "Abmelden")

    def test_login_while_pending_fails(self):
        self.set_status(User.Status.PENDING)
        self.assertContains(self.login(), "wartet noch auf die Freischaltung")

    def test_login_when_rejected_or_blocked_fails(self):
        self.set_status(User.Status.REJECTED)
        self.assertContains(self.login(), "wurde abgelehnt")
        self.set_status(User.Status.BLOCKED)
        self.assertContains(self.login(), "ist gesperrt")

    def test_blocking_ends_running_session(self):
        self.login()
        self.set_status(User.Status.BLOCKED)
        response = self.client.get("/")
        self.assertContains(response, "Sitzung wurde beendet")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_unverified_email_cannot_log_in(self):
        self.user.email_verified_at = None
        self.user.save()
        response = self.login()
        self.assertContains(response, "bestätige zuerst deine E-Mail-Adresse")
        self.assertContains(response, 'href="/account/verify/"')  # Link wird nicht maskiert

    def test_wrong_password(self):
        response = self.client.post("/account/login/", {"username": "max@example.org", "password": "falsch"})
        self.assertContains(response, "E-Mail oder Passwort ist falsch")


class SuperuserTests(TestCase):
    def test_createsuperuser_is_approved_shop_admin(self):
        call_command("createsuperuser", email="chef@example.org", interactive=False, verbosity=0)
        user = User.objects.get(email="chef@example.org")
        self.assertTrue(user.is_superuser and user.is_staff)
        self.assertTrue(user.email_verified)
        self.assertTrue(user.is_shop_admin)

    def test_superuser_reaches_shop_management_and_system_admin(self):
        user = User.objects.create_superuser("chef@example.org", PASSWORD)
        self.client.force_login(user)
        self.assertEqual(self.client.get("/manage/members/").status_code, 200)
        self.assertEqual(self.client.get("/admin/").status_code, 200)

    def test_system_admin_not_affected_by_shop_status(self):
        user = User.objects.create_superuser("chef@example.org", PASSWORD, status=User.Status.BLOCKED)
        self.client.force_login(user)
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.assertEqual(self.client.get("/manage/members/").status_code, 302)  # im Shop abgemeldet

    def test_admin_logout_goes_to_shop(self):
        self.client.force_login(User.objects.create_superuser("chef@example.org", PASSWORD))
        response = self.client.post("/admin/logout/")
        self.assertRedirects(response, "/", fetch_redirect_response=False)

    def test_account_created_in_admin_is_verified_and_approved(self):
        self.client.force_login(User.objects.create_superuser("chef@example.org", PASSWORD))
        response = self.client.post(
            "/admin/accounts/user/add/",
            {"email": "neu@example.org", "password1": PASSWORD, "password2": PASSWORD, "role": "admin",
             "usable_password": "true"},
        )
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email="neu@example.org")
        self.assertTrue(user.email_verified)
        self.assertTrue(user.is_shop_admin)
