"""Import des Katalogs mit Vorschau (Stufe 2 aus docs/DOKUMENTATION.md, Teil 3)."""

import hashlib
import io
import json
import shutil
import tempfile
import uuid
import zipfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from catalog.models import (
    AttributeTemplate,
    AttributeValue,
    CatalogImport,
    Category,
    Color,
    Finishing,
    Font,
    Manufacturer,
    PersonalizationField,
    Product,
    ProductImage,
    Supplier,
    Variant,
)
from catalog.transfer import export, jobs, schema
from catalog.transfer.export import ExportOptions
from catalog.transfer.importer import ImportFileError, Archive, run_import
from designer.models import Design, Layer, Motif
from orders.models import Order, OrderItem, OrderRound
from tests.backoffice.base import BackofficeTestCase
from tests.catalog.test_transfer import make_catalog, png, read_archive

MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


def export_bytes(**options):
    target = io.BytesIO()
    export.write_archive(ExportOptions(**options), target, "Quelle")
    return target.getvalue()


def rebuild(data, change=None, manifest_change=None, extra=None):
    """Archiv mit geänderter catalog.json (und passender Prüfsumme) neu packen."""
    source = zipfile.ZipFile(io.BytesIO(data))
    manifest = json.loads(source.read(schema.MANIFEST))
    catalog = json.loads(source.read(schema.CATALOG))
    if change:
        change(catalog)
    raw = json.dumps(catalog, ensure_ascii=False).encode()
    manifest["catalog_sha256"] = hashlib.sha256(raw).hexdigest()
    if manifest_change:
        manifest_change(manifest)
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr(schema.MANIFEST, json.dumps(manifest))
        archive.writestr(schema.CATALOG, raw)
        for name in source.namelist():
            if name.startswith("files/"):
                archive.writestr(name, source.read(name))
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return target.getvalue()


def archive(data):
    return Archive(io.BytesIO(data))


def product_entry(catalog, name):
    return next(p for p in catalog["products"] if p["name"] == name)


def media_files():
    return sorted(str(p.relative_to(MEDIA_ROOT)) for p in Path(MEDIA_ROOT).rglob("*") if p.is_file())


def wipe_catalog():
    Product.objects.all().delete()
    for model in (Motif, Font, Color, Finishing, Category, Manufacturer, Supplier, AttributeTemplate):
        model.objects.all().delete()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ImportTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        make_catalog(self)
        self.data = export_bytes(include_contacts=True)

    def run_import(self, data=None, dry_run=False, **options):
        return run_import(archive(data or self.data), dry_run=dry_run, **options)


class RoundTripTests(ImportTestCase):
    def test_export_import_export_is_identical(self):
        _, _, before = read_archive(self.data)
        first = zipfile.ZipFile(io.BytesIO(self.data)).read(schema.CATALOG)
        wipe_catalog()
        self.assertEqual(Product.objects.count(), 0)

        report = self.run_import()
        self.assertEqual(report.errors, [])
        self.assertEqual(report.counts["products"]["created"], 3)
        second = zipfile.ZipFile(io.BytesIO(export_bytes(include_contacts=True))).read(schema.CATALOG)
        self.assertEqual(first.decode(), second.decode())

    def test_designs_rendered_after_import(self):
        wipe_catalog()
        self.run_import()
        image = ProductImage.objects.get(alt_text="vorne")
        self.assertEqual(image.design.layers.count(), 2)
        # Das Artikelbild ist neu gerendert, nicht mehr das Foto der Vorlage.
        with image.image.open("rb") as rendered, image.design.template.open("rb") as template:
            self.assertNotEqual(hashlib.sha256(rendered.read()).digest(), hashlib.sha256(template.read()).digest())

    def test_importing_same_state_changes_nothing(self):
        report = self.run_import()
        self.assertEqual(report.errors, [])
        self.assertEqual(report.changes, [])
        self.assertEqual(report.counts["products"]["unchanged"], 3)


class PreviewTests(ImportTestCase):
    def test_preview_changes_neither_database_nor_files(self):
        wipe_catalog()
        files = media_files()
        report = self.run_import(dry_run=True)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.counts["products"]["created"], 3)
        self.assertEqual(report.counts["fonts"]["created"], 1)
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(Font.objects.count(), 0)
        self.assertEqual(media_files(), files)

    def test_preview_and_apply_report_the_same(self):
        def change(catalog):
            product_entry(catalog, "College Hoodie")["base_price"] = "40.00"

        data = rebuild(self.data, change)
        preview = self.run_import(data, dry_run=True)
        applied = self.run_import(data)
        self.assertEqual(preview.as_dict(), applied.as_dict())


class MergeTests(ImportTestCase):
    def test_changes_are_applied_and_described(self):
        def change(catalog):
            hoodie = product_entry(catalog, "College Hoodie")
            hoodie["base_price"] = "40.00"
            hoodie["attributes"][1]["values"].append({"value": "3XL", "surcharge": "3.00", "sort_order": 2})
            hoodie["variants"][0]["is_available"] = False
            catalog["categories"][0]["name"] = "Kapuzenpullis"

        report = self.run_import(rebuild(self.data, change))
        self.assertEqual(report.errors, [])
        self.hoodie.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("40.00"))
        self.assertTrue(self.hoodie.attributes.get(name="Größe").values.filter(value="3XL").exists())
        self.assertEqual(self.hoodie.variants.count(), 6)
        self.hoodies.refresh_from_db()
        self.assertEqual(self.hoodies.name, "Kapuzenpullis")  # umbenannt über die uid
        change_list = next(c for c in report.changes if c["label"] == "Artikel „College Hoodie“")["details"]
        self.assertIn("Grundpreis (€): 36,00 → 40,00", change_list)
        self.assertIn("Größe: Wert „3XL“ neu", change_list)
        self.assertTrue(any(d.startswith("Variante Rot / M: lieferbar") for d in change_list))

    def test_add_mode_leaves_existing_unchanged(self):
        def change(catalog):
            product_entry(catalog, "College Hoodie")["base_price"] = "99.00"
            new = json.loads(json.dumps(product_entry(catalog, "Mütze")))
            new.update({"uid": str(uuid.uuid4()), "name": "Schal", "supplier_sku": "S1"})
            catalog["products"].append(new)

        report = self.run_import(rebuild(self.data, change), mode=CatalogImport.Mode.ADD)
        self.assertEqual(report.errors, [])
        self.hoodie.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("36.00"))
        self.assertEqual(report.counts["products"]["skipped"], 3)
        self.assertEqual(report.counts["products"]["created"], 1)
        self.assertTrue(Product.objects.filter(name="Schal").exists())

    def test_rename_to_taken_name_is_an_error_and_nothing_changes(self):
        def change(catalog):
            catalog["categories"][0]["name"] = "T-Shirts"
            product_entry(catalog, "College Hoodie")["base_price"] = "50.00"

        report = self.run_import(rebuild(self.data, change))
        self.assertTrue(any("Kategorie „T-Shirts“" in e for e in report.errors), report.errors)
        self.hoodie.refresh_from_db()
        self.hoodies.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("36.00"))
        self.assertEqual(self.hoodies.name, "Hoodies")

    def test_unknown_uid_is_matched_by_name(self):
        def change(catalog):
            catalog["categories"][0]["uid"] = str(uuid.uuid4())

        old_uid = self.hoodies.uid
        report = self.run_import(rebuild(self.data, change))
        self.assertEqual(report.errors, [])
        self.assertIn("Kategorie „Hoodies“: über den Namen zugeordnet.", report.warnings)
        self.assertEqual(Category.objects.filter(name="Hoodies").count(), 1)
        self.assertEqual(Category.objects.get(name="Hoodies").uid, old_uid)

    def test_product_without_uid_matched_by_supplier_and_sku(self):
        def change(catalog):
            hoodie = product_entry(catalog, "College Hoodie")
            del hoodie["uid"]
            hoodie["base_price"] = "41.00"

        report = self.run_import(rebuild(self.data, change))
        self.assertEqual(report.errors, [])
        self.assertEqual(Product.objects.filter(name="College Hoodie").count(), 1)
        self.hoodie.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("41.00"))

    def test_images_and_designs(self):
        new_photo = png("green")
        digest = hashlib.sha256(new_photo).hexdigest()
        new_name = f"files/{digest[:2]}/{digest}.png"

        def change(catalog):
            hoodie = product_entry(catalog, "College Hoodie")
            first, second = hoodie["images"]
            first["design"]["layers"][0]["corners"] = [[0.1, 0.1], [0.5, 0.1], [0.5, 0.3], [0.1, 0.3]]
            second["file"] = new_name  # zweites Bild bekommt ein neues Foto
            hoodie["images"].append({"uid": str(uuid.uuid4()), "file": new_name, "original": None, "alt_text": "neu",
                                     "sort_order": 5, "restrict_to": [], "design": None})

        report = self.run_import(rebuild(self.data, change, extra={new_name: new_photo}))
        self.assertEqual(report.errors, [])
        self.assertEqual(self.hoodie.images.count(), 3)
        layer = self.image.design.layers.get(kind=Layer.Kind.MOTIF)
        self.assertEqual(layer.corners[0], [0.1, 0.1])
        self.image2.refresh_from_db()
        with self.image2.image.open("rb") as handle:
            self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), digest)
        details = next(c for c in report.changes if c["label"] == "Artikel „College Hoodie“")["details"]
        self.assertIn("Bild 1: Design geändert", details)
        self.assertIn("Bild 2: Foto ersetzt", details)
        self.assertIn("Bild neu", details)

    def test_removed_image_and_design(self):
        def change(catalog):
            hoodie = product_entry(catalog, "College Hoodie")
            hoodie["images"][0]["design"] = None
            hoodie["images"].pop(1)

        report = self.run_import(rebuild(self.data, change))
        self.assertEqual(report.errors, [])
        self.assertEqual(list(self.hoodie.images.all()), [self.image])
        self.assertFalse(Design.objects.filter(image=self.image).exists())
        # Personalisierung hing nur am entfernten Design und ist in der Datei noch enthalten: bleibt
        self.assertTrue(PersonalizationField.objects.filter(pk=self.field.pk).exists())

    def test_without_media_leaves_images_untouched(self):
        data = export_bytes(sections={schema.PRODUCTS}, include_media=False)

        def change(catalog):
            product_entry(catalog, "College Hoodie")["base_price"] = "37.00"

        report = self.run_import(rebuild(data, change))
        self.assertEqual(report.errors, [])
        self.assertEqual(self.hoodie.images.count(), 2)
        self.assertTrue(Design.objects.filter(image=self.image).exists())
        self.hoodie.refresh_from_db()
        self.assertTrue(self.hoodie.size_chart)


class OrderedDataTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        from accounts.models import User

        user = User.objects.create_user("kunde@example.org", "ein-sicheres-passwort")
        now = timezone.now()
        round_ = OrderRound.objects.create(name="Frühjahr", starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=5), status=OrderRound.Status.OPEN)
        order = Order.objects.create(order_round=round_, user=user, status=Order.Status.SUBMITTED)
        self.variant = next(v for v in self.hoodie.variants.all() if v.label == "Rot / XXL")
        OrderItem.objects.create(order=order, product=self.hoodie, variant=self.variant, product_name="College Hoodie", unit_price=Decimal("38"))

    def test_ordered_value_is_kept_and_unavailable(self):
        def change(catalog):
            hoodie = product_entry(catalog, "College Hoodie")
            hoodie["attributes"][1]["values"] = [v for v in hoodie["attributes"][1]["values"] if v["value"] != "XXL"]
            hoodie["variants"] = [v for v in hoodie["variants"] if v["values"]["Größe"] != "XXL"]

        report = self.run_import(rebuild(self.data, change))
        self.assertEqual(report.errors, [])
        self.assertTrue(AttributeValue.objects.filter(attribute__product=self.hoodie, value="XXL").exists())
        self.variant.refresh_from_db()
        self.assertFalse(self.variant.is_available)
        self.assertIn("Artikel „College Hoodie“: „Größe: XXL“ wurde schon bestellt und bleibt (nicht lieferbar).", report.warnings)
        # Der Wert bleibt, also auch die nicht bestellte Kombination Blau / XXL, aber nicht lieferbar.
        blue = Variant.objects.get(product=self.hoodie, order_items__isnull=True, values__value="XXL")
        self.assertFalse(blue.is_available)

    def test_price_change_in_open_round_warns(self):
        def change(catalog):
            product_entry(catalog, "College Hoodie")["base_price"] = "45.00"

        report = self.run_import(rebuild(self.data, change), dry_run=True)
        self.assertTrue(any("Sammelbestellung „Frühjahr“ offen" in w for w in report.warnings), report.warnings)


class DependencyAndContactTests(ImportTestCase):
    def test_products_only_creates_missing_dependencies(self):
        wipe_catalog()
        report = self.run_import(sections=[schema.PRODUCTS])
        self.assertEqual(report.errors, [])
        self.assertEqual(set(Category.objects.values_list("name", flat=True)), {"Hoodies", "T-Shirts"})
        self.assertFalse(Supplier.objects.filter(name="Nie verwendet").exists())  # nicht gebraucht
        self.assertFalse(AttributeTemplate.objects.exists())
        self.assertTrue(Motif.objects.filter(name="Wappen").exists())

    def test_dependencies_are_not_updated(self):
        def change(catalog):
            catalog["categories"][0]["sort_order"] = 9

        report = self.run_import(rebuild(self.data, change), sections=[schema.PRODUCTS])
        self.assertEqual(report.errors, [])
        self.hoodies.refresh_from_db()
        self.assertEqual(self.hoodies.sort_order, 1)

    def test_contacts(self):
        Supplier.objects.filter(pk=self.supplier.pk).update(email="", customer_number="")
        self.run_import(apply_contacts=False)
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.email, "")
        self.run_import(apply_contacts=True)
        self.supplier.refresh_from_db()
        self.assertEqual((self.supplier.email, self.supplier.customer_number), ("vera@example.org", "K-42"))

    def test_file_without_contacts_keeps_them(self):
        report = self.run_import(export_bytes(include_contacts=False), apply_contacts=True)
        self.assertEqual(report.errors, [])
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.email, "vera@example.org")


class BadFileTests(ImportTestCase):
    def assertRejected(self, data, text):
        with self.assertRaises(ImportFileError) as caught:
            archive(data)
        self.assertIn(text, str(caught.exception))

    def test_not_a_zip(self):
        self.assertRejected(b"kein zip", "kein gültiges ZIP")

    def test_zip_slip(self):
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as zf:
            zf.writestr("../../evil.txt", "x")
        self.assertRejected(target.getvalue(), "Unerwarteter Eintrag")

    def test_unknown_version(self):
        self.assertRejected(rebuild(self.data, manifest_change=lambda m: m.update(version=99)), "Formatversion 99")

    def test_wrong_format(self):
        self.assertRejected(rebuild(self.data, manifest_change=lambda m: m.update(format="anderes")), "kein Katalog-Export")

    def test_tampered_catalog(self):
        data = rebuild(self.data, manifest_change=lambda m: m.update(catalog_sha256="0" * 64))
        self.assertRejected(data, "Prüfsumme")

    def test_zip_bomb(self):
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("files/00/" + "0" * 64 + ".png", b"\0" * (20 * 1024 * 1024))
        self.assertRejected(target.getvalue(), "verdächtig stark gepackt")

    def test_file_with_wrong_checksum(self):
        _, manifest, catalog = read_archive(self.data)
        name = product_entry(catalog, "College Hoodie")["images"][1]["file"]
        source = zipfile.ZipFile(io.BytesIO(self.data))
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as zf:
            for item in source.namelist():
                zf.writestr(item, png("black") if item == name else source.read(item))
        wipe_catalog()
        report = self.run_import(target.getvalue())
        self.assertTrue(any("beschädigt" in e for e in report.errors), report.errors)
        self.assertEqual(Product.objects.count(), 0)

    def test_disguised_image(self):
        fake = b"<?php echo 1; ?>"
        digest = hashlib.sha256(fake).hexdigest()
        name = f"files/{digest[:2]}/{digest}.png"

        def change(catalog):
            product_entry(catalog, "College Hoodie")["images"][1]["file"] = name

        report = self.run_import(rebuild(self.data, change, extra={name: fake}))
        self.assertTrue(any("kein Bild" in e for e in report.errors), report.errors)

    def test_invalid_values_are_reported(self):
        def change(catalog):
            hoodie = product_entry(catalog, "College Hoodie")
            hoodie["base_price"] = "teuer"
            catalog["colors"][0]["hex"] = "rot"

        report = self.run_import(rebuild(self.data, change))
        self.assertTrue(any("„base_price“ ist kein Betrag" in e for e in report.errors), report.errors)
        self.assertTrue(any(e.startswith("Farbe „Vereinsrot“") for e in report.errors), report.errors)

    def test_failure_while_applying_leaves_no_files(self):
        wipe_catalog()
        files = media_files()
        with mock.patch("catalog.transfer.importer.Importer._remove_fields", side_effect=RuntimeError("kaputt")):
            with self.assertRaises(RuntimeError):
                self.run_import()
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(media_files(), files)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ImportViewTests(BackofficeTestCase):
    URL = "/manage/catalog/transfer/"

    def setUp(self):
        make_catalog(self)
        self.data = export_bytes()

    def upload(self, data=None, name="katalog.zip", mode="merge"):
        return self.client.post(self.URL + "import/", {"file": SimpleUploadedFile(name, data or self.data), "mode": mode})

    def test_admins_only(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.upload().status_code, 403)

    def test_upload_preview_apply(self):
        self.client.force_login(self.admin)
        response = self.upload()
        imp = CatalogImport.objects.get()
        self.assertRedirects(response, f"{self.URL}import/{imp.pk}/")
        self.assertTrue(imp.file.name.startswith("private/catalog-imports/"))
        self.assertEqual(imp.user, self.admin)

        page = self.get(f"{self.URL}import/{imp.pk}/")
        self.assertContains(page, "Import prüfen")
        self.assertContains(page, "Vorschau")
        self.assertContains(page, "exportiert aus „Quelle“")
        self.assertNotContains(page, "Kontaktdaten der Lieferanten übernehmen")  # Datei ohne Kontaktdaten

        response = self.post(f"{self.URL}import/{imp.pk}/", {
            "action": "apply", "mode": "merge", "sections": ["products", "master"], "make_backup": "on",
        })
        self.assertRedirects(response, f"{self.URL}import/{imp.pk}/")
        imp.refresh_from_db()
        self.assertEqual(imp.status, CatalogImport.Status.DONE)
        self.assertEqual(imp.sections, ["products", "master"])
        self.assertFalse(imp.file)  # Upload gelöscht
        self.assertTrue(imp.backup.name.startswith("private/catalog-backups/"))

        page = self.get(f"{self.URL}import/{imp.pk}/")
        self.assertContains(page, "Import übernommen")
        backup = self.get(f"{self.URL}import/{imp.pk}/backup/")
        self.assertEqual(backup["Content-Type"], "application/zip")
        _, manifest, _ = read_archive(b"".join(backup.streaming_content))
        self.assertTrue(manifest["options"]["include_contacts"])
        protocol = self.get(f"{self.URL}import/{imp.pk}/protocol/")
        self.assertContains(protocol, "Katalog-Import katalog.zip")
        # Sicherung nie über /media/
        self.assertEqual(self.client.get(f"/media/{imp.backup.name}").status_code, 404)

    def test_bad_upload(self):
        self.client.force_login(self.admin)
        response = self.upload(b"kein zip")
        self.assertContains(response, "kein gültiges ZIP", status_code=400)
        response = self.upload(name="katalog.txt")
        self.assertContains(response, "Lieferantenliste (.json) wählen", status_code=400)
        self.assertFalse(CatalogImport.objects.exists())

    def test_errors_block_apply(self):
        self.client.force_login(self.admin)

        def change(catalog):
            product_entry(catalog, "College Hoodie")["base_price"] = "teuer"

        self.upload(rebuild(self.data, change))
        imp = CatalogImport.objects.get()
        page = self.get(f"{self.URL}import/{imp.pk}/")
        self.assertContains(page, "so kann der Import nicht übernommen werden")
        self.assertRegex(page.content.decode(), r'value="apply"[^>]*disabled')
        self.post(f"{self.URL}import/{imp.pk}/", {"action": "apply", "mode": "merge", "sections": ["products"]})
        imp.refresh_from_db()
        self.assertEqual(imp.status, CatalogImport.Status.PENDING)
        self.assertFalse(imp.backup)
        self.hoodie.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("36.00"))

    def test_discard(self):
        self.client.force_login(self.admin)
        self.upload()
        imp = CatalogImport.objects.get()
        path = Path(imp.file.path)
        self.assertTrue(path.exists())
        self.post(f"{self.URL}import/{imp.pk}/", {"action": "discard"})
        self.assertFalse(CatalogImport.objects.exists())
        self.assertFalse(path.exists())

    def test_pending_listed_on_transfer_page(self):
        self.client.force_login(self.admin)
        self.upload()
        self.assertContains(self.get(self.URL), "Noch nicht übernommen")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class SyncTests(ImportTestCase):
    """Betriebsart Abgleichen: Was im Umfang der Datei fehlt, wird inaktiv bzw. nicht lieferbar."""

    def setUp(self):
        super().setUp()
        self.hoodies_only = export_bytes(categories=[self.hoodies.pk])
        self.hoodies_and_loose = export_bytes(categories=[self.hoodies.pk], uncategorized=True)
        self.extra_hoodie = Product.objects.create(name="Neuer Hoodie", category=self.hoodies, supplier=self.supplier, base_price=Decimal("30"))
        self.extra_shirt = Product.objects.create(name="Neues Shirt", category=self.shirts, supplier=self.supplier, base_price=Decimal("15"))

    def test_merge_keeps_what_is_only_in_the_shop(self):
        self.run_import(mode="merge")
        self.extra_hoodie.refresh_from_db()
        self.assertTrue(self.extra_hoodie.is_active)

    def test_sync_deactivates_missing_products(self):
        report = self.run_import(mode="sync")
        self.assertEqual(report.errors, [])
        for product in (self.extra_hoodie, self.extra_shirt):
            product.refresh_from_db()
            self.assertFalse(product.is_active)
        self.assertTrue(Product.objects.get(name="College Hoodie").is_active)
        self.assertIn(
            {"kind": "products", "label": "Artikel „Neuer Hoodie“", "state": "updated", "details": ["nicht in der Datei: aktiv: ja → nein"]},
            report.changes,
        )

    def test_sync_preview_changes_nothing(self):
        report = self.run_import(mode="sync", dry_run=True)
        self.assertEqual(report.counts["products"]["updated"], 2)
        self.extra_hoodie.refresh_from_db()
        self.assertTrue(self.extra_hoodie.is_active)

    def test_sync_only_within_exported_categories(self):
        self.run_import(self.hoodies_only, mode="sync")
        self.extra_hoodie.refresh_from_db()
        self.extra_shirt.refresh_from_db()
        self.loose.refresh_from_db()
        self.assertFalse(self.extra_hoodie.is_active)
        self.assertTrue(self.extra_shirt.is_active)
        self.assertTrue(self.loose.is_active)  # ohne Kategorie, nicht im Umfang
        self.loose.is_active = True
        self.loose.save()
        self.extra_loose = Product.objects.create(name="Neue Mütze", supplier=self.supplier, base_price=Decimal("5"))
        self.run_import(self.hoodies_and_loose, mode="sync")
        self.loose.refresh_from_db()
        self.extra_loose.refresh_from_db()
        self.assertTrue(self.loose.is_active)  # steht in der Datei
        self.assertFalse(self.extra_loose.is_active)

    def test_sync_marks_missing_variants_unavailable(self):
        def drop(catalog):
            entry = product_entry(catalog, "College Hoodie")
            entry["variants"] = [v for v in entry["variants"] if v["values"] != {"Farbe": "Rot", "Größe": "M"}]

        data = rebuild(self.data, drop)
        self.run_import(data, mode="merge")
        variants = {v.label: v for v in self.hoodie.variants.all()}
        self.assertTrue(variants["Rot / M"].is_available)
        report = self.run_import(data, mode="sync")
        variants = {v.label: v for v in self.hoodie.variants.all()}
        self.assertFalse(variants["Rot / M"].is_available)
        self.assertTrue(variants["Rot / XXL"].is_available)
        details = next(c for c in report.changes if c["label"] == "Artikel „College Hoodie“")["details"]
        self.assertIn("Variante Rot / M: nicht in der Datei: lieferbar: ja → nein", details)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class CleanupTests(TestCase):
    def test_old_pending_removed_and_backups_trimmed(self):
        old = CatalogImport.objects.create(filename="alt.zip", file=ContentFile(b"x", name="a.zip"))
        CatalogImport.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        fresh = CatalogImport.objects.create(filename="neu.zip", file=ContentFile(b"x", name="n.zip"))
        backups = []
        for index in range(12):
            backups.append(CatalogImport.objects.create(
                filename=f"{index}.zip", status=CatalogImport.Status.DONE, backup=ContentFile(b"x", name="b.zip"),
                finished_at=timezone.now() - timedelta(hours=12 - index),
            ))
        jobs.cleanup()
        self.assertFalse(CatalogImport.objects.filter(pk=old.pk).exists())
        self.assertTrue(CatalogImport.objects.filter(pk=fresh.pk).exists())
        kept = CatalogImport.objects.exclude(backup="").count()
        self.assertEqual(kept, 10)
        backups[0].refresh_from_db()
        self.assertFalse(backups[0].backup)  # die ältesten zuerst
