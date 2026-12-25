"""Preisliste als Excel-Datei: Preise, Lieferbarkeit und Artikelnummern gesammelt bearbeiten.

Je Artikel eine Zeile, darunter je Variante eine. Bearbeitbar sind nur Grundpreis und Artikelnummer
des Artikels sowie fester Preis, Lieferbarkeit und Artikelnummer der Varianten; das Blatt ist sonst
geschützt. Der Import übernimmt nur diese Spalten und nur für Artikel, die es im Shop gibt (über die
uid). Er legt nie etwas an und löscht nie etwas. Varianten erkennt er an ihren Merkmalswerten.
"""

import io
import json
import zipfile
from dataclasses import replace
from datetime import UTC
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from catalog.models import Product, Variant
from catalog.services import value_surcharges

from .export import Collector
from .importer import ImportFileError, Report, _display, _uuid, warn_open_round

FORMAT = "teamkluft-preisliste"
VERSION = "1"
SHEET = "Preise"
MAX_BYTES = 50 * 1024 * 1024  # entpackt
MAX_ENTRIES = 200
MAX_RATIO = 200
YES, NO = "ja", "nein"
PRODUCT_ROW = "(Artikel)"

# Spalte: (Überschrift, Breite)
COLUMNS = [
    ("Kennung", 12),
    ("Varianten-Kennung", 12),
    ("Artikel", 34),
    ("Variante", 24),
    ("Grundpreis (€)", 14),
    ("fester Preis (€)", 15),
    ("lieferbar", 10),
    ("Artikelnummer", 20),
    ("Preis im Shop (€, ohne Veredelung)", 18),
]
UID, KEY, NAME, VARIANT, BASE, FIXED, AVAILABLE, SKU, PRICE = range(1, 10)
MONEY = "#,##0.00"

HINTS = [
    "Preisliste aus Teamkluft",
    "",
    "Bearbeiten lassen sich die weißen Felder:",
    "• Artikelzeilen (fett): Grundpreis und Artikelnummer.",
    "• Variantenzeilen: fester Preis, lieferbar (ja/nein) und Artikelnummer.",
    "  Fester Preis leer: Grundpreis plus Aufpreise der Merkmalswerte.",
    "  Artikelnummer der Variante leer: die des Artikels.",
    "",
    "Die Spalte „Preis im Shop“ rechnet mit, ohne Aufpreis der Veredelung.",
    "Danach die Datei im Shop unter Katalog → Import/Export → Katalog importieren hochladen.",
    "Die Vorschau zeigt jede Änderung, bevor etwas übernommen wird.",
    "",
    "Neue Artikel oder Varianten lassen sich hier nicht anlegen; Zeilen nicht löschen oder umsortieren.",
]


def _products(options):
    """Artikel der Auswahl, wie beim Katalog-Export sortiert (Bereiche und Dateien zählen hier nicht)."""
    from . import schema
    options = replace(options, sections={schema.PRODUCTS}, include_media=False)
    return Collector(options, hash_files=False).products()


def _variant_key(variant):
    values = sorted(variant.values.all(), key=lambda v: (v.attribute.sort_order, v.attribute.pk))
    return {v.attribute.name: v.value for v in values}


def build(options, shop_name=""):
    """Preisliste als Excel-Datei (BytesIO, am Anfang positioniert)."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET
    bold = Font(bold=True)
    muted = Font(color="666666")
    header_fill = PatternFill("solid", fgColor="DDDDDD")
    product_fill = PatternFill("solid", fgColor="EEF2F7")
    editable = Protection(locked=False)

    for index, (title, width) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index, value=title)
        cell.font = bold
        cell.fill = header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.column_dimensions["A"].hidden = True
    sheet.column_dimensions["B"].hidden = True
    sheet.freeze_panes = "C2"

    availability = DataValidation(type="list", formula1=f'"{YES},{NO}"', allow_blank=False, showErrorMessage=True)
    availability.error = "Bitte „ja“ oder „nein“ wählen."
    sheet.add_data_validation(availability)

    row = 1
    for product in _products(options):
        row += 1
        product_row = row
        fee = product.external_item_fee
        values = {
            UID: str(product.uid), KEY: "", NAME: product.name, VARIANT: PRODUCT_ROW,
            BASE: product.base_price, SKU: product.supplier_sku,
        }
        for column, value in values.items():
            cell = sheet.cell(row=row, column=column, value=value)
            cell.font = bold
            cell.fill = product_fill
        for column in (FIXED, AVAILABLE, PRICE):
            sheet.cell(row=row, column=column).fill = product_fill
        sheet.cell(row=row, column=BASE).number_format = MONEY
        for column in (BASE, SKU):
            sheet.cell(row=row, column=column).protection = editable

        surcharges = value_surcharges(product)
        order = Collector.variant_order(product)
        variants = sorted(((v, _variant_key(v)) for v in product.variants.all()), key=lambda item: order({"values": item[1]}))
        for variant, key in variants:
            row += 1
            extra = sum((surcharges.get(i, Decimal("0")) for i in variant.value_ids), Decimal("0"))
            sheet.cell(row=row, column=UID, value=str(product.uid))
            sheet.cell(row=row, column=KEY, value=json.dumps(key, ensure_ascii=False))
            sheet.cell(row=row, column=NAME, value=product.name).font = muted
            sheet.cell(row=row, column=VARIANT, value=variant.label)
            fixed = sheet.cell(row=row, column=FIXED, value=variant.price_override)
            fixed.number_format = MONEY
            available = sheet.cell(row=row, column=AVAILABLE, value=YES if variant.is_available else NO)
            availability.add(available)
            sheet.cell(row=row, column=SKU, value=variant.supplier_sku)
            for column in (FIXED, AVAILABLE, SKU):
                sheet.cell(row=row, column=column).protection = editable
            # wie catalog.services.variant_price; die Gebühr für angelieferte Artikel gilt auch beim festen Preis
            formula = f'=IF(F{row}<>"",F{row},$E${product_row}+{extra})'
            price = sheet.cell(row=row, column=PRICE, value=formula + (f"+{fee}" if fee else ""))
            price.number_format = MONEY
            price.font = muted

    sheet.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(row, 1)}"
    sheet.protection.sheet = True
    sheet.protection.autoFilter = False  # Filtern bleibt erlaubt
    sheet.protection.formatColumns = False  # Spaltenbreite ändern auch

    hints = workbook.create_sheet("Hinweise")
    for index, line in enumerate(HINTS, start=1):
        hints.cell(row=index, column=1, value=line).font = bold if index == 1 else Font()
    hints.column_dimensions["A"].width = 100

    workbook.properties.title = "Preisliste"
    workbook.properties.keywords = FORMAT
    workbook.properties.subject = VERSION
    workbook.properties.description = shop_name
    workbook.properties.creator = "Teamkluft"
    target = io.BytesIO()
    workbook.save(target)
    target.seek(0)
    return target


def filename(shop_name, today=None):
    from .export import filename as catalog_filename

    return catalog_filename(shop_name, today).replace("teamkluft-katalog-", "teamkluft-preise-").replace(".zip", ".xlsx")


def summary(options):
    products = list(_products(options))
    return {"products": len(products), "variants": sum(len(p.variants.all()) for p in products)}


# --- Einlesen ----------------------------------------------------------------------------------


def is_price_list(fileobj):
    """Ist die Datei eine Excel-Datei (statt eines Katalog-Archivs)?"""
    position = fileobj.tell()
    try:
        with zipfile.ZipFile(fileobj) as archive:
            return "xl/workbook.xml" in archive.namelist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
    finally:
        fileobj.seek(position)


class PriceList:
    """Eingelesene Preisliste: Zeilen mit Zeilennummer und den Werten der bearbeitbaren Spalten."""

    def __init__(self, fileobj):
        self._check_zip(fileobj)
        try:
            workbook = load_workbook(fileobj, data_only=True)
        except Exception:  # noqa: BLE001 – openpyxl meldet kaputte Dateien auf viele Arten
            raise ImportFileError("Die Excel-Datei lässt sich nicht lesen.")
        if workbook.properties.keywords != FORMAT:
            raise ImportFileError("Die Excel-Datei ist keine Preisliste aus Teamkluft. Bitte die Preisliste aus „Katalog exportieren“ verwenden.")
        if (workbook.properties.subject or "") > VERSION:
            raise ImportFileError("Die Preisliste stammt aus einer neueren Version von Teamkluft.")
        if SHEET not in workbook.sheetnames:
            raise ImportFileError(f"Das Blatt „{SHEET}“ fehlt in der Excel-Datei.")
        sheet = workbook[SHEET]
        header = [sheet.cell(row=1, column=i).value for i in range(1, len(COLUMNS) + 1)]
        if header != [title for title, _ in COLUMNS]:
            raise ImportFileError("Die Spalten der Preisliste wurden verändert. Bitte eine neu exportierte Preisliste verwenden.")
        self.shop = workbook.properties.description or ""
        created = workbook.properties.created
        self.created_at = timezone.make_aware(created, UTC) if created and timezone.is_naive(created) else created
        self.rows = []
        for number, cells in enumerate(sheet.iter_rows(min_row=2, max_col=len(COLUMNS), values_only=True), start=2):
            if all(value in (None, "") for value in cells):
                continue
            self.rows.append((number, cells))
        workbook.close()

    @staticmethod
    def _check_zip(fileobj):
        try:
            with zipfile.ZipFile(fileobj) as archive:
                infos = archive.infolist()
        except (zipfile.BadZipFile, OSError, ValueError):
            raise ImportFileError("Die Datei ist keine gültige Excel-Datei.")
        finally:
            fileobj.seek(0)
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_BYTES:
            raise ImportFileError("Die Excel-Datei ist zu groß für eine Preisliste.")
        if any(i.file_size > 1024 * 1024 and i.file_size > MAX_RATIO * max(i.compress_size, 1) for i in infos):
            raise ImportFileError("Die Excel-Datei ist verdächtig stark gepackt.")


def _money(value, where, report, allow_empty):
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_empty:
            return None
        report.errors.append(f"{where}: Der Preis fehlt.")
        return False
    if isinstance(value, bool):
        report.errors.append(f"{where}: „{value}“ ist kein Preis.")
        return False
    if isinstance(value, (int, float)):
        text = repr(round(value, 2))
    else:
        text = str(value).replace("€", "").replace(" ", "").replace("\u00a0", "")
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
    try:
        amount = Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        report.errors.append(f"{where}: „{value}“ ist kein Preis.")
        return False
    if not amount.is_finite() or amount < 0 or amount >= Decimal("1000000"):
        report.errors.append(f"{where}: {_display(amount)} ist kein zulässiger Preis.")
        return False
    return amount


def _available(value, where, report):
    text = str(value).strip().lower() if value is not None else ""
    if value is True or text in (YES, "j", "x", "1", "true", "wahr"):
        return True
    if value is False or text in (NO, "n", "0", "false", "falsch"):
        return False
    report.errors.append(f"{where}: „lieferbar“ muss „ja“ oder „nein“ sein.")
    return None


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Artikelnummern, die Excel als Zahl liest
    return str(value).strip()[:100]


class _Abort(Exception):
    pass


def run(price_list, dry_run=True):
    """Preisliste übernehmen (dry_run: nur Vorschau). Gibt den Bericht zurück."""
    report = Report()
    try:
        with transaction.atomic():
            _apply(price_list, report)
            if report.errors or dry_run:
                raise _Abort
    except _Abort:
        pass
    return report


def _apply(price_list, report):
    current = None  # (Artikel, Varianten nach Werten, Details, Bezeichnung, Grundpreis vorher)

    def finish():
        if current is None:
            return
        product, _, details, label, old_price = current
        if product.base_price != old_price:
            warn_open_round(report, product, label)
        report.count("products", "updated" if details else "unchanged", label, details)

    missing = set()
    for number, cells in price_list.rows:
        uid, key, name, variant_label, base, fixed, available, sku, _ = cells
        where = f"Zeile {number}"
        product_uid = _uuid(uid)
        if not key:  # Artikelzeile
            finish()
            current = None
            product = Product.objects.filter(uid=product_uid).first() if product_uid else None
            if product is None:
                report.count("products", "skipped")
                report.warnings.append(f"{where}: Artikel „{name or '?'}“ gibt es im Shop nicht und wird übersprungen.")
                missing.add(str(uid))
                continue
            label = f"Artikel „{product.name}“"
            old_price = product.base_price
            details = []
            price = _money(base, f"{where} ({label}, Grundpreis)", report, allow_empty=False)
            changes = {}
            if price is not False:
                changes["base_price"] = price
            changes["supplier_sku"] = _text(sku)
            for field, value in changes.items():
                if getattr(product, field) != value:
                    verbose = product._meta.get_field(field).verbose_name
                    details.append(f"{verbose}: {_display(getattr(product, field))} → {_display(value)}")
                    setattr(product, field, value)
            if details:
                product.save(update_fields=[*changes, "updated_at"])
            by_values = {}
            for variant in product.variants.prefetch_related("values__attribute"):
                by_values[frozenset((n.lower(), v.lower()) for n, v in _variant_key(variant).items())] = variant
            current = (product, by_values, details, label, old_price)
            continue

        if current is None or str(current[0].uid) != str(product_uid):
            if str(uid) not in missing:
                report.warnings.append(f"{where}: Variante ohne passende Artikelzeile darüber, übersprungen.")
            continue
        product, by_values, details, label, _ = current
        try:
            values = json.loads(key)
            assert isinstance(values, dict)
        except (ValueError, AssertionError):
            report.errors.append(f"{where}: Die Varianten-Kennung wurde verändert.")
            continue
        variant = by_values.get(frozenset((str(n).lower(), str(v).lower()) for n, v in values.items()))
        if variant is None:
            report.warnings.append(f"{where}: Variante „{variant_label}“ gibt es bei {label} nicht mehr, übersprungen.")
            continue
        changes = {}
        price = _money(fixed, f"{where} ({label}, {variant_label}, fester Preis)", report, allow_empty=True)
        if price is not False:
            changes["price_override"] = price
        is_available = _available(available, f"{where} ({label}, {variant_label})", report)
        if is_available is not None:
            changes["is_available"] = is_available
        changes["supplier_sku"] = _text(sku)
        variant_details = []
        for field, value in changes.items():
            if getattr(variant, field) != value:
                verbose = Variant._meta.get_field(field).verbose_name
                variant_details.append(f"Variante {variant.label}: {verbose}: {_display(getattr(variant, field))} → {_display(value)}")
                setattr(variant, field, value)
        if variant_details:
            variant.save(update_fields=list(changes))
            details += variant_details
    finish()
