from io import BytesIO

from django import forms
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

from .branding import refresh_icons
from .models import FONT_STACKS, ShopSettings

LOGO_MAX = (960, 240)  # Kopfzeile zeigt es ~40 px hoch; doppelte Auflösung plus Reserve für hochauflösende Bildschirme


class ColorInput(forms.TextInput):
    """Farbfeld mit Farbwähler und Textfeld (#RRGGBB); das Textfeld darf leer bleiben."""

    template_name = "widgets/color_input.html"

    def __init__(self, fallback="#000000", attrs=None):
        super().__init__({"pattern": "#[0-9a-fA-F]{6}", "maxlength": 7, "size": 8, "spellcheck": "false", **(attrs or {})})
        self.fallback = fallback

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["picker_value"] = value if value and len(str(value)) == 7 else self.fallback
        return context


class LogoInput(forms.ClearableFileInput):
    """Aktuelles Logo als Bild statt als Dateiname, darunter „Logo entfernen“ und die Dateiauswahl."""

    template_name = "widgets/logo_input.html"

    def __init__(self, attrs=None):
        super().__init__({"accept": "image/png,image/jpeg,image/webp", **(attrs or {})})


def normalized_logo(upload):
    """Logo als PNG, ohne leeren Rand, höchstens LOGO_MAX groß (Transparenz bleibt erhalten)."""
    try:
        image = Image.open(upload)
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError):
        raise forms.ValidationError("Die Datei ist kein lesbares Bild.") from None
    image = image.convert("RGBA")
    box = image.getchannel("A").getbbox()  # durchsichtigen Rand abschneiden
    if box:
        image = image.crop(box)
    image.thumbnail(LOGO_MAX, Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return ContentFile(buffer.getvalue(), name="logo.png")


class ShopSettingsForm(forms.ModelForm):
    class Meta:
        model = ShopSettings
        fields = [
            "name", "contact_email", "registration_open",
            "brand_color", "header_color", "accent_color", "footer_color", "font", "theme",
            "logo", "logo_size", "show_name_with_logo",
            "address", "show_email_in_footer", "website_url", "instagram_url", "facebook_url",
            "privacy_policy", "imprint",
        ]
        widgets = {
            "privacy_policy": forms.Textarea(attrs={"rows": 10}),
            "imprint": forms.Textarea(attrs={"rows": 6}),
            "brand_color": ColorInput(),
            "header_color": ColorInput(attrs={"placeholder": "wie Hauptfarbe"}),
            "accent_color": ColorInput(fallback="#a7fd1d", attrs={"placeholder": "keine"}),
            "footer_color": ColorInput(fallback="#404040", attrs={"placeholder": "keine"}),
            "address": forms.Textarea(attrs={"rows": 3}),
            "logo": LogoInput(),
        }

    # Abschnitte der Seite: (Überschrift, Felder)
    sections = [
        ("Allgemein", ["name", "contact_email", "registration_open"]),
        ("Erscheinungsbild", ["brand_color", "header_color", "accent_color", "footer_color", "font", "theme",
                              "logo", "logo_size", "show_name_with_logo"]),
        ("Fußzeile", ["address", "show_email_in_footer", "website_url", "instagram_url", "facebook_url"]),
        ("Rechtliches", ["privacy_policy", "imprint"]),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        brand = self.instance.brand
        self.fields["brand_color"].widget.fallback = brand
        self.fields["header_color"].widget.fallback = self.instance.header_bg
        if self.instance.accent:
            self.fields["accent_color"].widget.fallback = self.instance.accent
        if self.instance.footer_bg:
            self.fields["footer_color"].widget.fallback = self.instance.footer_bg
        self._old_logo = self.instance.logo.name if self.instance.logo else ""

    font_stacks = FONT_STACKS

    def grouped(self):
        return [(title, [self[name] for name in names]) for title, names in self.sections]

    def clean_brand_color(self):
        return self.cleaned_data["brand_color"].lower()

    def clean_header_color(self):
        return (self.cleaned_data.get("header_color") or "").lower()

    def clean_accent_color(self):
        return (self.cleaned_data.get("accent_color") or "").lower()

    def clean_footer_color(self):
        return (self.cleaned_data.get("footer_color") or "").lower()

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and hasattr(logo, "content_type"):  # neu hochgeladen
            return normalized_logo(logo)
        return logo

    def save(self, commit=True):
        settings = super().save(commit)
        old = self._old_logo
        if commit and old and old != (settings.logo.name if settings.logo else ""):
            settings.logo.storage.delete(old)  # ersetztes oder entferntes Logo nicht liegen lassen
        if commit:
            refresh_icons(settings)
        return settings
