from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone


from catalog.models import (
    ColorShade,
    Finishing,
    Product,
    ProductFinishing,
    Supplier,
)
from catalog.services import sync_variants, variant_key

from orders.models import Order, OrderItem, OrderRound
from orders.services import transition_round

from .base import OrderTestCase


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

    def test_external_item_fee_in_price_and_snapshot(self):
        supplier = self.product.supplier
        supplier.external_item_fee = Decimal("1.50")
        supplier.save()
        wholesaler = Supplier.objects.create(name="Großhandel")
        Product.objects.filter(pk=self.product.pk).update(shipper=wholesaler, shipper_sku="GH-9")
        self.add(value=self.blue)
        item = self.order().items.get()
        self.assertEqual((item.shipper, item.shipper_sku, item.external_fee), ("Großhandel", "GH-9", Decimal("1.50")))
        self.assertEqual(item.unit_price, Decimal("43.50"))  # 40 + 2 Blau + 1,50 Gebühr
        self.assertContains(self.get(f"/products/{self.product.pk}/"), "41,50")  # ab-Preis (Rot) mit Gebühr

        Product.objects.filter(pk=self.product.pk).update(external_fee=Decimal("0.80"))  # am Artikel abweichend
        self.add(value=self.red)
        self.assertEqual(self.order().items.latest("pk").unit_price, Decimal("40.80"))

    def test_no_fee_without_shipper(self):
        Supplier.objects.filter(pk=self.product.supplier_id).update(external_item_fee=Decimal("1.50"))
        self.add(value=self.red)
        item = self.order().items.get()
        self.assertEqual((item.shipper, item.external_fee, item.unit_price), ("", Decimal("0"), Decimal("40.00")))

    def test_cart_count_in_header(self):
        self.add(quantity=3)
        self.assertContains(self.get("/"), '<span class="badge">3</span>', html=True)

    def test_personalization_is_normalized_and_priced(self):
        self.add(value=self.blue, name="  jörg ")
        item = self.order().items.get()
        personalization = item.personalizations.get()
        self.assertEqual(personalization.text, "JÖRG")
        self.assertEqual(
            (personalization.color_name, personalization.color_hex, personalization.color_cmyk), ("Gelb", "#ffff00", "0/0/100/0")
        )
        self.assertEqual((personalization.color_code, personalization.font_name), ("Madeira 1023", "Schrift"))
        self.assertEqual(item.personalization_price, Decimal("5.00"))
        self.assertEqual(item.price_each, Decimal("47.00"))

    def finishings(self, *entries):
        """Veredelungen am Artikel: (Name, Aufpreis Artikel, Aufpreis je Personalisierung)."""
        return [
            ProductFinishing.objects.create(
                product=self.product, finishing=Finishing.objects.create(name=name), sort_order=index,
                surcharge=Decimal(surcharge), personalization_surcharge=Decimal(per_field),
            )
            for index, (name, surcharge, per_field) in enumerate(entries)
        ]

    def test_single_finishing_is_applied_automatically(self):
        self.finishings(("Bestickung", "10.00", "3.00"))
        self.add(value=self.blue, name="Tim")
        item = self.order().items.get()
        self.assertEqual((item.variant_label, item.finishing), ("Blau · Bestickung", "Bestickung"))
        self.assertEqual(item.unit_price, Decimal("52.00"))  # 40 + 2 Blau + 10 Bestickung
        self.assertEqual(item.personalization_price, Decimal("8.00"))  # 5 Name + 3 je Personalisierung

    def test_choice_between_finishings(self):
        flex, embroidery = self.finishings(("Flex", "0", "0"), ("Bestickung", "10.00", "3.00"))
        response = self.add()
        self.assertContains(response, "Bitte eine Veredelung auswählen.", status_code=400)
        self.assertFalse(Order.objects.exists())

        data = {"quantity": 1, f"attr_{self.color.pk}": self.red.pk, "finishing": flex.pk}
        self.post(f"/cart/add/{self.product.pk}/", data)
        item = self.order().items.get()
        self.assertEqual((item.variant_label, item.unit_price), ("Rot · Flex", Decimal("40.00")))

    def test_finishing_of_other_product_rejected(self):
        self.finishings(("Flex", "0", "0"), ("Bestickung", "10.00", "3.00"))
        other = ProductFinishing.objects.create(product=self.shirt, finishing=Finishing.objects.create(name="Flock"))
        data = {"quantity": 1, f"attr_{self.color.pk}": self.red.pk, "finishing": other.pk}
        self.assertEqual(self.post(f"/cart/add/{self.product.pk}/", data).status_code, 400)

    def test_product_page_shows_finishing(self):
        self.finishings(("Bestickung", "10.00", "3.00"))
        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, "Veredelung: <strong>Bestickung</strong>", html=True)
        self.assertContains(response, "ab 50,00")  # günstigste Variante plus Veredelung
        self.assertContains(response, "Aufpreis 8,00")  # Name 5 € + 3 € für Bestickung

        self.finishings(("Flex", "0", "0"))
        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, 'name="finishing"')
        self.assertContains(response, "Bestickung (+10,00")
        self.assertContains(response, "ab 40,00")

    def shade(self, color, choice, cmyk="", code=""):
        return ColorShade.objects.create(color=color, finishing=choice.finishing, cmyk=cmyk, code=code)

    def test_color_follows_layer_of_variant(self):
        self.add(value=self.red, name="Tim")
        self.add(value=self.blue, name="Tim")
        colors = [i.personalizations.get().color_name for i in self.order().items.order_by("pk")]
        self.assertEqual(colors, ["Weiß", "Gelb"])

    def test_posted_color_is_ignored(self):
        data = {"quantity": 1, f"attr_{self.color.pk}": self.red.pk, f"pers_{self.field.pk}": "Tim",
                f"pers_{self.field.pk}_color": self.yellow.pk}
        self.post(f"/cart/add/{self.product.pk}/", data)
        self.assertEqual(self.order().items.get().personalizations.get().color_name, "Weiß")

    def test_product_page_offers_no_color_choice(self):
        response = self.get(f"/products/{self.product.pk}/")
        self.assertNotContains(response, f'name="pers_{self.field.pk}_color"')
        field = response.context["data"]["personalization"][0]
        self.assertNotIn("colors", field)

    def test_color_values_of_chosen_finishing_are_ordered(self):
        flex, embroidery = self.finishings(("Flex", "0", "0"), ("Bestickung", "10.00", "3.00"))
        self.shade(self.yellow, flex, "0/0/100/0", "Poli-Flex 4410")
        self.shade(self.yellow, embroidery, code="Madeira 1124")
        data = {"quantity": 1, f"attr_{self.color.pk}": self.blue.pk, f"pers_{self.field.pk}": "Tim"}
        self.post(f"/cart/add/{self.product.pk}/", {**data, "finishing": flex.pk})
        self.post(f"/cart/add/{self.product.pk}/", {**data, "finishing": embroidery.pk})
        rows = [
            (p.color_name, p.color_hex, p.color_cmyk, p.color_code)
            for p in (i.personalizations.get() for i in self.order().items.order_by("pk"))
        ]
        self.assertEqual(rows, [
            ("Gelb", "#ffff00", "0/0/100/0", "Poli-Flex 4410"),
            ("Gelb", "#ffff00", "", "Madeira 1124"),  # Bildschirmfarbe überall gleich
        ])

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
        OrderRound.objects.filter(pk=self.order_round.pk).update(status=OrderRound.Status.CLOSED)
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
        Product.objects.filter(pk=self.product.pk).update(base_price=Decimal("99.00"))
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
        self.assertIn(f"http://testserver/orders/{order.pk}/", message.body)

    def test_submit_without_personalization_needs_no_confirmation(self):
        self.add(product=self.shirt)
        order = self.order()
        self.post(f"/orders/{order.pk}/submit/")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SUBMITTED)

    def test_submit_empty_cart(self):
        order = Order.objects.create(order_round=self.order_round, user=self.user)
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
        submitted = Order.objects.filter(user=self.user, status=Order.Status.SUBMITTED)
        self.assertEqual(submitted.count(), 2)
        self.assertIn(f"Bestellung Nr. {second.pk}", mail.outbox[-1].subject)
        response = self.get("/orders/")
        self.assertContains(response, f"Bestellung Nr. {first.pk}")
        self.assertContains(response, f"Bestellung Nr. {second.pk}")

    def test_only_one_cart_per_round(self):
        self.add(product=self.shirt)
        self.add(product=self.shirt)
        self.assertEqual(Order.objects.filter(user=self.user, status=Order.Status.DRAFT).count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.create(order_round=self.order_round, user=self.user)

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
        url = f"/orders/personalizations/{personalization.pk}/preview.jpg"
        response = self.get(url)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.client.force_login(self.other_user)
        self.assertEqual(self.get(url).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.get(url).status_code, 200)


class CatalogProtectionTests(OrderTestCase):
    def test_ordered_variant_kept_as_unavailable(self):
        self.add(value=self.blue)
        key = variant_key([self.blue.pk])
        self.blue.delete()  # Wert am Artikel entfernt
        sync_variants(self.product)
        blue = self.product.variants.get(key=key)
        self.assertFalse(blue.is_available)
        self.assertEqual(blue.order_items.get().variant_label, "Blau")  # Bestellung behält ihre Angabe

    def test_ordered_product_cannot_be_deleted(self):
        self.add()
        with self.assertRaises(ProtectedError):
            self.product.delete()


class RoundRulesTests(OrderTestCase):
    def test_only_one_open_round_in_database(self):
        now = timezone.now()
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderRound.objects.create(name="Zweite", starts_at=now, ends_at=now + timedelta(days=1), status="open")
        OrderRound.objects.create(name="Entwurf", starts_at=now, ends_at=now + timedelta(days=1), status="draft")

    def test_transition_rules(self):
        now = timezone.now()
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
        transition_round(self.order_round, "close")
        old = OrderRound.objects.create(name="Alt", starts_at=now - timedelta(days=3), ends_at=now - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "Vergangenheit"):
            transition_round(old, "open")
