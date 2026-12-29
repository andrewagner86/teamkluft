"""Pictogramme als Inline-SVG: {% icon "cart-outline" %} oder {% icon "menu" label="Menü" %}.

Die Pfade stammen aus Material Design Icons (siehe ui/icons.py). Inline statt
Icon-Schrift: keine zusätzliche Datei, keine externen Anfragen, Farbe über
currentColor.

Dazu Schalter für Ja/Nein-Felder: {{ field|switch }}.
"""

from django import template
from django.utils.html import format_html

from ui.icons import ICONS

register = template.Library()

MESSAGE_ICONS = {
    "success": "check-circle-outline",
    "error": "alert-circle-outline",
    "warning": "alert-outline",
    "info": "information-outline",
    "debug": "information-outline",
}


@register.simple_tag
def icon(name, label="", css=""):
    try:
        path = ICONS[name]
    except KeyError:
        raise template.TemplateSyntaxError(
            f"Unbekanntes Icon „{name}“. Neue Icons mit scripts/add_icons.py übernehmen."
        ) from None
    classes = f"icon {css}".strip()
    if label:
        return format_html(
            '<svg class="{}" viewBox="0 0 24 24" role="img" aria-label="{}"><path d="{}"/></svg>', classes, label, path
        )
    return format_html(
        '<svg class="{}" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="{}"/></svg>', classes, path
    )


@register.filter
def switch(field):
    """Ja/Nein-Feld eines Formulars als Schalter: {{ form.is_active|switch }}. Zum Auswählen aus Listen: Checkbox."""
    return field.as_widget(attrs={"class": "switch", "role": "switch"})


@register.filter
def message_icon(message):
    return MESSAGE_ICONS.get(getattr(message, "level_tag", ""), "information-outline")
