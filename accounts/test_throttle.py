from datetime import timedelta

from django.conf import settings
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from tenants.models import Tenant

from . import throttle
from .models import Membership, ThrottleEvent, User
from .test_registration import registration_data

PASSWORD = "ein-sicheres-passwort"


def host(sub="verein-a"):
    return f"{sub}.{settings.BASE_DOMAIN}"


class ThrottleTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.user = User.objects.create_user("max@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(user=cls.user, tenant=cls.tenant, status=Membership.Status.ACTIVE)

    def post(self, path, data, ip="203.0.113.5", **headers):
        return self.client.post(path, data, headers={"host": host(), **headers}, REMOTE_ADDR=ip)

    def login(self, password, email="max@example.org", ip="203.0.113.5"):
        return self.post("/account/login/", {"username": email, "password": password}, ip=ip)

    def fail(self, times, **kwargs):
        for _ in range(times):
            self.login("falsch-falsch", **kwargs)


class LoginThrottleTests(ThrottleTestCase):
    def test_locked_after_five_failures_even_with_correct_password(self):
        self.fail(5)
        response = self.login(PASSWORD)
        self.assertContains(response, "Zu viele fehlgeschlagene Anmeldeversuche")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_four_failures_still_allow_login_and_success_resets(self):
        self.fail(4)
        self.assertEqual(self.login(PASSWORD).status_code, 302)
        self.client.logout()
        self.fail(4)
        self.assertEqual(self.login(PASSWORD).status_code, 302)

    def test_lock_expires(self):
        self.fail(5)
        ThrottleEvent.objects.update(created_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self.login(PASSWORD).status_code, 302)

    def test_other_ip_is_not_locked_by_single_ip_lock(self):
        self.fail(5)
        self.assertEqual(self.login(PASSWORD, ip="198.51.100.7").status_code, 302)

    def test_account_locked_after_distributed_attack(self):
        for i in range(20):
            self.login("falsch-falsch", ip=f"198.51.100.{i}")
        response = self.login(PASSWORD, ip="192.0.2.1")
        self.assertContains(response, "Zu viele fehlgeschlagene Anmeldeversuche")

    def test_unknown_accounts_are_throttled_too(self):
        self.fail(5, email="gibts-nicht@example.org")
        response = self.login("egal-egal", email="gibts-nicht@example.org")
        self.assertContains(response, "Zu viele fehlgeschlagene Anmeldeversuche")

    def test_ip_locked_after_trying_many_accounts(self):
        for i in range(30):
            self.login("falsch-falsch", email=f"user{i}@example.org")
        response = self.login(PASSWORD)
        self.assertContains(response, "Zu viele fehlgeschlagene Anmeldeversuche")

    def test_message_names_waiting_time(self):
        self.fail(5)
        self.assertContains(self.login(PASSWORD), "in 15 Minuten erneut")

    def test_old_events_are_cleaned_up(self):
        ThrottleEvent.objects.create(scope="login_ip", key="x")
        ThrottleEvent.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.fail(1)
        self.assertFalse(ThrottleEvent.objects.filter(key="x").exists())


class AdminLoginThrottleTests(ThrottleTestCase):
    def test_system_admin_login_is_throttled(self):
        User.objects.create_superuser("root@example.org", PASSWORD)
        admin_host = f"{settings.SYSTEM_SUBDOMAIN}.{settings.BASE_DOMAIN}"
        for _ in range(5):
            self.client.post("/login/", {"username": "root@example.org", "password": "falsch"}, headers={"host": admin_host})
        response = self.client.post(
            "/login/", {"username": "root@example.org", "password": PASSWORD}, headers={"host": admin_host}
        )
        self.assertContains(response, "Zu viele fehlgeschlagene Anmeldeversuche")


class MailThrottleTests(ThrottleTestCase):
    def test_password_reset_mails_limited_per_address(self):
        for _ in range(5):
            response = self.post("/account/password/reset/", {"email": "max@example.org"})
            self.assertRedirects(response, "/account/password/reset/sent/", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 3)

    def test_resend_verification_limited(self):
        User.objects.filter(pk=self.user.pk).update(email_verified_at=None)
        for _ in range(5):
            self.post("/account/verify/", {"email": "max@example.org"})
        self.assertEqual(len(mail.outbox), 3)

    def test_already_registered_mail_limited(self):
        for _ in range(5):
            self.post("/account/register/", registration_data(email="max@example.org"))
        self.assertEqual(len(mail.outbox), 3)

    def test_registrations_limited_per_ip(self):
        for i in range(10):
            self.post("/account/register/", registration_data(email=f"neu{i}@example.org"))
        response = self.post("/account/register/", registration_data(email="neu-x@example.org"))
        self.assertEqual(response.status_code, 429)
        self.assertFalse(User.objects.filter(email="neu-x@example.org").exists())


class ClientIpTests(TestCase):
    def request(self, remote="10.0.0.1", forwarded=None):
        meta = {"REMOTE_ADDR": remote}
        if forwarded:
            meta["HTTP_X_FORWARDED_FOR"] = forwarded
        return RequestFactory().get("/", **meta)

    def test_forwarded_header_ignored_without_trusted_proxy(self):
        self.assertEqual(throttle.client_ip(self.request(forwarded="1.2.3.4")), "10.0.0.1")

    @override_settings(TRUSTED_PROXIES=1)
    def test_last_forwarded_entry_with_one_proxy(self):
        # Der Besucher kann einen eigenen Eintrag voranstellen, zählt aber nur der vom Proxy angehängte
        self.assertEqual(throttle.client_ip(self.request(forwarded="6.6.6.6, 1.2.3.4")), "1.2.3.4")

    def test_ipv6_grouped_by_network(self):
        self.assertEqual(throttle.client_ip(self.request("2001:db8:1:2:3:4:5:6")), "2001:db8:1:2::/64")
