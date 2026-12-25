"""Lieferantenliste über den Import-Dialog (Stufe 4 aus docs/DOKUMENTATION.md, Teil 3).

Ersetzt den früheren Befehl import_catalog: Die Liste wird in ein Katalog-Archiv umgewandelt und läuft
durch denselben Import mit Vorschau.
"""

import io
import json
import shutil
import tempfile
import zipfile
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image, ImageFont

from catalog.models import AttributeValue, CatalogImport, Category, Color, Finishing, Font, Manufacturer, Product, Supplier
from catalog.services import variant_key
from catalog.transfer import supplier_list
from catalog.transfer.importer import Archive, ImportFileError, run_import
from designer.models import Design, Layer
from tests.backoffice.base import BackofficeTestCase

MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


def jpeg(color="green", size=(40, 60)):
    buffer = io.BytesIO()
    image = Image.new("RGB", size, "white")
    image.paste(Image.new("RGB", (size[0] // 2, size[1] // 2), color), (size[0] // 4, size[1] // 4))
    image.save(buffer, "JPEG")
    return buffer.getvalue()


def catalog_data(**overrides):
    data = {
        "supplier": "Shirtschleuder Ilmenau",
        "categories": ["Hoodies", "Accessoires"],
        "colors": ["Lime Green", "Purple"],
        "sizes": ["XS", "S", "M", "One Size"],
        "products": [
            {
                "name": "College Hoodie", "sku": "JH001", "category": "Hoodies", "manufacturer": "Just Hoods",
                "price": "36.00", "description": "Inklusive Aufdruck.", "name_surcharge": "5.00",
                "name_area": [55, 27, 24, 7], "finishing": "Siebdruck",
                "colors": [
                    {"name": "Lime Green", "sizes": ["S", "M"], "image": "bilder/lime.jpg"},
                    {"name": "Purple", "sizes": ["XS", "S", "M"], "image": "bilder/purple.jpg"},
                ],
            },
            {
                "name": "Gymsac", "sku": "BG10", "category": "Accessoires", "manufacturer": "BagBase",
                "price": "12", "colors": [{"name": "Lime Green", "sizes": ["One Size"], "image": "bilder/lime.jpg"}],
            },
        ],
    }
    data.update(overrides)
    return data


def zip_list(data, images=None, folder=""):
    images = {"bilder/lime.jpg": jpeg("green"), "bilder/purple.jpg": jpeg("purple")} if images is None else images
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr(f"{folder}katalog.json", json.dumps(data))
        for name, content in images.items():
            archive.writestr(f"{folder}{name}", content)
    return target.getvalue()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class SupplierListTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.font = Font(name="Vereinsschrift")
        self.font.file.save("schrift.ttf", ContentFile(ImageFont.load_default(20).font_bytes), save=True)

    def convert(self, data=None, raw=None):
        converted = supplier_list.convert(io.BytesIO(raw if raw is not None else zip_list(data or catalog_data())))
        return converted.read()

    def import_list(self, data=None, raw=None, mode="merge", dry_run=False):
        report = run_import(Archive(io.BytesIO(self.convert(data, raw))), mode=mode, dry_run=dry_run)
        self.assertEqual(report.errors, [])
        return report

    def assertConvertError(self, message, data=None, raw=None):
        before = Product.objects.count()
        with self.assertRaisesMessage(ImportFileError, message):
            self.convert(data, raw)
        self.assertEqual(Product.objects.count(), before)


class ConversionTests(SupplierListTestCase):
    def test_creates_products(self):
        report = self.import_list()
        self.assertEqual(report.counts["products"]["created"], 2)
        self.assertEqual(report.warnings, [])

        hoodie = Product.objects.get(supplier_sku="JH001")
        self.assertEqual(hoodie.supplier, Supplier.objects.get(name="Shirtschleuder Ilmenau"))
        self.assertEqual(hoodie.manufacturer, Manufacturer.objects.get(name="Just Hoods"))
        self.assertEqual(hoodie.category, Category.objects.get(name="Hoodies"))
        self.assertEqual(hoodie.base_price, Decimal("36.00"))
        self.assertEqual(hoodie.description, "Inklusive Aufdruck.")
        self.assertEqual(list(Category.objects.order_by("sort_order").values_list("name", flat=True)), ["Hoodies", "Accessoires"])

        values = lambda name: AttributeValue.objects.get(attribute__product=hoodie, value=name)  # noqa: E731
        lime, purple, xs, s = values("Lime Green"), values("Purple"), values("XS"), values("S")
        self.assertEqual(hoodie.variants.count(), 6)
        # XS gibt es nur in Purple
        self.assertFalse(hoodie.variants.get(key=variant_key([lime.pk, xs.pk])).is_available)
        self.assertTrue(hoodie.variants.get(key=variant_key([purple.pk, xs.pk])).is_available)
        self.assertTrue(hoodie.variants.get(key=variant_key([lime.pk, s.pk])).is_available)
        self.assertEqual([a.name for a in hoodie.attributes.all()], ["Farbe", "Größe"])
        self.assertEqual(list(hoodie.attributes.get(name="Größe").values.values_list("value", flat=True)), ["XS", "S", "M"])

        images = list(hoodie.images.order_by("sort_order"))
        self.assertEqual([list(i.restrict_to.all()) for i in images], [[lime], [purple]])
        self.assertTrue(images[0].image.name.startswith("products/"))
        self.assertTrue(images[0].original)
        with images[0].image.open("rb") as handle, Image.open(handle) as image:
            self.assertEqual(image.width, image.height)  # standardisiert wie beim Hochladen

        field = hoodie.personalization_fields.get()
        self.assertEqual((field.label, field.surcharge), ("Name", Decimal("5.00")))
        self.assertEqual((field.allowed_chars, field.extra_chars, field.max_length), ("letters", "-.'", 15))
        self.assertEqual([str(f) for f in hoodie.finishings.all()], ["Siebdruck"])
        layers = Layer.objects.filter(personalization=field).select_related("design")
        self.assertEqual(sorted(layer.design.image_id for layer in layers), sorted(i.pk for i in images))
        self.assertTrue(all((l.font, l.text, l.color) == (self.font, "MUSTERMANN", "#000000") for l in layers))
        # Senkrecht mittig im Bereich 27 % bis 34 % des Fotos, umgerechnet auf das quadratische Artikelbild
        from catalog import images as image_files
        frame = image_files.original_frame(images[0])
        left, top, width, height = frame.area(55, 27, 24, 7)
        middle = sum(y for _, y in layers[0].corners) / 4 * 100
        self.assertAlmostEqual(middle, top + height / 2, delta=height)

        bag = Product.objects.get(supplier_sku="BG10")
        self.assertFalse(bag.personalization_fields.exists())
        self.assertFalse(Design.objects.filter(image__product=bag).exists())
        self.assertEqual(list(bag.images.get().restrict_to.all()), [])  # nur eine Farbe: allgemeines Bild

    def test_second_import_matches_existing(self):
        self.import_list()
        report = self.import_list(mode="add")
        self.assertEqual(report.counts["products"], {"created": 0, "updated": 0, "unchanged": 0, "skipped": 2})
        report = self.import_list(mode="merge")
        self.assertEqual(report.counts["products"]["unchanged"], 2)  # feste Kennungen: nichts doppelt
        self.assertEqual(report.warnings, [])
        self.assertEqual(Product.objects.count(), 2)
        self.assertEqual(Manufacturer.objects.count(), 2)
        self.assertEqual(Layer.objects.count(), 2)

        data = catalog_data()
        data["products"][0]["price"] = "38"
        data["products"][0]["colors"][0]["sizes"] = ["XS", "S", "M"]
        report = self.import_list(data)
        details = report.changes[0]["details"]
        self.assertIn("Grundpreis (€): 36,00 → 38,00", details)
        self.assertIn("Variante Lime Green / XS: lieferbar: nein → ja", details)

    def test_existing_master_data_stay_unchanged(self):
        supplier = Supplier.objects.create(name="shirtschleuder ilmenau", external_item_fee=Decimal("2"), email="a@example.org")
        Category.objects.create(name="Hoodies", sort_order=7)
        self.import_list()
        supplier.refresh_from_db()
        self.assertEqual((supplier.external_item_fee, supplier.email), (Decimal("2.00"), "a@example.org"))
        self.assertEqual(Category.objects.get(name="Hoodies").sort_order, 7)
        self.assertEqual(Supplier.objects.count(), 1)

    def test_shipper_and_fee(self):
        data = catalog_data()
        data["products"][1].update({"shipper": "Textilgroßhandel", "shipper_sku": "BG10-L", "external_fee": "1.20"})
        self.import_list(data)
        bag = Product.objects.get(supplier_sku="BG10")
        self.assertEqual((bag.shipper.name, bag.shipper_sku, bag.external_item_fee), ("Textilgroßhandel", "BG10-L", Decimal("1.20")))
        self.assertIsNone(Product.objects.get(supplier_sku="JH001").shipper)

    def test_shipper_must_not_be_supplier(self):
        data = catalog_data()
        data["products"][1]["shipper"] = "shirtschleuder ilmenau"
        self.assertConvertError("Der Versender ist der Lieferant selbst", data)

    def test_json_without_images(self):
        data = catalog_data()
        for product in data["products"]:
            product.pop("name_area", None)
            for color in product["colors"]:
                del color["image"]
        self.import_list(raw=json.dumps(data).encode())
        self.assertEqual(Product.objects.count(), 2)
        self.assertConvertError("Bitte die JSON-Datei zusammen mit den Bildern als ZIP-Datei hochladen", raw=json.dumps(catalog_data()).encode())

    def test_json_in_subfolder(self):
        self.import_list(raw=zip_list(catalog_data(), folder="liste/"))
        self.assertEqual(Product.objects.count(), 2)

    def test_missing_or_escaping_image(self):
        self.assertConvertError("Bild nicht gefunden", raw=zip_list(catalog_data(), {"bilder/lime.jpg": jpeg()}))
        data = catalog_data()
        data["products"][1]["colors"][0]["image"] = "../geheim.jpg"
        self.assertConvertError("Bild nicht gefunden", data)
        self.assertConvertError("beschädigt oder kein Bild", raw=zip_list(catalog_data(), {"bilder/lime.jpg": b"x", "bilder/purple.jpg": b"y"}))

    def test_not_a_supplier_list(self):
        self.assertConvertError("kein gültiges JSON", raw=b"{kaputt")
        self.assertConvertError("es fehlt „products“", raw=b'{"supplier": "X"}')
        self.assertConvertError("mehrere JSON-Dateien", raw=zip_list(catalog_data(), {"zwei.json": b"{}"}))

    def test_name_surcharge_needs_a_font(self):
        self.font.delete()
        self.assertConvertError("Schrift")

    def test_name_color_from_palette(self):
        white = Color.objects.create(name="Weiß", hex="#ffffff")
        self.import_list(catalog_data(name_color="weiß"))
        self.assertEqual({l.palette_color for l in Layer.objects.all()}, {white})
        self.assertEqual({l.color for l in Layer.objects.all()}, {"#ffffff"})
        self.assertConvertError("„Gold“ gibt es nicht in der Farbpalette", catalog_data(name_color="Gold"))

    def test_named_font_must_exist(self):
        self.assertConvertError("„Andere“ gibt es nicht", catalog_data(font="Andere"))

    def test_name_area_must_fit_into_the_image(self):
        data = catalog_data()
        data["products"][0]["name_area"] = [80, 27, 24, 7]
        self.assertConvertError("ins Bild passen", data)

    def test_name_field_settings(self):
        self.import_list(catalog_data(name_field={"allowed_chars": "letters_digits", "extra_chars": "| # ( )", "max_length": 20}))
        field = Product.objects.get(supplier_sku="JH001").personalization_fields.get()
        self.assertEqual(
            (field.label, field.allowed_chars, field.extra_chars, field.max_length), ("Name", "letters_digits", "|#()", 20)
        )

    def test_invalid_name_field_settings(self):
        self.assertConvertError("name_field", catalog_data(name_field={"allowed_chars": "alles"}))
        self.assertConvertError("unbekannte Angaben farbe", catalog_data(name_field={"farbe": "rot"}))

    def test_several_finishings_with_surcharges(self):
        data = catalog_data()
        data["products"][1]["finishing"] = [
            {"name": "Flex"}, {"name": "Bestickung", "surcharge": "8", "personalization_surcharge": "2.50"},
        ]
        self.import_list(data)
        finishings = Product.objects.get(supplier_sku="BG10").finishings.all()
        self.assertEqual(
            [(str(f), f.surcharge, f.personalization_surcharge) for f in finishings],
            [("Flex", Decimal("0"), Decimal("0")), ("Bestickung", Decimal("8"), Decimal("2.50"))],
        )
        self.assertEqual(Finishing.objects.count(), 3)

    def test_invalid_finishing(self):
        data = catalog_data()
        data["products"][1]["finishing"] = [{"name": "Flex", "surcharge": "viel"}]
        self.assertConvertError("ist kein Preis", data)

    def test_sync_deactivates_products_of_this_supplier_only(self):
        self.import_list()
        own = Product.objects.create(name="Alter Artikel", supplier=Supplier.objects.get(name="Shirtschleuder Ilmenau"), base_price=1)
        other = Product.objects.create(name="Fremder Artikel", supplier=Supplier.objects.create(name="Anderer"), base_price=1)
        data = catalog_data()
        data["products"] = data["products"][:1]
        report = self.import_list(data, mode="sync")
        own.refresh_from_db()
        other.refresh_from_db()
        self.assertFalse(own.is_active)
        self.assertTrue(other.is_active)
        self.assertFalse(Product.objects.get(supplier_sku="BG10").is_active)
        self.assertTrue(Product.objects.get(supplier_sku="JH001").is_active)
        labels = {c["label"] for c in report.changes}
        self.assertEqual(labels, {"Artikel „Alter Artikel“", "Artikel „Gymsac“"})


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class SupplierListViewTests(BackofficeTestCase):
    URL = "/manage/catalog/transfer/"

    def setUp(self):
        Font.objects.create(name="Vereinsschrift", file=ContentFile(ImageFont.load_default(20).font_bytes, name="v.ttf"))

    def upload(self, content, name):
        return self.client.post(self.URL + "import/", {"file": SimpleUploadedFile(name, content), "mode": "merge"})

    def test_upload_preview_apply(self):
        self.client.force_login(self.admin)
        response = self.upload(zip_list(catalog_data()), "shirtschleuder.zip")
        imp = CatalogImport.objects.get()
        self.assertRedirects(response, f"{self.URL}import/{imp.pk}/")
        self.assertEqual(imp.kind, CatalogImport.Kind.SUPPLIER_LIST)
        self.assertEqual(imp.sections, ["products"])
        page = self.get(f"{self.URL}import/{imp.pk}/")
        self.assertContains(page, "Lieferantenliste von „Shirtschleuder Ilmenau“")
        self.assertContains(page, "Abgleichen")
        self.post(f"{self.URL}import/{imp.pk}/", {"action": "apply", "mode": "merge", "sections": ["products"]})
        imp.refresh_from_db()
        self.assertEqual(imp.status, CatalogImport.Status.DONE)
        self.assertEqual(Product.objects.count(), 2)
        self.assertContains(self.get(f"{self.URL}import/{imp.pk}/protocol/"), "Lieferantenliste, Betriebsart: Zusammenführen")
        history = self.get(self.URL)
        self.assertContains(history, "Verlauf")
        self.assertContains(history, "shirtschleuder.zip")
        self.assertContains(history, "2 Artikel neu, 6 weitere Änderungen")

    def test_json_upload_and_errors(self):
        self.client.force_login(self.admin)
        data = catalog_data()
        for product in data["products"]:
            product.pop("name_area", None)
            for color in product["colors"]:
                del color["image"]
        response = self.upload(json.dumps(data).encode(), "liste.json")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(CatalogImport.objects.get().kind, CatalogImport.Kind.SUPPLIER_LIST)
        response = self.upload(b'{"supplier": "X", "products": []}', "leer.json")
        self.assertContains(response, "Die Datei enthält keine Artikel", status_code=400)
        response = self.upload(b"x", "liste.txt")
        self.assertContains(response, "Lieferantenliste (.json) wählen", status_code=400)
