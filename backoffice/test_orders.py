from datetime import timedelta

from django.utils import timezone

from orders.models import Order, OrderRound
from orders.tests import OrderTestCase, host
from tenants.context import tenant_context

# Leeres Abholtermin-Formset, wie es der Browser mitschickt
NO_PICKUP = {"pickup-TOTAL_FORMS": "0", "pickup-INITIAL_FORMS": "0"}


class RoundAdminTests(OrderTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_create_round_as_draft(self):
        start = timezone.localtime() + timedelta(days=30)
        response = self.post(
            "/manage/rounds/new/",
            {
                **NO_PICKUP,
                "name": "Herbst 2027",
                "starts_at": start.strftime("%Y-%m-%dT%H:%M"),
                "ends_at": (start + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M"),
                "products": [self.shirt.pk],
                "note": "Lieferung vor den Ferien",
            },
        )
        order_round = OrderRound.all_objects.get(name="Herbst 2027")
        self.assertRedirects(response, f"/manage/rounds/{order_round.pk}/", fetch_redirect_response=False)
        self.assertEqual(order_round.status, OrderRound.Status.DRAFT)
        self.assertEqual(order_round.tenant, self.tenant)
        self.assertEqual(list(order_round.products.all()), [self.shirt])

    def test_end_before_start_rejected(self):
        start = timezone.localtime()
        response = self.post(
            "/manage/rounds/new/",
            {
                **NO_PICKUP,
                "name": "Falsch",
                "starts_at": start.strftime("%Y-%m-%dT%H:%M"),
                "ends_at": (start - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
            },
        )
        self.assertContains(response, "nach dem Beginn")

    def test_second_open_round_rejected_with_message(self):
        now = timezone.now()
        with tenant_context(self.tenant):
            second = OrderRound.objects.create(name="Herbst", starts_at=now, ends_at=now + timedelta(days=3))
        response = self.client.post(f"/manage/rounds/{second.pk}/open/", headers={"host": host()}, follow=True)
        self.assertContains(response, "bereits eine andere Sammelbestellung offen")
        second.refresh_from_db()
        self.assertEqual(second.status, OrderRound.Status.DRAFT)

    def test_status_chain(self):
        for action, status in [
            ("close", "closed"),
            ("mark_ordered", "ordered"),
            ("mark_delivered", "delivered"),
            ("complete", "completed"),
        ]:
            self.post(f"/manage/rounds/{self.order_round.pk}/{action}/")
            self.order_round.refresh_from_db()
            self.assertEqual(self.order_round.status, status)

    def test_detail_counts_only_submitted_orders(self):
        self.client.force_login(self.user)
        self.add(product=self.shirt, quantity=2)
        self.post(f"/orders/{self.order(self.user).pk}/submit/")
        self.client.force_login(self.other_user)
        self.add(product=self.shirt, quantity=5)  # bleibt Warenkorb

        self.client.force_login(self.admin)
        response = self.get(f"/manage/rounds/{self.order_round.pk}/")
        self.assertEqual(response.context["counts"][Order.Status.SUBMITTED], 1)
        self.assertEqual(response.context["counts"][Order.Status.DRAFT], 1)
        self.assertEqual([row["quantity"] for row in response.context["summary"]], [2])
        self.assertContains(response, "30,00 €")
        self.assertContains(response, "Karl")

    def test_admin_order_detail(self):
        self.client.force_login(self.user)
        self.add(name="Tim")
        order = self.order(self.user)
        self.client.force_login(self.admin)
        response = self.get(f"/manage/orders/{order.pk}/")
        self.assertContains(response, "TIM")
        self.assertContains(response, "preview.png")

    def test_foreign_round_not_accessible(self):
        now = timezone.now()
        with tenant_context(self.other):
            foreign = OrderRound.objects.create(name="Fremd", starts_at=now, ends_at=now + timedelta(days=1))
        self.assertEqual(self.get(f"/manage/rounds/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.post(f"/manage/rounds/{foreign.pk}/open/").status_code, 404)

    def test_customer_forbidden(self):
        self.client.force_login(self.user)
        self.assertEqual(self.get("/manage/rounds/").status_code, 403)

    def test_delete_draft_round(self):
        now = timezone.now()
        with tenant_context(self.tenant):
            draft = OrderRound.objects.create(name="Entwurf", starts_at=now, ends_at=now + timedelta(days=1))
        self.post(f"/manage/rounds/{draft.pk}/delete/")
        self.assertFalse(OrderRound.all_objects.filter(pk=draft.pk).exists())
        # Offene Runde lässt sich nicht löschen
        self.post(f"/manage/rounds/{self.order_round.pk}/delete/")
        self.assertTrue(OrderRound.all_objects.filter(pk=self.order_round.pk).exists())

    def test_pages_render(self):
        for path in ["/manage/rounds/", "/manage/rounds/new/", f"/manage/rounds/{self.order_round.pk}/edit/"]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path).status_code, 200)
