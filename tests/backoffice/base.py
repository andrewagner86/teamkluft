"""Gemeinsame Ausgangslage für Tests der Verwaltung."""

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
