"""Auswertungen einer Sammelbestellung: Lieferantenliste, Personalisierungsliste, Packliste.

Jede Auswertung wird einmal als Report (Spalten + Abschnitte mit Zeilen) aufgebaut
und dann als CSV, Excel oder PDF ausgegeben. Für CSV und Excel werden die
Abschnitte zu einer flachen Tabelle mit führenden Abschnittsspalten.
"""

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from xml.sax.saxutils import escape

from django.utils import timezone
from django.utils.text import slugify

from catalog.colors import cmyk_label
from catalog.templatetags.catalog_tags import euro
from orders.models import Order, OrderItem, OrderItemPersonalization
from orders.services import customers, personalization_image
from shop.models import ShopSettings

REPORTS = {
    "suppliers": "Lieferantenliste",
    "personalizations": "Personalisierungsliste",
    "packing": "Packliste",
}
FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


@dataclass
class Column:
    title: str
    width: float = 3  # Breite im PDF in cm
    money: bool = False
    export: bool = True  # False: nur im PDF (Vorschaubild)


@dataclass
class Preview:
    """Zelle mit dem Vorschaubild einer Personalisierung (nur im PDF)."""

    personalization: OrderItemPersonalization


@dataclass
class Section:
    heading: str = ""
    keys: list = field(default_factory=list)  # Werte der Abschnittsspalten für CSV/Excel
    subheading: str = ""
    rows: list = field(default_factory=list)
    footer: str = ""


@dataclass
class Report:
    title: str
    order_round: object
    columns: list
    section_columns: list = field(default_factory=list)
    sections: list = field(default_factory=list)
    keep_sections_together: bool = False
    empty_text: str = "Keine Einträge."

    def filename(self, slug, fmt):
        return f"{slugify(self.order_round.name) or 'sammelbestellung'}-{slug}.{fmt}"


# --- Daten -----------------------------------------------------------------


def _submitted_items(order_round):
    return (
        OrderItem.objects.filter(order__order_round=order_round, order__status=Order.Status.SUBMITTED)
        .select_related("order__user", "product__supplier", "variant")
        .prefetch_related("personalizations")
    )


def _personalization_text(item):
    return ", ".join(
        f"{p.label}: {p.text}" + (f" ({p.color_name})" if p.color_name else "") for p in item.personalizations.all()
    )


def supplier_report(order_round):
    """Mengen je Lieferant, Artikelnummer und Variante.

    Kommt ein Artikel von einem anderen Versender, steht er zweimal in der Liste: beim Versender
    (dort bestellen, mit dessen Artikelnummer, Lieferung an den Veredler) und beim Veredler als
    angelieferte Rohware.
    """
    totals = defaultdict(lambda: [0, 0])
    for item in _submitted_items(order_round):
        supplier = item.product.supplier.name
        personalized = item.quantity if item.personalizations.all() else 0
        keys = [(supplier, item.supplier_sku, item.product_name, item.variant_label,
                 f"Rohware von {item.shipper}" if item.shipper else "")]
        if item.shipper:
            keys.append((f"{item.shipper} (Lieferung an {supplier})", item.shipper_sku, item.product_name,
                         item.variant_label, f"an {supplier} liefern"))
        for key in keys:
            totals[key][0] += item.quantity
            totals[key][1] += personalized
    report = Report(
        "Lieferantenliste",
        order_round,
        [
            Column("Artikelnummer", 3.0),
            Column("Artikel", 4.5),
            Column("Variante", 3.5),
            Column("Menge", 1.6),
            Column("davon personalisiert", 2.3),
            Column("Hinweis", 2.6),
        ],
        section_columns=["Lieferant"],
    )
    by_supplier = defaultdict(list)
    for (supplier, sku, product, variant, note), (quantity, personalized) in sorted(totals.items()):
        by_supplier[supplier].append([sku, product, variant or "–", quantity, personalized or "", note])
    for supplier, rows in by_supplier.items():
        report.sections.append(
            Section(supplier, [supplier], rows=rows, footer=f"Gesamt: {sum(r[3] for r in rows)} Stück")
        )
    return report


def personalization_report(order_round):
    """Jede Personalisierung einzeln, mit Vorschaubild im PDF."""
    report = Report(
        "Personalisierungsliste",
        order_round,
        [
            Column("Artikel", 2.3),
            Column("Variante", 1.5),
            Column("Feld", 1.5),
            Column("Text", 2.1),
            Column("Schrift", 1.6),
            Column("Farbe", 1.5),
            Column("CMYK", 1.9),
            Column("Code", 1.5),
            Column("Menge", 1.2),
            Column("Besteller", 2.0),
            Column("Vorschau", 2.5, export=False),
        ],
        section_columns=["Lieferant"],
        empty_text="Keine personalisierten Artikel bestellt.",
    )
    personalizations = (
        OrderItemPersonalization.objects.filter(
            item__order__order_round=order_round, item__order__status=Order.Status.SUBMITTED
        )
        .select_related("field", "item__order__user", "item__product__supplier", "item__variant")
        .prefetch_related("item__personalizations")
        .order_by("item__product__supplier__name", "item__product_name", "item__variant_label", "text", "pk")
    )
    sections = {}
    for p in personalizations:
        item = p.item
        supplier = item.product.supplier.name
        section = sections.setdefault(supplier, Section(supplier, [supplier]))
        section.rows.append(
            [
                item.product_name, item.variant_label or "–", p.label, p.text, p.font_name, p.color_name,
                cmyk_label(p.color_cmyk), p.color_code, item.quantity, item.order.customer_name, Preview(p),
            ]
        )
    for section in sections.values():
        section.footer = f"{sum(r[8] for r in section.rows)} Stück"
    report.sections = list(sections.values())
    return report


def packing_report(order_round):
    """Eine Liste pro Person (alle ihre Bestellungen zusammen) zum Packen und Abhaken bei der Ausgabe."""
    report = Report(
        "Packliste",
        order_round,
        [
            Column("Nr.", 1.2),
            Column("Menge", 1.4),
            Column("Artikel", 4.8),
            Column("Variante", 3.4),
            Column("Personalisierung", 4.8),
            Column("Betrag", 2.2, money=True),
        ],
        section_columns=["Besteller", "E-Mail"],
        keep_sections_together=True,
        empty_text="Keine abgeschickten Bestellungen.",
    )
    orders = (
        order_round.orders.filter(status=Order.Status.SUBMITTED)
        .select_related("user")
        .prefetch_related("items__personalizations")
        .order_by("user__last_name", "user__first_name", "user__email", "submitted_at", "pk")
    )
    for customer in customers(orders):
        rows = [
            [order.pk, item.quantity, item.product_name, item.variant_label or "–", _personalization_text(item), item.total]
            for order in customer.orders
            for item in order.items.all()
        ]
        numbers = ", ".join(str(o.pk) for o in customer.orders)
        label = "Bestellungen" if len(customer.orders) > 1 else "Bestellung"
        status = []
        status.append(f"bezahlt {euro(customer.paid_amount)}" if customer.is_paid else "[  ] bezahlt")
        status.append("abgeholt" if customer.is_picked_up else "[  ] abgeholt")
        report.sections.append(
            Section(
                customer.customer_name,
                [customer.customer_name, customer.user.email],
                subheading=" · ".join(part for part in (customer.user.email, f"{label} {numbers}") if part),
                rows=rows,
                footer=" · ".join([f"Summe {euro(customer.total)}", *status]),
            )
        )
    return report


BUILDERS = {"suppliers": supplier_report, "personalizations": personalization_report, "packing": packing_report}


def build(slug, order_round):
    return BUILDERS[slug](order_round)


# --- Ausgabeformate --------------------------------------------------------


def _flat(report):
    columns = [c for c in report.columns if c.export]
    indexes = [i for i, c in enumerate(report.columns) if c.export]
    header = report.section_columns + [c.title for c in columns]
    rows = [section.keys + [row[i] for i in indexes] for section in report.sections for row in section.rows]
    money = [False] * len(report.section_columns) + [c.money for c in columns]
    return header, rows, money


def to_csv(report):
    """Semikolon-getrennt mit BOM und Dezimalkomma, damit Excel es direkt richtig öffnet."""
    header, rows, _ = _flat(report)
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(header)
    for row in rows:
        writer.writerow([str(v).replace(".", ",") if isinstance(v, Decimal) else v for v in row])
    return ("\ufeff" + output.getvalue()).encode("utf-8")


def to_xlsx(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    header, rows, money = _flat(report)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = report.title[:31]
    sheet.append(header)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append(row)
    for index, title in enumerate(header, start=1):
        letter = get_column_letter(index)
        values = [str(title)] + [str(r[index - 1]) for r in rows]
        sheet.column_dimensions[letter].width = min(50, max(len(v) for v in values) + 2)
        if money[index - 1]:
            for cell in sheet[letter][1:]:
                cell.number_format = '#,##0.00 "€"'
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def to_pdf(report):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    cell_style = styles["BodyText"].clone("cell", fontSize=9, leading=11)
    head_style = cell_style.clone("head", fontName="Helvetica-Bold")
    order_round = report.order_round
    shop_name = ShopSettings.load().name
    created = timezone.localtime().strftime("%d.%m.%Y, %H:%M")

    def cell(value, column):
        if isinstance(value, Preview):
            png = personalization_image(value.personalization)
            if not png:
                return ""
            image = Image(io.BytesIO(png))
            ratio = image.imageHeight / image.imageWidth
            image.drawWidth = (column.width - 0.3) * cm
            image.drawHeight = image.drawWidth * ratio
            return image
        if column.money and isinstance(value, Decimal):
            return Paragraph(euro(value), cell_style)
        return Paragraph(escape(str(value)), cell_style)

    def table(section):
        data = [[Paragraph(escape(c.title), head_style) for c in report.columns]]
        data += [[cell(v, c) for v, c in zip(row, report.columns)] for row in section.rows]
        result = Table(data, colWidths=[c.width * cm for c in report.columns], repeatRows=1)
        result.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.grey),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return result

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.drawString(doc.leftMargin, 1 * cm, f"{shop_name} · {order_round.name} · {report.title} · erstellt {created}")
        canvas.drawRightString(A4[0] - doc.rightMargin, 1 * cm, f"Seite {doc.page}")
        canvas.restoreState()

    story = [
        Paragraph(escape(f"{report.title} – {order_round.name}"), styles["Title"]),
        Paragraph(escape(f"{shop_name} · Stand {created} Uhr · nur abgeschickte Bestellungen"), styles["Normal"]),
        Spacer(1, 0.5 * cm),
    ]
    if not report.sections:
        story.append(Paragraph(escape(report.empty_text), styles["Normal"]))
    for section in report.sections:
        parts = []
        if section.heading:
            parts.append(Paragraph(escape(section.heading), styles["Heading2"]))
        if section.subheading:
            parts.append(Paragraph(escape(section.subheading), styles["Normal"]))
            parts.append(Spacer(1, 0.15 * cm))
        parts.append(table(section))
        if section.footer:
            parts.append(Spacer(1, 0.15 * cm))
            parts.append(Paragraph(f"<b>{escape(section.footer)}</b>", styles["Normal"]))
        parts.append(Spacer(1, 0.5 * cm))
        story.extend([KeepTogether(parts)] if report.keep_sections_together else parts)

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=1.5 * cm,
        rightMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.8 * cm,
        title=f"{report.title} – {order_round.name}",
        author=shop_name,
    )
    document.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return output.getvalue()


WRITERS = {"csv": to_csv, "xlsx": to_xlsx, "pdf": to_pdf}


def render(report, fmt):
    return WRITERS[fmt](report)
