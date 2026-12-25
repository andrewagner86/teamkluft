from django import forms
from django.core.exceptions import ValidationError

from catalog.models import CatalogImport, Category

from . import schema
from .export import ExportOptions
from .importer import MAX_TOTAL_BYTES

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ALL = "all"
CATEGORIES = "categories"
CATALOG = "catalog"
PRICES = "prices"


class ExportForm(forms.Form):
    """Optionen des Exports, wie in docs/DOKUMENTATION.md, Teil 3, Abschnitt 7.1 beschrieben.

    Die Preisliste nutzt nur die Auswahl der Artikel; Bereiche, Bilder und Kontakte gelten nur für den Katalog.
    """

    format = forms.ChoiceField(
        label="Format", widget=forms.RadioSelect, initial=CATALOG, required=False,
        choices=[(CATALOG, "Katalog (ZIP-Datei)"), (PRICES, "Preisliste (Excel)")],
    )
    sections = forms.MultipleChoiceField(
        label="Bereiche", choices=schema.SECTIONS, widget=forms.CheckboxSelectMultiple,
        initial=[key for key, _ in schema.SECTIONS], required=False,
    )
    scope = forms.ChoiceField(
        label="Artikel", choices=[(ALL, "alle Artikel"), (CATEGORIES, "nur aus bestimmten Kategorien")],
        widget=forms.RadioSelect, initial=ALL, required=False,
    )
    categories = forms.ModelMultipleChoiceField(
        label="Kategorien", queryset=Category.objects.all(), widget=forms.CheckboxSelectMultiple, required=False,
    )
    uncategorized = forms.BooleanField(label="Artikel ohne Kategorie", required=False)
    include_inactive = forms.BooleanField(label="inaktive Artikel mitnehmen", required=False, initial=True)
    include_media = forms.BooleanField(
        label="Bilder und Designs mitnehmen", required=False, initial=True,
        help_text="Ohne sie wird die Datei klein: ein reiner Daten- und Preisstand.",
    )
    include_contacts = forms.BooleanField(
        label="Kontaktdaten der Lieferanten mitnehmen", required=False, initial=False,
        help_text="Ansprechpartner, E-Mail, Telefon und Kundennummer. Für eine vollständige Sicherung an, "
        "zum Weitergeben an einen anderen Verein aus.",
    )

    @property
    def is_price_list(self):
        return self.cleaned_data.get("format") == PRICES

    def clean(self):
        data = super().clean()
        if not self.is_price_list and not data.get("sections"):
            self.add_error("sections", "Bitte mindestens einen Bereich wählen.")
        if (
            (self.is_price_list or schema.PRODUCTS in data.get("sections", []))
            and data.get("scope") == CATEGORIES
            and not data.get("categories")
            and not data.get("uncategorized")
        ):
            raise ValidationError("Bitte mindestens eine Kategorie wählen oder „alle Artikel“.")
        return data

    def options(self):
        data = self.cleaned_data
        by_category = data.get("scope") == CATEGORIES
        return ExportOptions(
            sections={schema.PRODUCTS} if self.is_price_list else set(data["sections"]),
            categories=[c.pk for c in data["categories"]] if by_category else None,
            uncategorized=by_category and data["uncategorized"],
            include_inactive=data["include_inactive"],
            include_media=data["include_media"],
            include_contacts=data["include_contacts"],
        )


MODE_HELP = {
    CatalogImport.Mode.ADD: "Legt nur Neues an. Was es im Shop schon gibt, bleibt unverändert.",
    CatalogImport.Mode.MERGE: "Legt Neues an und aktualisiert Vorhandenes. Was nur im Shop steht, bleibt. "
    "Bestelltes wird nie gelöscht.",
    CatalogImport.Mode.SYNC: "Wie Zusammenführen. Dazu werden Artikel, die im Shop stehen, aber in der Datei fehlen, "
    "inaktiv gesetzt und fehlende Varianten nicht lieferbar. Das gilt nur im Umfang der Datei: bei einem Export "
    "nur aus bestimmten Kategorien für diese Kategorien, bei einer Lieferantenliste für die Artikel dieses Lieferanten.",
}


class ImportUploadForm(forms.Form):
    """Schritt 1: Datei und Betriebsart."""

    file = forms.FileField(
        label="Datei",
        help_text="Die ZIP-Datei aus „Katalog herunterladen“, eine bearbeitete Preisliste (Excel) oder eine "
        "Lieferantenliste (JSON-Datei, mit Bildern als ZIP-Datei).",
    )
    mode = forms.ChoiceField(
        label="Betriebsart", choices=CatalogImport.Mode.choices, widget=forms.RadioSelect,
        initial=CatalogImport.Mode.MERGE,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["file"].widget.attrs["accept"] = ".zip,.xlsx,.json,application/zip,application/json," + XLSX

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith((".zip", ".xlsx", ".json")):
            raise ValidationError(
                "Bitte eine ZIP-Datei aus „Katalog herunterladen“, eine Preisliste (.xlsx) oder eine Lieferantenliste (.json) wählen."
            )
        if upload.size > MAX_TOTAL_BYTES:
            raise ValidationError(f"Die Datei ist zu groß (höchstens {MAX_TOTAL_BYTES // (1024 * 1024)} MB).")
        return upload


class ImportOptionsForm(forms.ModelForm):
    """Schritt 2: Auswahl in der Vorschau. Bereiche nur aus dem, was die Datei enthält."""

    sections = forms.MultipleChoiceField(
        label="Bereiche", widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Bitte mindestens einen Bereich wählen."},
    )

    class Meta:
        model = CatalogImport
        fields = ["mode", "sections", "apply_contacts", "make_backup"]
        widgets = {"mode": forms.RadioSelect}

    def __init__(self, *args, available_sections=None, has_contacts=True, price_list=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.mode_help = MODE_HELP
        if price_list:  # ändert nur Vorhandenes: keine Betriebsart, keine Bereiche
            for name in ("mode", "sections", "apply_contacts"):
                del self.fields[name]
            return
        available = available_sections if available_sections is not None else [key for key, _ in schema.SECTIONS]
        self.fields["sections"].choices = [(key, label) for key, label in schema.SECTIONS if key in available]
        self.fields["mode"].choices = CatalogImport.Mode.choices
        if not has_contacts:
            del self.fields["apply_contacts"]

    def clean_sections(self):
        return list(self.cleaned_data["sections"])
