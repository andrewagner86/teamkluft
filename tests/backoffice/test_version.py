from django.test import override_settings

from .base import BackofficeTestCase


@override_settings(TEAMKLUFT_VERSION="0.3.1")
class VersionTests(BackofficeTestCase):
    """Die Verwaltung zeigt, welche Teamkluft-Version läuft (beim Bauen des Images gesetzt)."""

    def test_version_in_backoffice(self):
        self.client.force_login(self.admin)
        self.assertContains(self.get("/manage/members/"), "Teamkluft 0.3.1")

    def test_not_shown_in_shop(self):
        self.client.force_login(self.customer)
        self.assertNotContains(self.get("/"), "0.3.1")
