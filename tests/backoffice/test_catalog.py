import io
import json
import shutil
import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User
from catalog.services import add_values, sync_variants
from catalog.models import (
    Attribute,
    AttributeTemplate,
    AttributeValue,
    Category,
    Finishing,
    Manufacturer,
    PersonalizationField,
    Product,
    ProductImage,
    Supplier,
)

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


def png_upload(name="bild.png"):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class CatalogAdminTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            "admin@example.org", PASSWORD, email_verified_at=timezone.now(), role=User.Role.ADMIN, status=User.Status.ACTIVE
        )
        cls.supplier = Supplier.objects.create(name="Sport GmbH")
        cls.adult = AttributeTemplate.objects.create(name="Größen Erwachsene", attribute_name="Größe", values="M\nXL")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def get(self, path):
        return self.client.get(path)

    def post(self, path, data=None, **kwargs):
        return self.client.post(path, data or {}, **kwargs)

    def add_colors(self, product, *names):
        """Merkmal „Farbe“ mit diesen Werten am Artikel; Ergebnis {Name: AttributeValue}."""
        attribute, _ = add_values(product, "Farbe", list(names or ["Rot", "Blau"]))
        sync_variants(product)
        return {v.value: v for v in attribute.values.all()}

    def create_product(self, **data):
        payload = {"name": "Jacke", "supplier": self.supplier.pk, "base_price": "40.00", "is_active": "on"}
        payload.update(data)
        response = self.post("/manage/catalog/products/new/", payload)
        product = Product.objects.get(name=payload["name"])
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/attributes/", fetch_redirect_response=False)
        return product


class ProductTests(CatalogAdminTestCase):
    def test_create_product_with_default_variant(self):
        product = self.create_product()
        self.assertEqual(product.variants.count(), 1)

    def test_create_requires_supplier_first(self):
        Supplier.objects.all().delete()
        response = self.get("/manage/catalog/products/new/")
        self.assertRedirects(response, "/manage/catalog/suppliers/new/", fetch_redirect_response=False)

    def test_edit_page_renders(self):
        product = self.create_product()
        response = self.get(f"/manage/catalog/products/{product.pk}/")
        self.assertContains(response, 'name="base_price"')
        self.assertContains(response, "Artikel löschen")
        response = self.get(f"/manage/catalog/products/{product.pk}/attributes/")
        self.assertContains(response, "Größen Erwachsene (Größe)")  # Vorlage zum Übernehmen
        self.assertContains(response, "Daraus entstehen 1 Variante.")

    def test_sub_pages_with_tabs(self):
        product = self.create_product()
        base = f"/manage/catalog/products/{product.pk}/"
        for path, label in (("", "Artikeldaten"), ("attributes/", "Merkmale &amp; Aufpreise (0)"),
                            ("finishings/", "Veredelung (0)"), ("variants/", "Varianten (1)"),
                            ("images/", "Bilder (0)"), ("personalization/", "Personalisierung (0)")):
            response = self.get(base + path)
            self.assertContains(response, f'<a href="{base}{path}" class="active" aria-current="page">{label}</a>', html=True)
            self.assertContains(response, "Grundpreis 40,00")  # Kopfzeile auf jeder Unterseite

    def attribute_data(self, name, new_values="", rows=(), sort_order=0):
        data = {"name": name, "sort_order": sort_order, "new_values": new_values,
                "values-TOTAL_FORMS": str(len(rows)), "values-INITIAL_FORMS": str(len(rows))}
        for i, row in enumerate(rows):
            data.update({f"values-{i}-{key}": value for key, value in row.items()})
        return data

    def test_attributes_create_variants_with_prices(self):
        product = self.create_product()
        url = f"/manage/catalog/products/{product.pk}/attributes/new/"
        response = self.post(url, self.attribute_data("Farbe", "Rot\nBlau\nrot"))
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/attributes/", fetch_redirect_response=False)
        color = product.attributes.get(name="Farbe")
        self.assertEqual([v.value for v in color.values.all()], ["Rot", "Blau"])  # doppelte zählen einmal
        self.post(url, self.attribute_data("Größe", "M; XL", sort_order=1))
        size = product.attributes.get(name="Größe")
        m, xl = size.values.all()
        # Aufpreis für XL im Formular des Merkmals
        response = self.post(
            f"/manage/catalog/products/{product.pk}/attributes/{size.pk}/",
            self.attribute_data("Größe", rows=[
                {"id": m.pk, "value": "M", "surcharge": "0", "sort_order": "0"},
                {"id": xl.pk, "value": "XL", "surcharge": "3.00", "sort_order": "1"},
            ], sort_order=1),
        )
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/attributes/", fetch_redirect_response=False)
        self.assertEqual(product.variants.count(), 4)
        page = self.get(f"/manage/catalog/products/{product.pk}/variants/")
        self.assertContains(page, "Blau / XL")
        self.assertContains(page, "43,00 €")

        # Wert entfernen entfernt Varianten, Merkmal löschen ebenso
        self.post(
            f"/manage/catalog/products/{product.pk}/attributes/{size.pk}/",
            self.attribute_data("Größe", rows=[
                {"id": m.pk, "value": "M", "surcharge": "0", "sort_order": "0"},
                {"id": xl.pk, "value": "XL", "surcharge": "3.00", "sort_order": "1", "DELETE": "on"},
            ], sort_order=1),
        )
        self.assertEqual(product.variants.count(), 2)
        self.post(f"/manage/catalog/products/{product.pk}/attributes/{color.pk}/delete/")
        self.assertEqual(product.variants.count(), 1)
        self.assertFalse(product.attributes.filter(name="Farbe").exists())

    def test_attribute_validation(self):
        product = self.create_product()
        self.add_colors(product)
        url = f"/manage/catalog/products/{product.pk}/attributes/new/"
        self.assertContains(self.post(url, self.attribute_data("farbe", "Grün")), "schon ein Merkmal mit diesem Namen")
        self.assertContains(self.post(url, self.attribute_data("Schnitt")), "mindestens einen Wert")
        other = self.create_product(name="Hose")
        other_color = self.add_colors(other)["Rot"].attribute
        # Merkmal eines anderen Artikels lässt sich hier nicht bearbeiten
        self.assertEqual(self.get(f"/manage/catalog/products/{product.pk}/attributes/{other_color.pk}/").status_code, 404)

    def test_same_attribute_name_on_other_products(self):
        first, second = self.create_product(), self.create_product(name="Hose")
        self.add_colors(first, "Rot")
        self.add_colors(second, "Schwarz")
        self.assertEqual(Attribute.objects.filter(name="Farbe").count(), 2)

    def test_apply_template_and_copy(self):
        product = self.create_product()
        response = self.post(f"/manage/catalog/products/{product.pk}/attributes/template/", {"template": self.adult.pk})
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/attributes/", fetch_redirect_response=False)
        self.assertEqual([v.value for v in product.attributes.get(name="Größe").values.all()], ["M", "XL"])
        self.assertEqual(product.variants.count(), 2)
        # Erneut übernehmen fügt nichts doppelt hinzu; Änderungen an der Vorlage ändern den Artikel nicht
        self.post(f"/manage/catalog/products/{product.pk}/attributes/template/", {"template": self.adult.pk})
        self.adult.values = "S\nM"
        self.adult.save()
        self.assertEqual(product.attributes.get().values.count(), 2)

        values = self.add_colors(product, "Rot")
        values["Rot"].surcharge = Decimal("1.50")
        values["Rot"].save()
        other = self.create_product(name="Hose")
        response = self.post(f"/manage/catalog/products/{other.pk}/attributes/copy/", {"source": product.pk})
        self.assertRedirects(response, f"/manage/catalog/products/{other.pk}/attributes/", fetch_redirect_response=False)
        self.assertEqual([a.name for a in other.attributes.all()], ["Größe", "Farbe"])
        self.assertEqual(other.attributes.get(name="Farbe").values.get().surcharge, Decimal("1.50"))
        self.assertEqual(other.variants.count(), 2)
        self.assertNotEqual(other.attributes.get(name="Farbe").pk, product.attributes.get(name="Farbe").pk)

    def test_template_or_source_missing(self):
        product = self.create_product()
        response = self.post(f"/manage/catalog/products/{product.pk}/attributes/template/", {"template": ""}, follow=True)
        self.assertContains(response, "Bitte eine Vorlage auswählen.")
        response = self.post(f"/manage/catalog/products/{product.pk}/attributes/copy/", {"source": product.pk}, follow=True)
        self.assertContains(response, "Bitte einen Artikel auswählen.")

    def test_variant_settings(self):
        product = self.create_product()
        variant = product.variants.get()
        response = self.post(
            f"/manage/catalog/products/{product.pk}/variants/",
            {
                "variants-TOTAL_FORMS": "1",
                "variants-INITIAL_FORMS": "1",
                "variants-0-id": variant.pk,
                "variants-0-supplier_sku": "J-100",
                "variants-0-price_override": "39.90",
            },
        )
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/variants/", fetch_redirect_response=False)
        variant.refresh_from_db()
        self.assertFalse(variant.is_available)
        self.assertEqual(variant.supplier_sku, "J-100")
        self.assertEqual(variant.price_override, Decimal("39.90"))

    def test_variant_of_other_product_cannot_be_changed(self):
        product = self.create_product()
        other_product = self.create_product(name="Hose")
        foreign_variant = other_product.variants.get()
        self.post(
            f"/manage/catalog/products/{product.pk}/variants/",
            {
                "variants-TOTAL_FORMS": "1",
                "variants-INITIAL_FORMS": "1",
                "variants-0-id": foreign_variant.pk,
                "variants-0-supplier_sku": "GEHACKT",
            },
        )
        foreign_variant.refresh_from_db()
        self.assertEqual(foreign_variant.supplier_sku, "")

    def test_list_shows_products(self):
        self.create_product()
        self.assertContains(self.get("/manage/catalog/products/"), "Jacke")

    def test_delete_product(self):
        product = self.create_product()
        self.post(f"/manage/catalog/products/{product.pk}/delete/")
        self.assertFalse(Product.objects.filter(pk=product.pk).exists())

    def test_customer_has_no_access(self):
        customer = User.objects.create_user(
            "kunde@example.org", PASSWORD, email_verified_at=timezone.now(), status=User.Status.ACTIVE
        )
        self.client.force_login(customer)
        self.assertEqual(self.get("/manage/catalog/products/").status_code, 403)


class ProductImageTests(CatalogAdminTestCase):
    def test_upload_restrict_and_delete(self):
        product = self.create_product()
        red = self.add_colors(product, "Rot")["Rot"]
        response = self.post(
            f"/manage/catalog/products/{product.pk}/images/",
            {"image": png_upload(), "alt_text": "Vorne", "sort_order": 0, "restrict_to": [red.pk]},
        )
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/images/", fetch_redirect_response=False)
        image = product.images.get()
        self.assertTrue(image.image.name.startswith("products/"))
        self.assertEqual(list(image.restrict_to.all()), [red])

        self.post(f"/manage/catalog/products/{product.pk}/images/{image.pk}/delete/")
        self.assertFalse(ProductImage.objects.filter(pk=image.pk).exists())

    def test_restriction_limited_to_product_options(self):
        product = self.create_product()
        self.add_colors(product, "Rot")
        other = self.create_product(name="Hose")
        blue = self.add_colors(other, "Blau")["Blau"]  # Wert eines anderen Artikels
        response = self.post(
            f"/manage/catalog/products/{product.pk}/images/",
            {"image": png_upload(), "sort_order": 0, "restrict_to": [blue.pk]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(product.images.exists())

    def test_upload_several_images_at_once(self):
        product = self.create_product()
        red = self.add_colors(product, "Rot")["Rot"]
        self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": png_upload()})
        response = self.post(
            f"/manage/catalog/products/{product.pk}/images/",
            {"image": [png_upload(), png_upload(), png_upload()], "alt_text": "Rücken", "restrict_to": [red.pk]},
            follow=True,
        )
        self.assertContains(response, "3 Bilder hinzugefügt.")
        images = list(product.images.order_by("sort_order"))[1:]
        self.assertEqual([i.sort_order for i in images], [1, 2, 3])  # hinter dem vorhandenen Bild
        self.assertTrue(all(i.alt_text == "Rücken" and list(i.restrict_to.all()) == [red] for i in images))
        self.assertEqual(len({i.image.name for i in images}), 3)

    def test_one_bad_file_rejects_whole_upload(self):
        product = self.create_product()
        fake = SimpleUploadedFile("kaputt.png", b"kein bild", content_type="image/png")
        response = self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": [png_upload(), fake], "sort_order": 0})
        self.assertContains(response, "kaputt.png:")
        self.assertFalse(product.images.exists())

    def test_upload_page_has_dropzone(self):
        product = self.create_product()
        response = self.get(f"/manage/catalog/products/{product.pk}/images/")
        self.assertContains(response, "data-dropzone")
        self.assertContains(response, "multiple")
        self.assertContains(response, "js/upload.js")

    def test_save_image_settings_as_json(self):
        product = self.create_product()
        red = self.add_colors(product, "Rot")["Rot"]
        self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": png_upload(), "sort_order": 0})
        image = product.images.get()
        url = f"/manage/catalog/products/{product.pk}/images/{image.pk}/"
        prefix = f"img{image.pk}"
        response = self.client.post(
            url, {f"{prefix}-alt_text": "Rücken", f"{prefix}-restrict_to": [red.pk]},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.json(), {"ok": True})
        image.refresh_from_db()
        self.assertEqual((image.alt_text, list(image.restrict_to.all())), ("Rücken", [red]))

        response = self.client.post(url, {f"{prefix}-alt_text": "x" * 201}, headers={"Accept": "application/json"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(f"{prefix}-alt_text", response.json()["errors"])

        response = self.client.post(url, {f"{prefix}-alt_text": "Vorne"})  # ohne JavaScript: Reload wie bisher
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/images/", fetch_redirect_response=False)
        page = self.get(f"/manage/catalog/products/{product.pk}/images/")
        self.assertContains(page, "data-image-form")
        self.assertContains(page, "js/image-edit.js")

    def test_non_image_rejected(self):
        product = self.create_product()
        fake = SimpleUploadedFile("bild.png", b"kein bild", content_type="image/png")
        response = self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": fake, "sort_order": 0})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(product.images.exists())


class AttributeTemplateTests(CatalogAdminTestCase):
    def test_template_crud(self):
        response = self.post(
            "/manage/catalog/attribute-templates/new/",
            {"name": "Größen Kinder", "attribute_name": "Größe", "values": " 98/104 \n\n110/116\n98/104", "sort_order": 0},
        )
        self.assertRedirects(response, "/manage/catalog/attribute-templates/", fetch_redirect_response=False)
        template = AttributeTemplate.objects.get(name="Größen Kinder")
        self.assertEqual(template.value_list, ["98/104", "110/116"])
        page = self.get("/manage/catalog/attribute-templates/")
        self.assertContains(page, "110/116")
        # Reiter unter „Artikel“, kein eigener Menüpunkt mehr
        self.assertContains(page, '<a href="/manage/catalog/attribute-templates/" class="active">Merkmalsvorlagen</a>', html=True)
        self.assertContains(page, '<a href="/manage/catalog/products/" class="">Artikel</a>', html=True)
        self.assertContains(self.get("/manage/catalog/products/"), '<a href="/manage/catalog/products/" class="active">Artikel</a>', html=True)
        for path, label in (("/manage/catalog/categories/", "Kategorien"), ("/manage/catalog/manufacturers/new/", "Hersteller"),
                            ("/manage/catalog/suppliers/", "Lieferanten")):
            self.assertContains(self.get(path), f'<a href="{path.removesuffix("new/")}" class="active">{label}</a>', html=True)
        self.post(f"/manage/catalog/attribute-templates/{template.pk}/delete/")
        self.assertFalse(AttributeTemplate.objects.filter(pk=template.pk).exists())

    def test_template_validation(self):
        response = self.post(
            "/manage/catalog/attribute-templates/new/",
            {"name": "größen erwachsene", "attribute_name": "Größe", "values": " ; ; ", "sort_order": 0},
        )
        self.assertContains(response, "bereits vergeben")
        self.assertContains(response, "mindestens einen Wert")


class SimpleListTests(CatalogAdminTestCase):
    def test_category_crud(self):
        response = self.post("/manage/catalog/categories/new/", {"name": "Jacken", "sort_order": 1})
        self.assertRedirects(response, "/manage/catalog/categories/", fetch_redirect_response=False)
        category = Category.objects.get(name="Jacken")
        self.assertContains(self.get("/manage/catalog/categories/"), f'href="/manage/catalog/categories/{category.pk}/"')
        self.post(f"/manage/catalog/categories/{category.pk}/", {"name": "Jacken & Westen", "sort_order": 1})
        category.refresh_from_db()
        self.assertEqual(category.name, "Jacken & Westen")
        self.post(f"/manage/catalog/categories/{category.pk}/delete/")
        self.assertFalse(Category.objects.filter(pk=category.pk).exists())

    def test_supplier_in_use_cannot_be_deleted(self):
        self.create_product()
        edit_page = self.get(f"/manage/catalog/suppliers/{self.supplier.pk}/")
        self.assertContains(edit_page, "noch von Artikeln verwendet")
        self.assertNotContains(edit_page, f"/manage/catalog/suppliers/{self.supplier.pk}/delete/")
        response = self.post(f"/manage/catalog/suppliers/{self.supplier.pk}/delete/", follow=True)
        self.assertContains(response, "noch von Artikeln verwendet")
        self.assertTrue(Supplier.objects.filter(pk=self.supplier.pk).exists())

    def test_shipper_with_fee(self):
        wholesaler = Supplier.objects.create(name="Großhandel")
        self.supplier.external_item_fee = Decimal("1.50")
        self.supplier.save()
        product = self.create_product(shipper=wholesaler.pk, shipper_sku="GH-9")
        self.assertEqual((product.shipper, product.shipper_sku, product.external_item_fee), (wholesaler, "GH-9", Decimal("1.50")))
        page = self.get(f"/manage/catalog/products/{product.pk}/attributes/")
        self.assertContains(page, "enthalten die Gebühr von 1,50")
        self.assertContains(page, "Versand: Großhandel")  # Kopfzeile
        self.assertContains(self.get("/manage/catalog/products/"), "Versand: Großhandel · GH-9")
        # Als Versender in Gebrauch: nicht löschbar
        self.assertNotContains(self.get(f"/manage/catalog/suppliers/{wholesaler.pk}/"), "/delete/")
        self.post(f"/manage/catalog/suppliers/{wholesaler.pk}/delete/")
        self.assertTrue(Supplier.objects.filter(pk=wholesaler.pk).exists())

    def test_shipper_must_differ_from_supplier(self):
        payload = {"name": "Jacke", "supplier": self.supplier.pk, "shipper": self.supplier.pk,
                   "base_price": "40.00", "is_active": "on"}
        response = self.post("/manage/catalog/products/new/", payload)
        self.assertContains(response, "Der Versender ist der Lieferant selbst")
        self.assertFalse(Product.objects.exists())

    def test_fee_and_shipper_sku_dropped_without_shipper(self):
        product = self.create_product(shipper_sku="X", external_fee="2.00")
        self.assertEqual((product.shipper_sku, product.external_fee, product.external_item_fee), ("", None, Decimal("0")))

    def test_create_supplier_on_own_page(self):
        response = self.post("/manage/catalog/suppliers/new/", {"name": "Teamsport AG"})
        self.assertRedirects(response, "/manage/catalog/suppliers/", fetch_redirect_response=False)
        supplier = Supplier.objects.get(name="Teamsport AG")
        self.assertContains(self.get(f"/manage/catalog/suppliers/{supplier.pk}/"), f"/manage/catalog/suppliers/{supplier.pk}/delete/")

    def test_manufacturer_crud_and_product(self):
        response = self.post("/manage/catalog/manufacturers/new/", {"name": "James & Nicholson", "website": ""})
        self.assertRedirects(response, "/manage/catalog/manufacturers/", fetch_redirect_response=False)
        maker = Manufacturer.objects.get(name="James & Nicholson")
        self.assertContains(self.get("/manage/catalog/manufacturers/"), f'href="/manage/catalog/manufacturers/{maker.pk}/"')
        duplicate = self.post("/manage/catalog/manufacturers/new/", {"name": "james & nicholson"})
        self.assertContains(duplicate, "bereits vergeben")

        product = self.create_product(manufacturer=maker.pk)
        self.assertEqual(product.manufacturer, maker)
        response = self.post(f"/manage/catalog/manufacturers/{maker.pk}/delete/", follow=True)
        self.assertContains(response, "noch von Artikeln verwendet")

        product.delete()
        self.post(f"/manage/catalog/manufacturers/{maker.pk}/delete/")
        self.assertFalse(Manufacturer.objects.exists())

    def test_finishings_on_product(self):
        response = self.post("/manage/catalog/finishings/new/", {"name": "Siebdruck", "effect": "print", "sort_order": 0})
        self.assertRedirects(response, "/manage/catalog/finishings/", fetch_redirect_response=False)
        screen = Finishing.objects.get(name="Siebdruck")
        product = self.create_product()
        self.assertContains(self.get(f"/manage/catalog/products/{product.pk}/finishings/"), 'id="veredelung"')

        data = {
            "finishings-TOTAL_FORMS": "1", "finishings-INITIAL_FORMS": "0",
            "finishings-0-finishing": screen.pk, "finishings-0-surcharge": "2.50",
            "finishings-0-personalization_surcharge": "1.00", "finishings-0-sort_order": "0",
        }
        response = self.post(f"/manage/catalog/products/{product.pk}/finishings/", data)
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/finishings/", fetch_redirect_response=False)
        finishing = product.finishings.get()
        self.assertEqual((finishing.surcharge, finishing.personalization_surcharge), (Decimal("2.50"), Decimal("1.00")))

        response = self.post(f"/manage/catalog/finishings/{screen.pk}/delete/", follow=True)
        self.assertContains(response, "noch von Artikeln verwendet")

        data.update({"finishings-INITIAL_FORMS": "1", "finishings-0-id": finishing.pk, "finishings-0-DELETE": "on"})
        self.post(f"/manage/catalog/products/{product.pk}/finishings/", data)
        self.assertFalse(product.finishings.exists())

    def test_pages_render(self):
        for path in ["/manage/catalog/suppliers/", "/manage/catalog/suppliers/new/", "/manage/catalog/manufacturers/",
                     "/manage/catalog/finishings/", "/manage/catalog/finishings/new/",
                     "/manage/catalog/manufacturers/new/", "/manage/catalog/categories/",
                     "/manage/catalog/categories/new/", "/manage/catalog/attribute-templates/",
                     "/manage/catalog/attribute-templates/new/", f"/manage/catalog/attribute-templates/{self.adult.pk}/",
                     "/manage/catalog/products/new/"]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path).status_code, 200)


class ReorderTests(CatalogAdminTestCase):
    """Reihenfolge per Drag & Drop: neue Einträge ans Ende, Umsortieren sofort gespeichert."""

    def reorder(self, kind, ids):
        return self.client.post(
            f"/manage/reorder/{kind}/", json.dumps({"ids": ids}), content_type="application/json",
            headers={"Accept": "application/json"},
        )

    def test_new_entries_go_to_the_end_and_forms_have_no_order_field(self):
        for name in ("Jacken", "Shirts", "Mützen"):
            self.post("/manage/catalog/categories/new/", {"name": name})
        self.assertEqual([(c.name, c.sort_order) for c in Category.objects.all()], [("Jacken", 0), ("Shirts", 1), ("Mützen", 2)])
        self.assertNotContains(self.get("/manage/catalog/categories/new/"), 'name="sort_order"')

    def test_reorder_saves_immediately(self):
        a, b, c = (Category.objects.create(name=n) for n in ("A", "B", "C"))  # alle 0: Reihenfolge nach Name
        response = self.reorder("categories", [c.pk, a.pk, b.pk])
        self.assertEqual(response.json()["ok"], True)
        self.assertEqual([x.name for x in Category.objects.all()], ["C", "A", "B"])
        self.assertEqual([x.sort_order for x in Category.objects.all()], [0, 1, 2])

    def test_partial_list_swaps_places_only(self):
        a, b, c, d = (Category.objects.create(name=n, sort_order=i) for i, n in enumerate("ABCD"))
        self.reorder("categories", [d.pk, b.pk])  # z. B. gefilterte Ansicht mit B und D
        self.assertEqual([x.name for x in Category.objects.all()], ["A", "D", "C", "B"])

    def test_scoped_lists_and_invalid_requests(self):
        product = self.create_product()
        other = self.create_product(name="Hose")
        mine = self.add_colors(product, "Rot", "Blau")
        theirs = self.add_colors(other, "Grün")
        response = self.reorder("attribute-values", [mine["Blau"].pk, mine["Rot"].pk])
        self.assertEqual(response.status_code, 200)
        self.assertEqual([v.value for v in AttributeValue.objects.filter(attribute__product=product)], ["Blau", "Rot"])
        self.assertEqual(self.reorder("attribute-values", [mine["Rot"].pk, theirs["Grün"].pk]).status_code, 400)
        self.assertEqual(self.reorder("suppliers", [1]).status_code, 400)
        self.assertEqual(self.reorder("categories", ["x"]).status_code, 400)
        self.assertEqual(self.reorder("categories", [999999]).status_code, 400)

    def test_customers_cannot_reorder(self):
        customer = User.objects.create_user(
            "kunde@example.org", PASSWORD, email_verified_at=timezone.now(), status=User.Status.ACTIVE
        )
        category = Category.objects.create(name="A")
        self.client.force_login(customer)
        self.assertEqual(self.reorder("categories", [category.pk]).status_code, 403)

    def test_lists_offer_drag_handles(self):
        product = self.create_product()
        self.add_colors(product, "Rot")
        Category.objects.create(name="A")
        self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": png_upload()})
        PersonalizationField.objects.create(product=product, label="Name")
        for url, kind in (
            ("/manage/catalog/categories/", "categories"),
            ("/manage/catalog/products/", "products"),
            (f"/manage/catalog/products/{product.pk}/attributes/", "attributes"),
            (f"/manage/catalog/products/{product.pk}/images/", "product-images"),
            (f"/manage/catalog/products/{product.pk}/personalization/", "personalization-fields"),
        ):
            with self.subTest(url=url):
                response = self.get(url)
                self.assertContains(response, f'data-sortable="/manage/reorder/{kind}/"')
                self.assertContains(response, "js/sortable.js")


class ProductGroupingTests(CatalogAdminTestCase):
    """Artikelliste nach Kategorien wie im Shop; Knopf „Alphabetisch sortieren“."""

    def setUp(self):
        super().setUp()
        self.shirts = Category.objects.create(name="Shirts", sort_order=0)
        self.jackets = Category.objects.create(name="Jacken", sort_order=1)

    def product(self, name, category=None, sort_order=0):
        return Product.objects.create(
            name=name, supplier=self.supplier, base_price=Decimal("10"), category=category, sort_order=sort_order
        )

    def test_list_is_grouped_like_the_shop(self):
        self.product("Softshell", self.jackets)
        self.product("Polo", self.shirts)
        self.product("Tasse")
        response = self.get("/manage/catalog/products/")
        groups = [(c.name if c else None, [p.name for p in items]) for c, items in response.context["groups"]]
        self.assertEqual(groups, [("Shirts", ["Polo"]), ("Jacken", ["Softshell"]), (None, ["Tasse"])])
        self.assertContains(response, "Ohne Kategorie")
        self.assertContains(response, 'data-sortable="/manage/reorder/products/"', count=3)

    def test_reorder_stays_within_a_category(self):
        a = self.product("A", self.shirts, 0)
        b = self.product("B", self.shirts, 1)
        jacket = self.product("C", self.jackets, 0)
        self.assertEqual(ReorderTests.reorder(self, "products", [b.pk, a.pk]).status_code, 200)
        self.assertEqual([p.name for p in Product.objects.filter(category=self.shirts)], ["B", "A"])
        self.assertEqual(ReorderTests.reorder(self, "products", [a.pk, jacket.pk]).status_code, 400)
        loose = [self.product("X"), self.product("Y")]
        self.assertEqual(ReorderTests.reorder(self, "products", [loose[1].pk, loose[0].pk]).status_code, 200)
        self.assertEqual([p.name for p in Product.objects.filter(category=None)], ["Y", "X"])

    def test_changing_the_category_moves_the_product_to_the_end(self):
        self.product("Softshell", self.jackets, 0)
        self.product("Parka", self.jackets, 1)
        polo = self.create_product(name="Polo", category=self.shirts.pk)
        self.post(f"/manage/catalog/products/{polo.pk}/", {
            "name": "Polo", "supplier": self.supplier.pk, "base_price": "40.00", "is_active": "on",
            "category": self.jackets.pk,
        })
        self.assertEqual([p.name for p in Product.objects.filter(category=self.jackets)], ["Softshell", "Parka", "Polo"])

    def test_sort_products_alphabetically_per_category(self):
        self.product("zipper", self.shirts, 0)
        self.product("Äpfel-Shirt", self.shirts, 1)
        self.product("Basic", self.shirts, 2)
        self.product("Weste", self.jackets, 0)
        self.product("Anorak", self.jackets, 1)
        response = self.post("/manage/reorder/products/alphabetical/", {})
        self.assertRedirects(response, "/manage/catalog/products/", fetch_redirect_response=False)
        self.assertEqual([p.name for p in Product.objects.filter(category=self.shirts)], ["Äpfel-Shirt", "Basic", "zipper"])
        self.assertEqual([p.name for p in Product.objects.filter(category=self.jackets)], ["Anorak", "Weste"])
        self.assertEqual([p.sort_order for p in Product.objects.filter(category=self.jackets)], [0, 1])

    def test_sort_categories_alphabetically(self):
        Category.objects.create(name="Accessoires", sort_order=2)
        self.assertContains(self.get("/manage/catalog/categories/"), "/manage/reorder/categories/alphabetical/")
        response = self.post("/manage/reorder/categories/alphabetical/", {})
        self.assertRedirects(response, "/manage/catalog/categories/", fetch_redirect_response=False)
        self.assertEqual([c.name for c in Category.objects.all()], ["Accessoires", "Jacken", "Shirts"])

    def test_alphabetical_only_for_supported_lists_and_by_post(self):
        self.assertEqual(self.post("/manage/reorder/colors/alphabetical/", {}).status_code, 404)
        self.assertEqual(self.get("/manage/reorder/categories/alphabetical/").status_code, 405)

    def test_lists_with_usage_count_keep_the_saved_order(self):
        Category.objects.create(name="Accessoires", sort_order=0)  # gleiche Nummer wie Shirts: nach Name
        self.product("Polo", self.shirts)
        names = [c.name for c in self.get("/manage/catalog/categories/").context["objects"]]
        self.assertEqual(names, ["Accessoires", "Shirts", "Jacken"])


class CatalogNavigationTests(CatalogAdminTestCase):
    """Hauptpunkt „Katalog“ mit allen Reitern; „Veredelung“ ist kein eigener Hauptpunkt mehr."""

    def test_catalog_menu_is_active_on_every_catalog_page(self):
        product = self.create_product()
        pages = {
            "/manage/catalog/products/": "Artikel",
            "/manage/catalog/categories/": "Kategorien",
            "/manage/catalog/attribute-templates/": "Merkmalsvorlagen",
            "/manage/catalog/finishings/": "Veredelungen",
            "/manage/catalog/colors/": "Farben",
            "/manage/catalog/fonts/": "Schriften",
            "/manage/catalog/motifs/": "Motive",
            "/manage/catalog/manufacturers/": "Hersteller",
            "/manage/catalog/suppliers/": "Lieferanten",
            "/manage/catalog/transfer/": "Import/Export",
        }
        for url, tab in pages.items():
            with self.subTest(url=url):
                page = self.get(url)
                self.assertContains(page, '<a href="/manage/catalog/products/" class="active"><svg', html=False)
                self.assertContains(page, ">Katalog</a>", html=False)
                self.assertNotContains(page, "/manage/catalog/finishings/\" class=\"\"><svg", html=False)
                self.assertContains(page, f'class="active">{tab}</a>', count=1, html=False)
                self.assertContains(page, 'class="tabs-sep"', count=3)
        # Unterseiten eines Artikels: „Katalog“ bleibt hervorgehoben
        page = self.get(f"/manage/catalog/products/{product.pk}/finishings/")
        self.assertContains(page, '<a href="/manage/catalog/products/" class="active"><svg', html=False)

    def test_no_separate_finishing_menu(self):
        page = self.get("/manage/catalog/products/")
        nav = page.content.decode().split('<nav class="subnav">')[1].split("</nav>")[0]
        self.assertIn("Katalog", nav)
        self.assertNotIn("Veredelung", nav)
        self.assertNotIn(">Artikel<", nav)
