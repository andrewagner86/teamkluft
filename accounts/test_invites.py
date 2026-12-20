from datetime import timedelta

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from backoffice.tests import BackofficeTestCase
from tenants.models import Tenant

from .models import InviteCode, Membership, ThrottleEvent, User, generate_invite_code
from .test_registration import host, registration_data


class InviteRegistrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.invite = InviteCode.objects.create(tenant=cls.tenant, code="eltern-2027")

    def post(self, data, sub="verein-a"):
        return self.client.post("/account/register/", data, headers={"host": host(sub)})

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

    def membership(self):
        return Membership.objects.get(user__email="lena@example.org")

    def test_code_is_stored_normalized(self):
        self.assertEqual(self.invite.code, "ELTERN-2027")
        self.assertRegex(generate_invite_code(), r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")

    def test_registration_with_code_is_active_immediately(self):
        response = self.post(registration_data(invite_code=" eltern-2027 "))
        self.assertRedirects(response, "/account/register/sent/", fetch_redirect_response=False)
        membership = self.membership()
        self.assertEqual(membership.status, Membership.Status.ACTIVE)
        self.assertEqual(membership.invite_code, self.invite)
        self.assertIsNotNone(membership.decided_at)

        # Bestätigungsmail kommt trotzdem, aber keine Freischaltungs-Bitte an den Verein
        link = mail.outbox[-1].body.split("/account/verify/")[1].split()[0]
        mail.outbox.clear()
        response = self.get(f"/account/verify/{link}")
        self.assertContains(response, "Dein Zugang ist aktiv")
        self.assertEqual(mail.outbox, [])

    def test_code_can_be_used_several_times(self):
        self.post(registration_data(invite_code="ELTERN-2027"))
        self.post(registration_data(email="tim@example.org", invite_code="ELTERN-2027"))
        self.assertEqual(self.invite.memberships.filter(status=Membership.Status.ACTIVE).count(), 2)

    def test_registration_without_code_stays_pending(self):
        self.post(registration_data())
        self.assertEqual(self.membership().status, Membership.Status.PENDING)
        self.assertIsNone(self.membership().invite_code)

    def test_wrong_expired_inactive_or_foreign_code_rejected(self):
        InviteCode.objects.create(tenant=self.tenant, code="ALT-2026", valid_until=timezone.localdate() - timedelta(days=1))
        InviteCode.objects.create(tenant=self.tenant, code="AUS-2027", is_active=False)
        InviteCode.objects.create(tenant=self.other, code="FREMD-2027")
        for code in ["FALSCH-1", "ALT-2026", "AUS-2027", "FREMD-2027"]:
            with self.subTest(code=code):
                response = self.post(registration_data(invite_code=code))
                self.assertContains(response, "ungültig oder abgelaufen")
        self.assertFalse(User.objects.filter(email="lena@example.org").exists())

    def test_code_valid_through_last_day(self):
        InviteCode.objects.filter(pk=self.invite.pk).update(valid_until=timezone.localdate())
        self.post(registration_data(invite_code="ELTERN-2027"))
        self.assertEqual(self.membership().status, Membership.Status.ACTIVE)

    def test_link_prefills_code(self):
        response = self.get("/account/register/?code=eltern-2027")
        self.assertContains(response, "Einladungscode erkannt")
        self.assertContains(response, 'value="eltern-2027"')

    def test_wrong_codes_are_throttled(self):
        for i in range(10):
            self.post(registration_data(invite_code=f"FALSCH-{i}"))
        self.assertEqual(ThrottleEvent.objects.filter(scope="invite_ip").count(), 10)
        response = self.post(registration_data(invite_code="ELTERN-2027"))
        self.assertContains(response, "Zu viele falsche Einladungscodes")
        self.assertFalse(User.objects.filter(email="lena@example.org").exists())

    def test_closed_registration_only_with_code(self):
        Tenant.objects.filter(pk=self.tenant.pk).update(registration_open=False)
        response = self.get("/account/register/")
        self.assertContains(response, "nur mit einem Einladungscode", status_code=403)
        response = self.get("/account/register/?code=falsch-1")
        self.assertContains(response, "ungültig oder abgelaufen", status_code=403)
        self.assertEqual(self.post(registration_data()).status_code, 403)

        response = self.get("/account/register/?code=ELTERN-2027")
        self.assertContains(response, "Einladungscode erkannt")
        self.post(registration_data(invite_code="ELTERN-2027"))
        self.assertEqual(self.membership().status, Membership.Status.ACTIVE)


class InviteBackofficeTests(BackofficeTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_customer_cannot_manage_codes(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.get("/manage/members/invites/").status_code, 403)

    def test_create_with_generated_code(self):
        response = self.post("/manage/members/invites/", {"label": "Elternabend", "is_active": "on"})
        self.assertRedirects(response, "/manage/members/invites/", fetch_redirect_response=False)
        invite = InviteCode.objects.get(tenant=self.a)
        self.assertRegex(invite.code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertEqual(invite.created_by, self.admin)

        response = self.get("/manage/members/invites/")
        self.assertContains(response, invite.code)
        self.assertContains(response, f"/account/register/?code={invite.code}")
        self.assertContains(response, "unbegrenzt gültig")

    def test_create_own_code_with_end_date(self):
        self.post("/manage/members/invites/", {"code": "sommer fest", "valid_until": "2027-08-31", "is_active": "on"})
        invite = InviteCode.objects.get(tenant=self.a)
        self.assertEqual((invite.code, str(invite.valid_until)), ("SOMMERFEST", "2027-08-31"))

    def test_code_must_be_unique_per_tenant_and_long_enough(self):
        InviteCode.objects.create(tenant=self.a, code="DOPPELT-1")
        InviteCode.objects.create(tenant=self.b, code="ANDERER-1")
        response = self.post("/manage/members/invites/", {"code": "doppelt-1"})
        self.assertContains(response, "gibt es schon")
        response = self.post("/manage/members/invites/", {"code": "kurz"})
        self.assertContains(response, "mindestens 6 Zeichen")
        self.post("/manage/members/invites/", {"code": "ANDERER-1"})
        self.assertTrue(InviteCode.objects.filter(tenant=self.a, code="ANDERER-1").exists())

    def test_edit_deactivates_code(self):
        invite = InviteCode.objects.create(tenant=self.a, code="ELTERN-2027")
        self.post(f"/manage/members/invites/{invite.pk}/", {"code": "ELTERN-2027"})
        invite.refresh_from_db()
        self.assertFalse(invite.is_active)
        self.assertContains(self.get("/manage/members/invites/"), "deaktiviert")

    def test_codes_of_other_tenant_are_hidden(self):
        foreign = InviteCode.objects.create(tenant=self.b, code="FREMD-2027")
        self.assertNotContains(self.get("/manage/members/invites/"), "FREMD-2027")
        self.assertEqual(self.get(f"/manage/members/invites/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.post(f"/manage/members/invites/{foreign.pk}/delete/").status_code, 404)

    def test_delete_only_unused_codes(self):
        unused = InviteCode.objects.create(tenant=self.a, code="UNBENUTZT")
        used = InviteCode.objects.create(tenant=self.a, code="BENUTZT-1")
        self.customer_membership.invite_code = used
        self.customer_membership.save()

        self.post(f"/manage/members/invites/{unused.pk}/delete/")
        self.assertFalse(InviteCode.objects.filter(pk=unused.pk).exists())
        self.get("/manage/members/invites/")  # Meldung vom ersten Löschen abholen
        self.post(f"/manage/members/invites/{used.pk}/delete/")
        self.assertTrue(InviteCode.objects.filter(pk=used.pk).exists())
        self.assertContains(self.get("/manage/members/invites/"), "Deaktiviere ihn stattdessen")

    def test_member_list_shows_code(self):
        used = InviteCode.objects.create(tenant=self.a, code="BENUTZT-1")
        Membership.objects.filter(pk=self.customer_membership.pk).update(invite_code=used)
        self.assertContains(self.get("/manage/members/?status=active"), "mit Einladungscode BENUTZT-1")
