"""Preisliste als Excel-Datei (Stufe 3 aus docs/DOKUMENTATION.md, Teil 3)."""

import io
import json
import re
import shutil
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import Workbook, load_workbook

from catalog.models import CatalogImport, Product
from catalog.services import variant_price
from catalog.transfer import spreadsheet
from catalog.transfer.export import ExportOptions
from catalog.transfer.importer import ImportFileError
from orders.models import OrderRound
from tests.backoffice.base import BackofficeTestCase
from tests.catalog.test_transfer import make_catalog, read_archive

MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")
S = spreadsheet
FORMULA = re.compile(r'^=IF\(F(\d+)<>"",F\1,\$E\$(\d+)\+(-?[\d.]+)\)(?:\+([\d.]+))?$')


def build(**options):
    return S.build(ExportOptions(**options), "Verein A").getvalue()


def rows(data):
    sheet = load_workbook(io.BytesIO(data))[S.SHEET]
    return sheet, {(r[S.NAME - 1].value, r[S.VARIANT - 1].value): r[0].row for r in sheet.iter_rows(min_row=2)}


def edit(data, changes):
    """changes: {(Artikel, Variante): {Spalte: Wert}}; Variante „(Artikel)“ für die Artikelzeile."""
    workbook = load_workbook(io.BytesIO(data))
    sheet = workbook[S.SHEET]
    index = {(r[S.NAME - 1].value, r[S.VARIANT - 1].value): r[0].row for r in sheet.iter_rows(min_row=2)}
    for key, values in changes.items():
        for column, value in values.items():
            sheet.cell(row=index[key], column=column).value = value  # cell(value=None) ließe den alten Wert
    target = io.BytesIO()
    workbook.save(target)
    return target.getvalue()


def price_list(data):
    return S.PriceList(io.BytesIO(data))


def evaluate(sheet, row):
    """Rechnet die Formel der Spalte „Preis im Shop“ nach, wie Excel es täte."""
    match = FORMULA.match(sheet.cell(row=row, column=S.PRICE).value)
    fixed_row, product_row, extra, fee = match.groups()
    fixed = sheet.cell(row=int(fixed_row), column=S.FIXED).value
    price = Decimal(str(fixed)) if fixed not in (None, "") else (
        Decimal(str(sheet.cell(row=int(product_row), column=S.BASE).value)) + Decimal(extra)
    )
    return price + Decimal(fee or "0")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PriceListTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        make_catalog(self)
        self.data = build()


class ExportTests(PriceListTestCase):
    def test_layout(self):
        workbook = load_workbook(io.BytesIO(self.data))
        self.assertEqual(workbook.sheetnames, ["Preise", "Hinweise"])
        self.assertEqual(workbook.properties.keywords, S.FORMAT)
        self.assertEqual(workbook.properties.description, "Verein A")
        sheet = workbook[S.SHEET]
        self.assertTrue(sheet.protection.sheet)
        self.assertTrue(sheet.column_dimensions["A"].hidden)
        self.assertTrue(sheet.column_dimensions["B"].hidden)
        self.assertEqual(sheet.freeze_panes, "C2")
        _, index = rows(self.data)
        # Artikel in der Reihenfolge der Artikelliste, darunter ihre Varianten in Merkmalsreihenfolge
        self.assertEqual(list(index), [
            ("College Hoodie", "(Artikel)"), ("College Hoodie", "Rot / M"), ("College Hoodie", "Rot / XXL"),
            ("College Hoodie", "Blau / M"), ("College Hoodie", "Blau / XXL"),
            ("Altes Shirt", "(Artikel)"), ("Altes Shirt", "Standard"),
            ("Mütze", "(Artikel)"), ("Mütze", "Standard"),
        ])
        product_row = index[("College Hoodie", "(Artikel)")]
        self.assertEqual(sheet.cell(row=product_row, column=S.UID).value, str(self.hoodie.uid))
        self.assertEqual(sheet.cell(row=product_row, column=S.BASE).value, 36)
        self.assertEqual(sheet.cell(row=product_row, column=S.SKU).value, "JH001")
        self.assertTrue(sheet.cell(row=product_row, column=S.NAME).font.b)
        variant_row = index[("College Hoodie", "Blau / XXL")]
        self.assertEqual(json.loads(sheet.cell(row=variant_row, column=S.KEY).value), {"Farbe": "Blau", "Größe": "XXL"})
        self.assertEqual(sheet.cell(row=variant_row, column=S.FIXED).value, 40)
        self.assertEqual(sheet.cell(row=variant_row, column=S.AVAILABLE).value, "nein")

    def test_only_editable_cells_unlocked(self):
        sheet, index = rows(self.data)
        product_row, variant_row = index[("College Hoodie", "(Artikel)")], index[("College Hoodie", "Rot / M")]
        unlocked = lambda row: {c for c in range(1, len(S.COLUMNS) + 1) if not sheet.cell(row=row, column=c).protection.locked}  # noqa: E731
        self.assertEqual(unlocked(product_row), {S.BASE, S.SKU})
        self.assertEqual(unlocked(variant_row), {S.FIXED, S.AVAILABLE, S.SKU})
        validation = sheet.data_validations.dataValidation[0]
        self.assertEqual(validation.formula1, '"ja,nein"')
        self.assertIn(sheet.cell(row=variant_row, column=S.AVAILABLE).coordinate, validation.sqref)

    def test_formula_matches_shop_price(self):
        sheet, index = rows(self.data)
        for product in Product.objects.all():
            for variant in product.variants.all():
                with self.subTest(product=product.name, variant=variant.label):
                    self.assertEqual(evaluate(sheet, index[(product.name, variant.label)]), variant_price(product, variant))

    def test_selection(self):
        _, index = rows(build(include_inactive=False))
        self.assertNotIn(("Altes Shirt", "(Artikel)"), index)
        _, index = rows(build(categories=[self.hoodies.pk]))
        self.assertEqual({name for name, _ in index}, {"College Hoodie"})
        self.assertEqual(S.summary(ExportOptions(categories=[self.hoodies.pk])), {"products": 1, "variants": 4})

    def test_filename(self):
        self.assertEqual(S.filename("Kirmesverein Musterdorf", today=timezone.localdate().replace(2026, 12, 24)),
                         "teamkluft-preise-kirmesverein-musterdorf-2026-12-24.xlsx")


class ImportTests(PriceListTestCase):
    def test_unchanged_round_trip(self):
        report = S.run(price_list(self.data), dry_run=False)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.warnings, [])
        self.assertEqual(report.counts["products"], {"created": 0, "updated": 0, "unchanged": 3, "skipped": 0})

    def edited(self):
        return edit(self.data, {
            ("College Hoodie", "(Artikel)"): {S.BASE: "38,50", S.SKU: "JH001-NEU"},
            ("College Hoodie", "Rot / M"): {S.FIXED: 39, S.SKU: 12345.0},
            ("College Hoodie", "Blau / XXL"): {S.FIXED: None, S.AVAILABLE: "ja"},
            ("Mütze", "Standard"): {S.AVAILABLE: "nein"},
        })

    def test_preview_changes_nothing(self):
        report = S.run(price_list(self.edited()), dry_run=True)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.counts["products"]["updated"], 2)
        details = {c["label"]: c["details"] for c in report.changes}
        self.assertIn("Grundpreis (€): 36,00 → 38,50", details["Artikel „College Hoodie“"])
        self.assertIn("Variante Blau / XXL: lieferbar: nein → ja", details["Artikel „College Hoodie“"])
        self.hoodie.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("36.00"))

    def test_apply(self):
        report = S.run(price_list(self.edited()), dry_run=False)
        self.assertEqual(report.errors, [])
        self.hoodie.refresh_from_db()
        self.assertEqual(self.hoodie.base_price, Decimal("38.50"))
        self.assertEqual(self.hoodie.supplier_sku, "JH001-NEU")
        variants = {v.label: v for v in self.hoodie.variants.all()}
        self.assertEqual(variants["Rot / M"].price_override, Decimal("39.00"))
        self.assertEqual(variants["Rot / M"].supplier_sku, "12345")  # Excel liest Nummern als Zahl
        self.assertIsNone(variants["Blau / XXL"].price_override)
        self.assertTrue(variants["Blau / XXL"].is_available)
        self.assertFalse(self.loose.variants.get().is_available)
        # danach ist die Liste wieder unverändert
        report = S.run(price_list(self.edited()), dry_run=False)
        self.assertEqual(report.counts["products"]["unchanged"], 3)

    def test_invalid_values_block_everything(self):
        data = edit(self.data, {
            ("Mütze", "(Artikel)"): {S.BASE: 15},  # gültig, wird trotzdem nicht übernommen
            ("College Hoodie", "(Artikel)"): {S.BASE: None},
            ("College Hoodie", "Rot / M"): {S.FIXED: "-1", S.AVAILABLE: "vielleicht"},
            ("College Hoodie", "Rot / XXL"): {S.FIXED: "teuer"},
        })
        report = S.run(price_list(data), dry_run=False)
        self.assertEqual(len(report.errors), 4)
        self.assertTrue(any("Der Preis fehlt" in e for e in report.errors))
        self.assertTrue(any("„lieferbar“ muss „ja“ oder „nein“ sein" in e for e in report.errors))
        self.assertTrue(any("„teuer“ ist kein Preis" in e for e in report.errors))
        self.loose.refresh_from_db()
        self.assertEqual(self.loose.base_price, Decimal("12.00"))

    def test_unknown_product_and_variant(self):
        data = edit(self.data, {
            ("Mütze", "(Artikel)"): {S.UID: str(uuid.uuid4())},
            ("Mütze", "Standard"): {S.UID: "egal"},
            ("College Hoodie", "Rot / M"): {S.KEY: json.dumps({"Farbe": "Grün", "Größe": "M"})},
        })
        report = S.run(price_list(data), dry_run=False)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.counts["products"]["skipped"], 1)
        self.assertTrue(any("„Mütze“ gibt es im Shop nicht" in w for w in report.warnings))
        self.assertTrue(any("Variante „Rot / M“ gibt es bei Artikel „College Hoodie“ nicht mehr" in w for w in report.warnings))

    def test_variant_matched_by_values_case_insensitive(self):
        data = edit(self.data, {("College Hoodie", "Rot / M"): {S.KEY: json.dumps({"größe": "m", "farbe": "rot"}), S.FIXED: 30}})
        S.run(price_list(data), dry_run=False)
        self.assertEqual(next(v for v in self.hoodie.variants.all() if v.label == "Rot / M").price_override, Decimal("30.00"))

    def test_open_round_warning(self):
        now = timezone.now()
        OrderRound.objects.create(name="Frühjahr", starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=5),
                                  status=OrderRound.Status.OPEN)
        report = S.run(price_list(edit(self.data, {("College Hoodie", "(Artikel)"): {S.BASE: 40}})), dry_run=True)
        self.assertTrue(any("Sammelbestellung „Frühjahr“" in w for w in report.warnings))

    def test_not_a_price_list(self):
        other = io.BytesIO()
        Workbook().save(other)
        with self.assertRaisesMessage(ImportFileError, "keine Preisliste aus Teamkluft"):
            price_list(other.getvalue())
        workbook = load_workbook(io.BytesIO(self.data))
        workbook[S.SHEET].cell(row=1, column=S.NAME, value="Name")
        changed = io.BytesIO()
        workbook.save(changed)
        with self.assertRaisesMessage(ImportFileError, "Spalten der Preisliste wurden verändert"):
            price_list(changed.getvalue())
        with self.assertRaisesMessage(ImportFileError, "keine gültige Excel-Datei"):
            price_list(b"kein zip")
        self.assertFalse(S.is_price_list(io.BytesIO(b"kein zip")))
        self.assertTrue(S.is_price_list(io.BytesIO(self.data)))


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PriceListViewTests(BackofficeTestCase):
    URL = "/manage/catalog/transfer/"

    def setUp(self):
        make_catalog(self)

    def test_export(self):
        self.client.force_login(self.admin)
        response = self.post(self.URL + "export/", {"format": "prices", "scope": "all", "include_inactive": "on"})
        self.assertEqual(response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("teamkluft-preise-", response["Content-Disposition"])
        _, index = rows(b"".join(response.streaming_content))
        self.assertIn(("Altes Shirt", "(Artikel)"), index)
        summary = self.client.get(self.URL + "export/summary/", {"format": "prices", "scope": "all"}).json()
        self.assertEqual(summary, {"price_list": True, "products": 2, "variants": 5})
        # Bereiche braucht nur der Katalog
        self.assertEqual(self.client.get(self.URL + "export/summary/", {"format": "catalog"}).status_code, 400)

    def test_transfer_page_offers_format(self):
        self.client.force_login(self.admin)
        page = self.get(self.URL)
        self.assertContains(page, "Preisliste (Excel)")
        self.assertContains(page, 'data-prices="Preisliste herunterladen"')

    def test_upload_preview_apply(self):
        self.client.force_login(self.admin)
        data = edit(build(), {("Mütze", "(Artikel)"): {S.BASE: "13"}})
        response = self.client.post(self.URL + "import/", {
            "file": SimpleUploadedFile("preise.xlsx", data), "mode": "merge",
        })
        imp = CatalogImport.objects.get()
        self.assertRedirects(response, f"{self.URL}import/{imp.pk}/")
        self.assertEqual(imp.kind, CatalogImport.Kind.PRICES)
        self.assertTrue(imp.file.name.endswith(".xlsx"))

        page = self.get(f"{self.URL}import/{imp.pk}/")
        self.assertContains(page, "Preisliste: Geändert werden nur")
        self.assertContains(page, "exportiert aus „Verein A“")
        self.assertContains(page, "Grundpreis (€): 12,00 → 13,00")
        self.assertNotContains(page, 'name="mode"')
        self.assertNotContains(page, 'name="sections"')

        response = self.post(f"{self.URL}import/{imp.pk}/", {"action": "apply", "make_backup": "on"})
        self.assertRedirects(response, f"{self.URL}import/{imp.pk}/")
        imp.refresh_from_db()
        self.assertEqual(imp.status, CatalogImport.Status.DONE)
        self.loose.refresh_from_db()
        self.assertEqual(self.loose.base_price, Decimal("13.00"))
        _, manifest, _ = read_archive(b"".join(self.get(f"{self.URL}import/{imp.pk}/backup/").streaming_content))
        self.assertFalse(manifest["options"]["include_media"])
        self.assertContains(self.get(f"{self.URL}import/{imp.pk}/protocol/"), "Preisliste (Excel)")
        self.assertContains(self.get(f"{self.URL}import/{imp.pk}/"), "Import übernommen")

    def test_bad_workbook_upload(self):
        self.client.force_login(self.admin)
        other = io.BytesIO()
        Workbook().save(other)
        response = self.client.post(self.URL + "import/", {"file": SimpleUploadedFile("preise.xlsx", other.getvalue()), "mode": "merge"})
        self.assertContains(response, "keine Preisliste aus Teamkluft", status_code=400)
        self.assertFalse(CatalogImport.objects.exists())
