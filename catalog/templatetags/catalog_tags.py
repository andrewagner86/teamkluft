from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def euro(value):
    """Formatiert einen Betrag deutsch: 1234.5 -> „1.234,50 €“."""
    if value in (None, ""):
        return ""
    amount = Decimal(value).quantize(Decimal("0.01"))
    text = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text} €"


@register.filter
def price_range_label(value):
    """(min, max) -> „ab 20,00 €“ bzw. „20,00 €“, None -> „nicht lieferbar“."""
    if not value:
        return "nicht lieferbar"
    low, high = value
    return euro(low) if low == high else f"ab {euro(low)}"
