import io
from datetime import date, time, timedelta
from decimal import Decimal

from django.core import mail
from django.utils import timezone
from openpyxl import load_workbook

from catalog.templatetags.catalog_tags import euro
from orders.models import Order, OrderLog, OrderRound, PickupSlot
from tests.orders.base import OrderTestCase


class HandoutTestCase(OrderTestCase):
    """Karl bestellt 2 Jacken Blau mit Namen (je 47 €), der andere Besteller 1 Jacke Rot (40 €)."""

    def setUp(self):
        self.client.force_login(self.user)
        self.add(value=self.blue, name="karl", quantity=2)
        self.post(f"/orders/{self.order().pk}/submit/", {"confirm_spelling": "1"})
        self.client.force_login(self.other_user)
        self.add(value=self.red)
        self.post(f"/orders/{self.order(self.other_user).pk}/submit/")
        self.client.force_login(self.admin)
        mail.outbox.clear()

    def karl(self):
        return Order.objects.get(order_round=self.order_round, user=self.user)

    def report(self, name, fmt):
        return self.get(f"/manage/rounds/{self.order_round.pk}/reports/{name}.{fmt}")


class ReportTests(HandoutTestCase):
    def test_all_reports_in_all_formats(self):
        for name in ("suppliers", "personalizations", "packing"):
            for fmt, signature in (("csv", b"\xef\xbb\xbf"), ("xlsx", b"PK"), ("pdf", b"%PDF")):
                with self.subTest(name=name, fmt=fmt):
                    response = self.report(name, fmt)
                    self.assertEqual(response.status_code, 200)
                    self.assertTrue(response.content.startswith(signature))
                    self.assertIn(f"fruhjahr-{name}.{fmt}", response["Content-Disposition"])

    def test_supplier_list_sums_quantities_and_counts_personalized(self):
        lines = self.report("suppliers", "csv").content.decode("utf-8-sig").splitlines()
        self.assertEqual(lines[0], "Lieferant;Artikelnummer;Artikel;Variante;Menge;davon personalisiert;Hinweis")
        self.assertIn("Sport GmbH;J-1;Jacke;Blau;2;2;", lines)
        self.assertIn("Sport GmbH;J-1;Jacke;Rot;1;;", lines)

    def test_supplier_list_orders_shipped_items_at_shipper(self):
        from orders.models import OrderItem

        OrderItem.objects.filter(variant_label="Blau").update(shipper="Großhandel", shipper_sku="GH-9")
        lines = self.report("suppliers", "csv").content.decode("utf-8-sig").splitlines()
        self.assertIn("Sport GmbH;J-1;Jacke;Blau;2;2;Rohware von Großhandel", lines)
        self.assertIn("Großhandel (Lieferung an Sport GmbH);GH-9;Jacke;Blau;2;2;an Sport GmbH liefern", lines)
        self.assertNotIn("Großhandel (Lieferung an Sport GmbH);GH-9;Jacke;Rot;1;;an Sport GmbH liefern", lines)

    def test_drafts_and_cancelled_orders_are_not_counted(self):
        Order.objects.filter(user=self.other_user).update(status=Order.Status.DRAFT)
        content = self.report("suppliers", "csv").content.decode("utf-8-sig")
        self.assertNotIn("Rot", content)

    def test_personalization_list(self):
        lines = self.report("personalizations", "csv").content.decode("utf-8-sig").splitlines()
        self.assertEqual(lines[0], "Lieferant;Artikel;Variante;Feld;Text;Schrift;Farbe;CMYK;Code;Menge;Besteller")
        self.assertEqual(lines[1], "Sport GmbH;Jacke;Blau;Name;KARL;Schrift;Gelb;C0 M0 Y100 K0;Madeira 1023;2;Karl")
        self.assertEqual(len(lines), 2)

    def test_packing_list_xlsx_has_customer_and_amount(self):
        workbook = load_workbook(io.BytesIO(self.report("packing", "xlsx").content))
        rows = list(workbook.active.values)
        self.assertEqual(rows[0][:3], ("Besteller", "E-Mail", "Nr."))
        karl = next(r for r in rows if r[0] == "Karl")
        self.assertEqual(karl[1], "kunde@example.org")
        self.assertEqual(karl[2], self.karl().pk)
        self.assertEqual(karl[3], 2)
        self.assertEqual(karl[6], "Name: KARL (Gelb)")
        self.assertEqual(Decimal(str(karl[7])), Decimal("94.00"))

    def test_empty_round_pdf(self):
        now = timezone.now()
        empty = OrderRound.objects.create(
            name="Leer", starts_at=now, ends_at=now + timedelta(days=1)
        )
        response = self.get(f"/manage/rounds/{empty.pk}/reports/packing.pdf")
        self.assertEqual(response.status_code, 200)

    def test_unknown_report_or_format(self):
        self.assertEqual(self.report("salaries", "csv").status_code, 404)
        self.assertEqual(self.report("packing", "docx").status_code, 404)

    def test_customers_have_no_access(self):
        self.client.force_login(self.user)
        self.assertEqual(self.report("packing", "csv").status_code, 403)


class HandoutViewTests(HandoutTestCase):
    def test_hand_out_marks_paid_and_picked_up(self):
        order = self.karl()
        response = self.post(
            f"/manage/orders/{order.pk}/handout/", {"action": "hand_out", "next": f"/manage/rounds/{self.order_round.pk}/handout/"}
        )
        self.assertRedirects(response, f"/manage/rounds/{self.order_round.pk}/handout/", fetch_redirect_response=False)
        order.refresh_from_db()
        self.assertEqual(order.paid_amount, Decimal("94.00"))
        self.assertTrue(order.is_paid and order.is_picked_up)
        self.assertEqual(
            list(OrderLog.objects.filter(order=order).values_list("message", flat=True)),
            ["Abgeholt", "Bezahlt: 94,00 €"],
        )

    def test_external_next_is_ignored(self):
        order = self.karl()
        response = self.post(f"/manage/orders/{order.pk}/handout/", {"action": "paid", "next": "https://evil.example/"})
        self.assertRedirects(response, f"/manage/orders/{order.pk}/", fetch_redirect_response=False)

    def test_handout_page_cash_summary_and_tabs(self):
        self.post(f"/manage/orders/{self.karl().pk}/handout/", {"action": "hand_out"})
        response = self.get(f"/manage/rounds/{self.order_round.pk}/handout/")
        self.assertContains(response, "134,00 €")  # Soll
        self.assertContains(response, "94,00 €")  # eingenommen
        self.assertContains(response, "1 / 2")
        self.assertNotContains(response, "<h2>Karl</h2>")  # erledigt, nicht unter „offen“
        response = self.get(f"/manage/rounds/{self.order_round.pk}/handout/?show=done")
        self.assertContains(response, "<h2>Karl</h2>")

    def test_undo(self):
        order = self.karl()
        self.post(f"/manage/orders/{order.pk}/handout/", {"action": "hand_out"})
        self.post(f"/manage/orders/{order.pk}/handout/", {"action": "unpaid"})
        self.post(f"/manage/orders/{order.pk}/handout/", {"action": "not_picked_up"})
        order.refresh_from_db()
        self.assertFalse(order.is_paid or order.is_picked_up)
        self.assertIsNone(order.paid_amount)

    def test_only_submitted_orders(self):
        order = self.karl()
        Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
        response = self.client.post(
            f"/manage/orders/{order.pk}/handout/", {"action": "hand_out"}, follow=True
        )
        self.assertContains(response, "Nur abgeschickte Bestellungen")
        order.refresh_from_db()
        self.assertFalse(order.is_paid)

    def test_customer_cannot_hand_out(self):
        self.client.force_login(self.user)
        response = self.post(f"/manage/orders/{self.karl().pk}/handout/", {"action": "hand_out"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.karl().is_paid)


class CorrectionTests(HandoutTestCase):
    def item(self):
        return self.karl().items.get()

    def edit(self, **changes):
        item = self.item()
        pers = item.personalizations.get()
        data = {
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "personalization_price": item.personalization_price,
            f"pers_{pers.pk}": pers.text,
        }
        data.update({f"pers_{pers.pk}" if k == "text" else k: v for k, v in changes.items()})
        return self.post(f"/manage/orders/{item.order_id}/items/{item.pk}/", data)

    def test_correct_quantity_and_text_with_mail(self):
        response = self.edit(quantity=1, text="karla", notify="on")
        self.assertRedirects(response, f"/manage/orders/{self.karl().pk}/", fetch_redirect_response=False)
        item = self.item()
        self.assertEqual(item.quantity, 1)
        self.assertEqual(item.personalizations.get().text, "KARLA")
        entry = OrderLog.objects.get(order=item.order)
        self.assertEqual(entry.message, "Korrektur Jacke: Menge: 2 → 1; Name: KARL → KARLA")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Neue Summe: 47,00 €", mail.outbox[0].body)
        self.assertIn("Name: KARL → KARLA", mail.outbox[0].body)

    def test_invalid_text_rejected(self):
        response = self.edit(text="karl2")
        self.assertContains(response, "Nicht erlaubte Zeichen")
        self.assertEqual(self.item().personalizations.get().text, "KARL")

    def test_no_change_no_log(self):
        self.edit()
        self.assertFalse(OrderLog.objects.exists())

    def test_price_change_after_payment_shows_difference(self):
        order = self.karl()
        self.post(f"/manage/orders/{order.pk}/handout/", {"action": "paid"})
        self.edit(unit_price="45.00")
        order = self.karl()
        self.assertEqual(order.open_amount, Decimal("6.00"))
        response = self.get(f"/manage/orders/{order.pk}/")
        self.assertContains(response, "Differenz 6,00 € kassiert")
        self.post(f"/manage/orders/{order.pk}/handout/", {"action": "settle"})
        order = self.karl()
        self.assertEqual(order.paid_amount, Decimal("100.00"))
        self.assertEqual(order.open_amount, 0)

    def test_delete_last_item_cancels_order(self):
        item = self.item()
        self.post(f"/manage/orders/{item.order_id}/items/{item.pk}/delete/")
        order = self.karl()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertFalse(order.items.exists())

    def test_completed_round_blocks_corrections(self):
        OrderRound.objects.filter(pk=self.order_round.pk).update(status=OrderRound.Status.COMPLETED)
        item = self.item()
        response = self.edit(quantity=1)
        self.assertRedirects(response, f"/manage/orders/{item.order_id}/", fetch_redirect_response=False)
        self.assertEqual(self.item().quantity, 2)
        self.post(f"/manage/orders/{item.order_id}/items/{item.pk}/delete/")
        self.assertTrue(self.karl().items.exists())

    def test_admin_submits_forgotten_cart(self):
        order = self.karl()
        Order.objects.filter(pk=order.pk).update(status=Order.Status.DRAFT)
        self.post(f"/manage/orders/{order.pk}/status/admin_submit/")
        self.assertEqual(self.karl().status, Order.Status.SUBMITTED)

    def test_paid_order_cannot_be_cancelled(self):
        order = self.karl()
        self.post(f"/manage/orders/{order.pk}/handout/", {"action": "paid"})
        self.post(f"/manage/orders/{order.pk}/status/admin_cancel/")
        self.assertEqual(self.karl().status, Order.Status.SUBMITTED)

    def test_note(self):
        order = self.karl()
        self.post(f"/manage/orders/{order.pk}/note/", {"admin_note": "Trainer bringt mit"})
        self.assertEqual(self.karl().admin_note, "Trainer bringt mit")
        response = self.get(f"/manage/rounds/{self.order_round.pk}/handout/")
        self.assertContains(response, "Trainer bringt mit")


class PickupTests(HandoutTestCase):
    def round_data(self, **extra):
        data = {
            "name": self.order_round.name,
            "starts_at": timezone.localtime(self.order_round.starts_at).strftime("%Y-%m-%dT%H:%M"),
            "ends_at": timezone.localtime(self.order_round.ends_at).strftime("%Y-%m-%dT%H:%M"),
            "pickup-TOTAL_FORMS": "2",
            "pickup-INITIAL_FORMS": "0",
            "pickup-MIN_NUM_FORMS": "0",
            "pickup-MAX_NUM_FORMS": "1000",
        }
        data.update(extra)
        return data

    def test_add_pickup_slots_with_round_form(self):
        response = self.post(
            f"/manage/rounds/{self.order_round.pk}/edit/",
            self.round_data(**{
                "pickup-0-date": "2027-03-13",
                "pickup-0-start_time": "10:00",
                "pickup-0-end_time": "12:00",
                "pickup-0-location": "Vereinsheim",
            }),
        )
        self.assertRedirects(response, f"/manage/rounds/{self.order_round.pk}/", fetch_redirect_response=False)
        slot = PickupSlot.objects.get()
        self.assertEqual(str(slot), "Sa. 13.03.2027, 10:00–12:00 Uhr, Vereinsheim")

    def test_end_before_start_rejected(self):
        response = self.post(
            f"/manage/rounds/{self.order_round.pk}/edit/",
            self.round_data(**{"pickup-0-date": "2027-03-13", "pickup-0-start_time": "12:00", "pickup-0-end_time": "10:00"}),
        )
        self.assertContains(response, "„bis“ muss nach „von“ liegen")
        self.assertFalse(PickupSlot.objects.exists())

    def test_announce_sends_mail_to_submitted_orders_not_picked_up(self):
        PickupSlot.objects.create(order_round=self.order_round, date=date(2027, 3, 13), start_time=time(10), location="Vereinsheim")
        self.post(f"/manage/orders/{self.karl().pk}/handout/", {"action": "picked_up"})
        self.post(f"/manage/rounds/{self.order_round.pk}/announce-pickup/")
        self.assertEqual([m.to for m in mail.outbox], [["andere@example.org"]])
        self.assertIn("Sa. 13.03.2027, 10:00 Uhr, Vereinsheim", mail.outbox[0].body)
        self.assertIn("Zu zahlen: 40,00 €", mail.outbox[0].body)
        self.assertIsNotNone(OrderRound.objects.get(pk=self.order_round.pk).pickup_announced_at)

    def test_announce_requires_slots(self):
        self.post(f"/manage/rounds/{self.order_round.pk}/announce-pickup/")
        self.assertEqual(mail.outbox, [])

    def test_customer_sees_pickup_slots(self):
        PickupSlot.objects.create(order_round=self.order_round, date=date(2027, 3, 13), start_time=time(10), location="Vereinsheim")
        self.client.force_login(self.user)
        response = self.get(f"/orders/{self.karl().pk}/")
        self.assertContains(response, "Vereinsheim")


class MultipleOrdersTests(HandoutTestCase):
    """Karl schickt eine zweite Bestellung ab: Ausgabe, Kasse, Packliste und Abholmail fassen beide zusammen."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.add(product=self.shirt, quantity=3)
        self.post(f"/orders/{self.order().pk}/submit/")
        self.client.force_login(self.admin)
        mail.outbox.clear()
        self.orders = list(Order.objects.filter(user=self.user, status=Order.Status.SUBMITTED).order_by("pk"))
        self.total = sum(o.total for o in self.orders)

    def handout_url(self):
        return f"/manage/rounds/{self.order_round.pk}/handout/people/{self.user.pk}/"

    def test_one_card_per_person_with_all_orders(self):
        response = self.get(f"/manage/rounds/{self.order_round.pk}/handout/")
        self.assertContains(response, "<h2>Karl</h2>", count=1)
        for order in self.orders:
            self.assertContains(response, f"Bestellung Nr. {order.pk}")
        self.assertContains(response, f"Bezahlt &amp; abgeholt · {euro(self.total)}")
        self.assertContains(response, "0 / 2")  # zwei Personen, nicht drei Bestellungen

    def test_hand_out_person_marks_all_orders(self):
        response = self.post(self.handout_url(), {"action": "hand_out"})
        self.assertRedirects(response, f"/manage/rounds/{self.order_round.pk}/handout/", fetch_redirect_response=False)
        for order in self.orders:
            order.refresh_from_db()
            self.assertTrue(order.is_paid and order.is_picked_up)
            self.assertEqual(order.paid_amount, order.total)
        other = Order.objects.get(user=self.other_user, status=Order.Status.SUBMITTED)
        self.assertFalse(other.is_paid)

    def test_partly_paid_person_pays_the_rest(self):
        first, second = self.orders
        self.post(f"/manage/orders/{first.pk}/handout/", {"action": "paid"})
        response = self.get(f"/manage/rounds/{self.order_round.pk}/handout/")
        self.assertContains(response, "teilweise bezahlt")
        self.assertContains(response, f"Bezahlt &amp; abgeholt · {euro(second.total)}")
        self.post(self.handout_url(), {"action": "paid"})
        second.refresh_from_db()
        self.assertTrue(second.is_paid)
        self.assertEqual(OrderLog.objects.filter(order=first, message__startswith="Bezahlt").count(), 1)

    def test_search_by_second_order_number(self):
        response = self.get(f"/manage/rounds/{self.order_round.pk}/handout/?show=all&q={self.orders[1].pk}")
        self.assertContains(response, "<h2>Karl</h2>")
        self.assertNotContains(response, "<h2>Andere</h2>")

    def test_person_action_for_unknown_person_is_404(self):
        response = self.post(f"/manage/rounds/{self.order_round.pk}/handout/people/{self.admin.pk}/", {"action": "paid"})
        self.assertEqual(response.status_code, 404)

    def test_packing_list_groups_orders_per_person(self):
        workbook = load_workbook(io.BytesIO(self.report("packing", "xlsx").content))
        karl_rows = [r for r in list(workbook.active.values)[1:] if r[0] == "Karl"]
        self.assertEqual({r[2] for r in karl_rows}, {o.pk for o in self.orders})
        pdf = self.report("packing", "pdf")
        self.assertEqual(pdf.status_code, 200)

    def test_pickup_mail_once_per_person_with_all_orders(self):
        PickupSlot.objects.create(order_round=self.order_round, date=date(2027, 3, 13), start_time=time(10))
        self.post(f"/manage/rounds/{self.order_round.pk}/announce-pickup/")
        karl_mails = [m for m in mail.outbox if m.to == ["kunde@example.org"]]
        self.assertEqual(len(karl_mails), 1)
        for order in self.orders:
            self.assertIn(f"Bestellung Nr. {order.pk}:", karl_mails[0].body)
        self.assertIn(f"Zu zahlen: {euro(self.total)}", karl_mails[0].body)
        self.assertIn("deine Bestellungen", karl_mails[0].body)

    def test_order_detail_links_other_orders(self):
        first, second = self.orders
        response = self.get(f"/manage/orders/{first.pk}/")
        self.assertContains(response, f"Nr. {second.pk}</a>")
