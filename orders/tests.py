import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import ImageFont

from accounts.models import Membership, User
from catalog.models import (
    Attribute,
    AttributeValue,
    Font,
    PersonalizationColor,
    PersonalizationField,
    Product,
    ProductOption,
    Supplier,
)
from catalog.services import sync_variants, variant_key
from tenants.context import tenant_context
from tenants.models import Tenant

from .models import Order, OrderItem, OrderRound
from .services import transition_round

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")


def host(sub="verein-a"):
    return f"{sub}.{settings.BASE_DOMAIN}"


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class OrderTestCase(TestCase):
    """Verein A mit offener Sammelbestellung und einer Jacke in Rot/Blau (Blau +2 €) mit Namensfeld (+5 €)."""

    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.user = User.objects.create_user("kunde@example.org", PASSWORD, first_name="Karl", email_verified_at=timezone.now())
        Membership.objects.create(user=cls.user, tenant=cls.tenant, status=Membership.Status.ACTIVE)
        cls.other_user = User.objects.create_user("andere@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(user=cls.other_user, tenant=cls.tenant, status=Membership.Status.ACTIVE)
        cls.admin = User.objects.create_user("admin@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(
            user=cls.admin, tenant=cls.tenant, role=Membership.Role.ADMIN, status=Membership.Status.ACTIVE
        )

        now = timezone.now()
        with tenant_context(cls.tenant):
            supplier = Supplier.objects.create(name="Sport GmbH")
            cls.color = Attribute.objects.create(name="Farbe")
            cls.red = AttributeValue.objects.create(attribute=cls.color, value="Rot")
            cls.blue = AttributeValue.objects.create(attribute=cls.color, value="Blau")
            cls.product = Product.objects.create(
                name="Jacke", supplier=supplier, base_price=Decimal("40.00"), supplier_sku="J-1"
            )
            ProductOption.objects.create(product=cls.product, value=cls.red)
            ProductOption.objects.create(product=cls.product, value=cls.blue, surcharge=Decimal("2.00"))
            sync_variants(cls.product)
            cls.font = Font(name="Schrift")
            cls.font.file.save("schrift.ttf", ContentFile(ImageFont.load_default(20).font_bytes), save=False)
            cls.font.save()
            cls.shirt = Product.objects.create(name="Shirt", supplier=supplier, base_price=Decimal("15.00"))
            sync_variants(cls.shirt)
            cls.order_round = OrderRound.objects.create(
                name="Frühjahr", starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=7),
                status=OrderRound.Status.OPEN,
            )
        cls.field = PersonalizationField.objects.create(
            product=cls.product, font=cls.font, label="Name", surcharge=Decimal("5.00"), max_length=10,
        )
        PersonalizationColor.objects.create(field=cls.field, name="Weiß", hex="#ffffff")
        PersonalizationColor.objects.create(field=cls.field, name="Gelb", hex="#ffff00", sort_order=1)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.user)

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

    def post(self, path, data=None, sub="verein-a"):
        return self.client.post(path, data or {}, headers={"host": host(sub)})

    def add(self, value=None, name="", color="", quantity=1, product=None):
        product = product or self.product
        data = {"quantity": quantity}
        if product == self.product:
            data[f"attr_{self.color.pk}"] = (value or self.red).pk
            data[f"pers_{self.field.pk}"] = name
            data[f"pers_{self.field.pk}_color"] = color
        return self.post(f"/cart/add/{product.pk}/", data)

    def order(self, user=None):
        """Die zuletzt angelegte Bestellung (oder der Warenkorb) des Kontos in der Runde."""
        return Order.all_objects.filter(order_round=self.order_round, user=user or self.user).latest("pk")

    def set_deadline_passed(self):
        OrderRound.all_objects.filter(pk=self.order_round.pk).update(ends_at=timezone.now() - timedelta(minutes=1))


class AddToCartTests(OrderTestCase):
    def test_add_creates_draft_order_with_price_snapshot(self):
        response = self.add(value=self.blue, quantity=2)
        self.assertRedirects(response, "/cart/", fetch_redirect_response=False)
        order = self.order()
        self.assertEqual(order.status, Order.Status.DRAFT)
        item = order.items.get()
        self.assertEqual((item.product_name, item.variant_label, item.supplier_sku), ("Jacke", "Blau", "J-1"))
        self.assertEqual(item.unit_price, Decimal("42.00"))
        self.assertEqual(item.quantity, 2)
        self.assertEqual(item.total, Decimal("84.00"))

    def test_cart_count_in_header(self):
        self.add(quantity=3)
        self.assertContains(self.get("/"), '<span class="badge">3</span>', html=True)

    def test_personalization_is_normalized_and_priced(self):
        self.add(name="  jörg ", color="#FFFF00")
        item = self.order().items.get()
        personalization = item.personalizations.get()
        self.assertEqual(personalization.text, "JÖRG")
        self.assertEqual((personalization.color_name, personalization.color_hex), ("Gelb", "#ffff00"))
        self.assertEqual(item.personalization_price, Decimal("5.00"))
        self.assertEqual(item.price_each, Decimal("45.00"))

    def test_unknown_color_falls_back_to_first(self):
        self.add(name="Tim", color="#123456")
        self.assertEqual(self.order().items.get().personalizations.get().color_name, "Weiß")

    def test_invalid_personalization_shows_error_and_keeps_input(self):
        response = self.add(name="Tim17")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Nicht erlaubte Zeichen", status_code=400)
        self.assertContains(response, 'value="Tim17"', status_code=400)
        self.assertFalse(OrderItem.objects.exists())

    def test_missing_attribute(self):
        response = self.post(f"/cart/add/{self.product.pk}/", {"quantity": 1})
        self.assertContains(response, "Bitte alle Merkmale auswählen", status_code=400)

    def test_unavailable_variant(self):
        self.product.variants.filter(key=str(self.red.pk)).update(is_available=False)
        response = self.add(value=self.red)
        self.assertContains(response, "nicht lieferbar", status_code=400)

    def test_invalid_quantity(self):
        response = self.add(quantity=0)
        self.assertContains(response, "Menge zwischen 1 und 20", status_code=400)

    def test_product_without_attributes(self):
        self.add(product=self.shirt)
        item = self.order().items.get()
        self.assertEqual(item.variant_label, "")
        self.assertEqual(item.unit_price, Decimal("15.00"))

    def test_no_open_round(self):
        OrderRound.all_objects.filter(pk=self.order_round.pk).update(status=OrderRound.Status.CLOSED)
        self.assertContains(self.add(), "keine Sammelbestellung", status_code=400)
        self.assertContains(self.get(f"/products/{self.product.pk}/"), "sobald eine Sammelbestellung läuft")

    def test_deadline_passed(self):
        self.set_deadline_passed()
        self.assertEqual(self.add().status_code, 400)
        self.assertNotContains(self.get(f"/products/{self.product.pk}/"), "In den Warenkorb")

    def test_product_not_in_round_selection(self):
        self.order_round.products.set([self.shirt])
        self.assertContains(self.add(), "nicht bestellbar", status_code=400)
        self.assertContains(self.get(f"/products/{self.product.pk}/"), "nicht bestellbar")
        self.assertEqual(self.add(product=self.shirt).status_code, 302)

    def test_product_page_shows_order_form(self):
        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, "In den Warenkorb")
        self.assertContains(response, f'name="attr_{self.color.pk}"')
        self.assertContains(response, f'name="pers_{self.field.pk}"')

    def test_price_snapshot_survives_price_change(self):
        self.add()
        Product.all_objects.filter(pk=self.product.pk).update(base_price=Decimal("99.00"))
        self.assertEqual(self.order().items.get().unit_price, Decimal("40.00"))


class SubmitAndChangeTests(OrderTestCase):
    def test_submit_requires_spelling_confirmation_with_personalization(self):
        self.add(name="Tim")
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.DRAFT)

    def test_submit_sends_confirmation(self):
        self.add(name="Tim")
        order = self.order()
        response = self.post(f"/orders/{order.pk}/submit/", {"confirm_spelling": "1", "comment": "Danke"})
        self.assertRedirects(response, f"/orders/{order.pk}/", fetch_redirect_response=False)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SUBMITTED)
        self.assertEqual(order.comment, "Danke")
        self.assertIsNotNone(order.submitted_at)
        message = mail.outbox[-1]
        self.assertEqual(message.to, ["kunde@example.org"])
        self.assertIn("Frühjahr", message.subject)
        self.assertIn("Name: TIM (Weiß)", message.body)
        self.assertIn("45,00 €", message.body)
        self.assertIn(f"http://{host()}/orders/{order.pk}/", message.body)

    def test_submit_without_personalization_needs_no_confirmation(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SUBMITTED)

    def test_submit_empty_cart(self):
        order = Order.all_objects.create(order_round=self.order_round, user=self.user, tenant=self.tenant)
        self.post(f"/orders/{order.pk}/submit/")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.DRAFT)

    def test_update_and_delete_item(self):
        self.add()
        item = self.order().items.get()
        self.post(f"/cart/items/{item.pk}/", {"quantity": 4})
        item.refresh_from_db()
        self.assertEqual(item.quantity, 4)
        self.post(f"/cart/items/{item.pk}/", {"quantity": 50})
        item.refresh_from_db()
        self.assertEqual(item.quantity, 4)
        self.post(f"/cart/items/{item.pk}/delete/")
        self.assertFalse(OrderItem.objects.exists())

    def test_adding_after_submit_starts_a_new_order(self):
        self.add(product=self.shirt)
        first = self.order()
        self.post(f"/orders/{first.pk}/submit/")
        response = self.get("/cart/")
        self.assertContains(response, "Dein Warenkorb ist leer")
        self.assertContains(response, f"Bestellung Nr. {first.pk}")
        self.assertNotContains(response, 'class="badge"')

        self.add(product=self.shirt, quantity=2)
        second = self.order()
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(second.status, Order.Status.DRAFT)
        self.assertEqual(first.items.count(), 1)
        self.assertContains(self.get("/cart/"), '<span class="badge">2</span>')

        self.post(f"/orders/{second.pk}/submit/")
        submitted = Order.all_objects.filter(user=self.user, status=Order.Status.SUBMITTED)
        self.assertEqual(submitted.count(), 2)
        self.assertIn(f"Bestellung Nr. {second.pk}", mail.outbox[-1].subject)
        response = self.get("/orders/")
        self.assertContains(response, f"Bestellung Nr. {first.pk}")
        self.assertContains(response, f"Bestellung Nr. {second.pk}")

    def test_only_one_cart_per_round(self):
        self.add(product=self.shirt)
        self.add(product=self.shirt)
        self.assertEqual(Order.all_objects.filter(user=self.user, status=Order.Status.DRAFT).count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.all_objects.create(order_round=self.order_round, user=self.user, tenant=self.tenant)

    def test_change_submitted_order_on_its_page(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        response = self.get(f"/orders/{order.pk}/")
        self.assertContains(response, 'name="quantity"')
        item = order.items.get()
        response = self.post(f"/cart/items/{item.pk}/", {"quantity": 3})
        self.assertRedirects(response, f"/orders/{order.pk}/", fetch_redirect_response=False)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 3)

    def test_submitted_order_cannot_be_submitted_again(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        mail.outbox.clear()
        self.post(f"/orders/{order.pk}/submit/")
        self.assertEqual(mail.outbox, [])

    def test_removing_last_item_cancels_submitted_order(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        self.post(f"/cart/items/{order.items.get().pk}/delete/")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertIn("storniert", mail.outbox[-1].subject)

    def test_cancel_and_order_again(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        self.post(f"/orders/{order.pk}/cancel/")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.add(product=self.shirt)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(self.order().status, Order.Status.DRAFT)
        self.assertNotEqual(self.order().pk, order.pk)

    def test_no_changes_after_deadline(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        item = order.items.get()
        self.set_deadline_passed()

        self.post(f"/cart/items/{item.pk}/", {"quantity": 5})
        self.post(f"/cart/items/{item.pk}/delete/")
        self.post(f"/orders/{order.pk}/cancel/")
        item.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(item.quantity, 1)
        self.assertEqual(order.status, Order.Status.SUBMITTED)
        self.assertContains(self.get(f"/orders/{order.pk}/"), "Bestellschluss ist erreicht")

    def test_other_users_order_not_accessible(self):
        self.client.force_login(self.other_user)
        self.add(product=self.shirt)
        foreign = self.order(self.other_user)
        foreign_item = foreign.items.get()
        self.client.force_login(self.user)
        self.assertEqual(self.get(f"/orders/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.post(f"/orders/{foreign.pk}/cancel/").status_code, 404)
        self.assertEqual(self.post(f"/cart/items/{foreign_item.pk}/delete/").status_code, 404)
        self.assertTrue(OrderItem.objects.filter(pk=foreign_item.pk).exists())

    def test_my_orders_lists_only_submitted_and_cancelled(self):
        self.add(product=self.shirt)
        self.assertContains(self.get("/orders/"), "noch nichts bestellt")
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        self.assertContains(self.get("/orders/"), f"Bestellung Nr. {order.pk}")

    def test_cart_page_warns_if_not_submitted(self):
        self.add(name="Tim")
        response = self.get("/cart/")
        self.assertContains(response, "nicht abgeschickt")
        self.assertContains(response, "Schreibweise aller Namen")


class PreviewTests(OrderTestCase):
    def test_preview_for_owner_and_admin_only(self):
        self.add(name="Tim")
        personalization = self.order().items.get().personalizations.get()
        url = f"/orders/personalizations/{personalization.pk}/preview.png"
        response = self.get(url)
        self.assertEqual(response["Content-Type"], "image/png")
        self.client.force_login(self.other_user)
        self.assertEqual(self.get(url).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.get(url).status_code, 200)


class CatalogProtectionTests(OrderTestCase):
    def test_ordered_variant_kept_as_unavailable(self):
        self.add(value=self.blue)
        ProductOption.objects.filter(product=self.product, value=self.blue).delete()
        sync_variants(self.product)
        blue = self.product.variants.get(key=variant_key([self.blue.pk]))
        self.assertFalse(blue.is_available)

    def test_ordered_product_cannot_be_deleted(self):
        self.add()
        with self.assertRaises(ProtectedError):
            self.product.delete()


class RoundRulesTests(OrderTestCase):
    def test_only_one_open_round_per_tenant_in_database(self):
        now = timezone.now()
        with tenant_context(self.tenant), self.assertRaises(IntegrityError), transaction.atomic():
            OrderRound.objects.create(name="Zweite", starts_at=now, ends_at=now + timedelta(days=1), status="open")
        with tenant_context(self.other):
            OrderRound.objects.create(name="Andere", starts_at=now, ends_at=now + timedelta(days=1), status="open")

    def test_transition_rules(self):
        now = timezone.now()
        with tenant_context(self.tenant):
            second = OrderRound.objects.create(name="Herbst", starts_at=now, ends_at=now + timedelta(days=3))
            with self.assertRaisesMessage(ValidationError, "bereits eine andere"):
                transition_round(second, "open")
            with self.assertRaisesMessage(ValidationError, "nicht möglich"):
                transition_round(second, "mark_ordered")
            transition_round(self.order_round, "close")
            transition_round(second, "open")
            self.assertEqual(second.status, OrderRound.Status.OPEN)

    def test_open_with_past_deadline_rejected(self):
        now = timezone.now()
        with tenant_context(self.tenant):
            transition_round(self.order_round, "close")
            old = OrderRound.objects.create(name="Alt", starts_at=now - timedelta(days=3), ends_at=now - timedelta(days=1))
            with self.assertRaisesMessage(ValidationError, "Vergangenheit"):
                transition_round(old, "open")
