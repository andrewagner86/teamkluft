"""Export des Katalogs (Stufe 1 aus docs/DOKUMENTATION.md, Teil 3) und der gesperrte Ordner private/."""

import hashlib
import io
import json
import shutil
import tempfile
import uuid
import zipfile
from decimal import Decimal
from pathlib import Path

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image, ImageFont

from catalog.models import (
    AttributeTemplate,
    Category,
    Color,
    ColorShade,
    Finishing,
    Font,
    Manufacturer,
    PersonalizationField,
    Product,
    ProductFinishing,
    ProductImage,
    Supplier,
)
from catalog.services import add_values, sync_variants
from catalog.transfer import export, schema
from catalog.transfer.export import ExportOptions
from designer import services as design_services
from designer.models import Layer, Motif
from tests.backoffice.base import BackofficeTestCase

MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")
CORNERS = [[0.25, 0.25], [0.75, 0.25], [0.75, 0.4], [0.25, 0.4]]


def png(color="white", size=(120, 120)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def read_archive(data):
    archive = zipfile.ZipFile(io.BytesIO(data))
    manifest = json.loads(archive.read(schema.MANIFEST))
    catalog = json.loads(archive.read(schema.CATALOG))
    return archive, manifest, catalog


def export_bytes(**options):
    target = io.BytesIO()
    export.write_archive(ExportOptions(**options), target, "Verein A")
    return target.getvalue()


def make_catalog(test):
    """Ein kleiner, vollständiger Katalog: Stammdaten, Palette, Schrift, Motiv und drei Artikel."""
    test.supplier = Supplier.objects.create(
        name="Veredler", contact_person="Vera Veredler", email="vera@example.org", phone="0123", customer_number="K-42",
        external_item_fee=Decimal("1.50"),
    )
    test.shipper = Supplier.objects.create(name="Großhandel")
    test.unused_supplier = Supplier.objects.create(name="Nie verwendet")
    test.manufacturer = Manufacturer.objects.create(name="Just Hoods", website="https://example.org")
    test.hoodies = Category.objects.create(name="Hoodies", sort_order=1)
    test.shirts = Category.objects.create(name="T-Shirts", sort_order=2)
    test.template = AttributeTemplate.objects.create(name="Größen Erwachsene", attribute_name="Größe", values="S\nM\nL")
    test.stick = Finishing.objects.create(name="Stick", effect=Finishing.Effect.EMBROIDERY, sort_order=1)
    test.druck = Finishing.objects.create(name="Siebdruck", sort_order=2)
    test.unused_finishing = Finishing.objects.create(name="Flock", sort_order=3)
    test.red = Color.objects.create(name="Vereinsrot", hex="#c8102e")
    ColorShade.objects.create(color=test.red, finishing=test.druck, cmyk="0/100/80/5", code="HKS 13")
    test.font = Font.objects.create(name="Vereinsschrift", file=ContentFile(ImageFont.load_default(20).font_bytes, name="v.ttf"))
    test.motif = Motif.objects.create(
        name="Wappen", source=ContentFile(b"%PDF-1.4 Wappen", name="wappen.pdf"),
        image=ContentFile(png("red"), name="wappen.png"),
    )

    test.hoodie = Product.objects.create(
        name="College Hoodie", category=test.hoodies, manufacturer=test.manufacturer, supplier=test.supplier,
        supplier_sku="JH001", shipper=test.shipper, shipper_sku="GH-1", base_price=Decimal("36"),
        size_chart=ContentFile(png("gray"), name="chart.png"),
    )
    add_values(test.hoodie, "Farbe", ["Rot", "Blau"])
    add_values(test.hoodie, "Größe", ["M", "XXL"], surcharges={"XXL": Decimal("2")})
    sync_variants(test.hoodie)
    variant = next(v for v in test.hoodie.variants.all() if v.label == "Blau / XXL")
    variant.is_available = False
    variant.price_override = Decimal("40")
    variant.save()
    ProductFinishing.objects.create(product=test.hoodie, finishing=test.stick, surcharge=Decimal("4"))
    test.field = PersonalizationField.objects.create(product=test.hoodie, label="Name auf dem Rücken", surcharge=Decimal("5"))
    test.image = ProductImage.objects.create(product=test.hoodie, image=ContentFile(png("navy"), name="hoodie.png"), alt_text="vorne")
    test.image.restrict_to.set(test.hoodie.attributes.get(name="Farbe").values.filter(value="Rot"))
    design = design_services.start_design(test.image)
    Layer.objects.create(design=design, kind=Layer.Kind.MOTIF, motif=test.motif, corners=CORNERS, sort_order=1)
    Layer.objects.create(
        design=design, kind=Layer.Kind.TEXT, text="MUSTERMANN", font=test.font, palette_color=test.red,
        color="#c8102e", personalization=test.field, corners=CORNERS, sort_order=2,
    )
    # zweites Bild mit demselben Inhalt: liegt im Archiv nur einmal
    test.image2 = ProductImage.objects.create(product=test.hoodie, image=ContentFile(png("navy"), name="hoodie2.png"), sort_order=1)

    test.inactive = Product.objects.create(name="Altes Shirt", category=test.shirts, supplier=test.supplier, base_price=Decimal("10"), is_active=False)
    sync_variants(test.inactive)
    test.loose = Product.objects.create(name="Mütze", supplier=test.supplier, base_price=Decimal("12"))
    sync_variants(test.loose)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ExportTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        make_catalog(self)

    def test_new_records_get_unique_uids(self):
        self.assertIsInstance(self.hoodie.uid, uuid.UUID)
        uids = [obj.uid for obj in [self.supplier, self.shipper, self.hoodies, self.stick, self.red, self.font, self.motif, self.hoodie, self.image, self.field, self.template]]
        self.assertEqual(len(set(uids)), len(uids))

    def test_archive_layout_and_checksums(self):
        archive, manifest, catalog = read_archive(export_bytes())
        self.assertEqual(manifest["format"], "teamkluft-katalog")
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["shop"], "Verein A")
        self.assertEqual(manifest["catalog_sha256"], hashlib.sha256(archive.read(schema.CATALOG)).hexdigest())
        names = set(archive.namelist())
        self.assertEqual(names, {schema.MANIFEST, schema.CATALOG, *manifest["files"]})
        for name, info in manifest["files"].items():
            content = archive.read(name)
            self.assertEqual(hashlib.sha256(content).hexdigest(), info["sha256"])
            self.assertEqual(len(content), info["size"])
            self.assertTrue(name.startswith(f"files/{info['sha256'][:2]}/"))
        self.assertEqual(manifest["missing_files"], [])
        self.assertEqual(manifest["counts"]["products"], 3)

    def test_everything_by_default(self):
        _, manifest, catalog = read_archive(export_bytes())
        self.assertEqual([c["name"] for c in catalog["categories"]], ["Hoodies", "T-Shirts"])
        self.assertEqual({s["name"] for s in catalog["suppliers"]}, {"Veredler", "Großhandel", "Nie verwendet"})
        self.assertEqual([f["name"] for f in catalog["finishings"]], ["Stick", "Siebdruck", "Flock"])
        self.assertEqual(catalog["attribute_templates"][0]["values"], ["S", "M", "L"])
        self.assertEqual([p["name"] for p in catalog["products"]], ["College Hoodie", "Altes Shirt", "Mütze"])

    def test_product_details(self):
        _, manifest, catalog = read_archive(export_bytes())
        hoodie = catalog["products"][0]
        self.assertEqual(hoodie["uid"], str(self.hoodie.uid))
        self.assertEqual((hoodie["category"], hoodie["category_name"]), (str(self.hoodies.uid), "Hoodies"))
        self.assertEqual(hoodie["supplier"], str(self.supplier.uid))
        self.assertEqual(hoodie["shipper_name"], "Großhandel")
        self.assertEqual(hoodie["base_price"], "36.00")
        self.assertIn(hoodie["size_chart"], manifest["files"])
        self.assertEqual([a["name"] for a in hoodie["attributes"]], ["Farbe", "Größe"])
        self.assertEqual(hoodie["attributes"][1]["values"][1], {"value": "XXL", "surcharge": "2.00", "sort_order": 1})
        self.assertEqual(len(hoodie["variants"]), 4)
        blue_xxl = next(v for v in hoodie["variants"] if v["values"] == {"Farbe": "Blau", "Größe": "XXL"})
        self.assertEqual((blue_xxl["is_available"], blue_xxl["price_override"]), (False, "40.00"))
        self.assertEqual(hoodie["finishings"][0]["finishing_name"], "Stick")
        self.assertEqual(hoodie["personalization_fields"][0]["uid"], str(self.field.uid))

    def test_image_and_design(self):
        _, manifest, catalog = read_archive(export_bytes())
        image = catalog["products"][0]["images"][0]
        self.assertEqual(image["uid"], str(self.image.uid))
        self.assertEqual(image["restrict_to"], [{"attribute": "Farbe", "value": "Rot"}])
        # Mit Design geht die Vorlage (das Foto) in die Datei, nicht das gerenderte Bild.
        template = self.image.design.template
        with template.open("rb") as handle:
            self.assertEqual(manifest["files"][image["file"]]["sha256"], hashlib.sha256(handle.read()).hexdigest())
        motif_layer, text_layer = image["design"]["layers"]
        self.assertEqual((motif_layer["motif"], motif_layer["motif_name"]), (str(self.motif.uid), "Wappen"))
        self.assertEqual(text_layer["font"], str(self.font.uid))
        self.assertEqual(text_layer["palette_color"], str(self.red.uid))
        self.assertEqual(text_layer["personalization"], str(self.field.uid))
        self.assertEqual(text_layer["corners"], CORNERS)
        second = catalog["products"][0]["images"][1]
        self.assertIsNone(second["design"])

    def test_identical_files_stored_once(self):
        _, manifest, catalog = read_archive(export_bytes())
        first, second = catalog["products"][0]["images"]
        self.assertEqual(first["file"], second["file"])  # gleicher Inhalt, eine Datei

    def test_contacts_only_on_request(self):
        _, manifest, catalog = read_archive(export_bytes())
        supplier = next(s for s in catalog["suppliers"] if s["name"] == "Veredler")
        self.assertNotIn("email", supplier)
        self.assertNotIn("customer_number", supplier)
        self.assertEqual(supplier["external_item_fee"], "1.50")
        self.assertFalse(manifest["options"]["include_contacts"])

        _, manifest, catalog = read_archive(export_bytes(include_contacts=True))
        supplier = next(s for s in catalog["suppliers"] if s["name"] == "Veredler")
        self.assertEqual((supplier["email"], supplier["customer_number"]), ("vera@example.org", "K-42"))
        self.assertTrue(manifest["options"]["include_contacts"])

    def test_without_inactive_products(self):
        _, _, catalog = read_archive(export_bytes(include_inactive=False))
        self.assertEqual([p["name"] for p in catalog["products"]], ["College Hoodie", "Mütze"])

    def test_by_category_with_dependencies_only(self):
        _, manifest, catalog = read_archive(export_bytes(sections={schema.PRODUCTS}, categories=[self.hoodies.pk]))
        self.assertEqual([p["name"] for p in catalog["products"]], ["College Hoodie"])
        # Abhängigkeiten kommen mit, unbenutzte Stammdaten nicht.
        self.assertEqual([c["name"] for c in catalog["categories"]], ["Hoodies"])
        self.assertEqual({s["name"] for s in catalog["suppliers"]}, {"Veredler", "Großhandel"})
        self.assertEqual([m["name"] for m in catalog["manufacturers"]], ["Just Hoods"])
        self.assertEqual([f["name"] for f in catalog["finishings"]], ["Stick", "Siebdruck"])  # Siebdruck über die Farbe
        self.assertEqual([c["name"] for c in catalog["colors"]], ["Vereinsrot"])
        self.assertEqual([f["name"] for f in catalog["fonts"]], ["Vereinsschrift"])
        self.assertEqual([m["name"] for m in catalog["motifs"]], ["Wappen"])
        self.assertEqual(catalog["attribute_templates"], [])
        self.assertEqual(manifest["options"]["categories"], [str(self.hoodies.uid)])

    def test_uncategorized_with_category_selection(self):
        _, _, catalog = read_archive(export_bytes(sections={schema.PRODUCTS}, categories=[], uncategorized=True))
        self.assertEqual([p["name"] for p in catalog["products"]], ["Mütze"])

    def test_without_media(self):
        archive, manifest, catalog = read_archive(export_bytes(sections={schema.PRODUCTS}, include_media=False))
        hoodie = catalog["products"][0]
        self.assertEqual(hoodie["images"], [])
        self.assertIsNone(hoodie["size_chart"])
        # ohne Designs auch keine Motive und Schriften aus ihnen, also gar keine Dateien
        self.assertEqual(catalog["motifs"], [])
        self.assertEqual(catalog["fonts"], [])
        self.assertEqual(manifest["files"], {})

    def test_sections_without_products(self):
        _, manifest, catalog = read_archive(export_bytes(sections={schema.FONTS, schema.FINISHING}))
        self.assertEqual(catalog["products"], [])
        self.assertEqual(catalog["categories"], [])
        self.assertEqual([f["name"] for f in catalog["fonts"]], ["Vereinsschrift"])
        self.assertEqual(len(catalog["finishings"]), 3)
        self.assertEqual(len(manifest["files"]), 1)

    def test_same_state_same_catalog_json(self):
        first, _, _ = read_archive(export_bytes())
        second, _, _ = read_archive(export_bytes())
        self.assertEqual(first.read(schema.CATALOG), second.read(schema.CATALOG))
        self.assertEqual(first.namelist(), second.namelist())

    def test_missing_file_is_skipped_and_listed(self):
        name = self.image2.image.name
        self.image2.image.storage.delete(name)
        _, manifest, catalog = read_archive(export_bytes())
        self.assertIn(name, manifest["missing_files"])
        self.assertIsNone(catalog["products"][0]["images"][1]["file"])
        self.assertEqual(export.summary(ExportOptions())["missing"], 1)

    def test_summary(self):
        data = export.summary(ExportOptions())
        _, manifest, _ = read_archive(export_bytes())
        self.assertEqual(data["counts"]["products"], 3)
        self.assertTrue(data["has_fonts"] and data["has_motifs"])
        # Die Übersicht zählt nach Speichername, der Export fasst gleiche Inhalte zusammen.
        self.assertGreaterEqual(data["files"], len(manifest["files"]))
        self.assertEqual(export.summary(ExportOptions(sections={schema.MASTER}))["files"], 0)

    def test_filename(self):
        from datetime import date

        self.assertEqual(export.filename("Kirmesverein Wallrabs e.V.", date(2026, 12, 24)), "teamkluft-katalog-kirmesverein-wallrabs-ev-2026-12-24.zip")
        self.assertEqual(export.filename("", date(2026, 12, 24)), "teamkluft-katalog-2026-12-24.zip")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ExportViewTests(BackofficeTestCase):
    URL = "/manage/catalog/transfer/"

    def setUp(self):
        make_catalog(self)

    def test_admins_only(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.get(self.URL).status_code, 403)
        self.assertEqual(self.post(self.URL + "export/", {"sections": ["products"]}).status_code, 403)
        self.assertEqual(self.get(self.URL + "export/summary/?sections=products").status_code, 403)
        self.client.logout()
        self.assertEqual(self.get(self.URL).status_code, 302)

    def test_page_with_tab_and_options(self):
        self.client.force_login(self.admin)
        response = self.get(self.URL)
        self.assertContains(response, 'class="active">Import/Export</a>', html=False)
        self.assertContains(response, "Katalog herunterladen")
        self.assertContains(response, "Kontaktdaten der Lieferanten mitnehmen")
        self.assertContains(response, 'name="categories"', count=2)  # zwei Kategorien zur Auswahl
        html = response.content.decode()
        self.assertRegex(html, r'value="products"[^>]*checked')
        self.assertRegex(html, r'name="include_media"[^>]*checked')
        self.assertNotRegex(html, r'name="include_contacts"[^>]*checked')

    def test_download(self):
        self.client.force_login(self.admin)
        response = self.post(self.URL + "export/", {
            "sections": ["products"], "scope": "categories", "categories": [self.hoodies.pk],
            "include_media": "on", "include_contacts": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertIn('filename="teamkluft-katalog-verein-a-', response["Content-Disposition"])
        _, manifest, catalog = read_archive(b"".join(response.streaming_content))
        self.assertEqual([p["name"] for p in catalog["products"]], ["College Hoodie"])
        self.assertTrue(manifest["options"]["include_contacts"])
        self.assertFalse(manifest["options"]["include_inactive"])  # nicht angehakt
        self.assertTrue(catalog["products"][0]["images"])

    def test_invalid_selection(self):
        self.client.force_login(self.admin)
        response = self.post(self.URL + "export/", {"sections": ["products"], "scope": "categories"})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "mindestens eine Kategorie", status_code=400)
        response = self.post(self.URL + "export/", {})
        self.assertContains(response, "mindestens einen Bereich", status_code=400)

    def test_summary_json(self):
        self.client.force_login(self.admin)
        data = self.get(self.URL + "export/summary/?sections=products&scope=all&include_inactive=on").json()
        self.assertEqual(data["counts"]["products"], 3)
        data = self.get(self.URL + "export/summary/?sections=products&scope=all").json()
        self.assertEqual(data["counts"]["products"], 2)
        response = self.get(self.URL + "export/summary/?sections=products&scope=categories")
        self.assertEqual(response.status_code, 400)
        self.assertIn("errors", response.json())

    def test_catalog_nav_active(self):
        self.client.force_login(self.admin)
        html = self.get(self.URL).content.decode()
        self.assertRegex(html, r'href="/manage/catalog/products/" class="active">')  # Hauptpunkt Katalog
        self.assertRegex(html, r'href="/manage/catalog/products/" class="">Artikel')  # Reiter Artikel nicht


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PrivateMediaTests(TestCase):
    def setUp(self):
        private = Path(MEDIA_ROOT) / "private"
        private.mkdir(parents=True, exist_ok=True)
        (private / "geheim.zip").write_bytes(b"Katalog")
        (Path(MEDIA_ROOT) / "offen.txt").write_bytes(b"ok")

    def test_private_folder_never_served(self):
        self.assertEqual(self.client.get("/media/offen.txt").status_code, 200)
        for path in ["private/geheim.zip", "PRIVATE/geheim.zip", "./private/geheim.zip", "x/../private/geheim.zip", "private//geheim.zip"]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(f"/media/{path}").status_code, 404)
