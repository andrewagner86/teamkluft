from decimal import Decimal

from django import forms
from django.forms import inlineformset_factory, modelformset_factory

from ui.widgets import ImageInput

from .models import (
    Attribute,
    AttributeTemplate,
    AttributeValue,
    Category,
    Color,
    ColorShade,
    Finishing,
    Font,
    Manufacturer,
    PersonalizationField,
    Product,
    ProductImage,
    ProductFinishing,
    Supplier,
    Variant,
    image_validators,
    split_values,
)
from .colors import format_cmyk, parse_cmyk
from .ordering import next_sort_order
from .personalization import clean_extra_chars, validate_font_file


class AppendToEndMixin:
    """Neue Einträge kommen ans Ende ihrer Liste; umsortiert wird per Drag & Drop (catalog.ordering)."""

    def save(self, commit=True):
        if self.instance._state.adding:
            self.instance.sort_order = next_sort_order(self.instance)
        return super().save(commit)


class UniqueNameForm(forms.ModelForm):
    """Prüft, dass der Name ohne Rücksicht auf Groß-/Kleinschreibung frei ist (wie der Constraint im Modell)."""

    def clean_name(self):
        name = self.cleaned_data["name"]
        if name and self._meta.model.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Dieser Name ist bereits vergeben.")
        return name


class SupplierForm(UniqueNameForm):

    class Meta:
        model = Supplier
        fields = ["name", "contact_person", "email", "phone", "customer_number", "external_item_fee"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["external_item_fee"].required = False  # leer = keine Gebühr

    def clean_external_item_fee(self):
        return self.cleaned_data.get("external_item_fee") or Decimal("0")


class ManufacturerForm(UniqueNameForm):

    class Meta:
        model = Manufacturer
        fields = ["name", "website"]


class FinishingForm(AppendToEndMixin, UniqueNameForm):

    class Meta:
        model = Finishing
        fields = ["name", "effect"]
        help_texts = {"name": "z. B. Siebdruck, Flex, Flock, Bestickung"}


class ProductFinishingForm(AppendToEndMixin, forms.ModelForm):
    class Meta:
        model = ProductFinishing
        fields = ["finishing", "surcharge", "personalization_surcharge"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["finishing"].empty_label = "Bitte wählen"


ProductFinishingFormSet = inlineformset_factory(
    Product, ProductFinishing, form=ProductFinishingForm, extra=1, can_delete=True
)


class CategoryForm(AppendToEndMixin, UniqueNameForm):

    class Meta:
        model = Category
        fields = ["name"]


class AttributeTemplateForm(AppendToEndMixin, UniqueNameForm):
    long_fields = ("values",)

    class Meta:
        model = AttributeTemplate
        fields = ["name", "attribute_name", "values"]
        widgets = {"values": forms.Textarea(attrs={"rows": 10})}

    def clean_values(self):
        values = split_values(self.cleaned_data["values"])
        if not values:
            raise forms.ValidationError("Bitte mindestens einen Wert angeben.")
        return "\n".join(values)


class ProductAttributeForm(AppendToEndMixin, forms.ModelForm):
    """Merkmal eines Artikels; neue Werte lassen sich gesammelt einfügen (einer pro Zeile)."""

    new_values = forms.CharField(
        label="Werte hinzufügen",
        required=False,
        widget=forms.Textarea(attrs={"rows": 5, "placeholder": "S\nM\nL\nXL"}),
        help_text="Ein Wert pro Zeile (oder mit Semikolon getrennt). Vorhandene Werte werden übersprungen.",
    )

    class Meta:
        model = Attribute
        fields = ["name"]

    def __init__(self, product, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.product = product
        self.instance.product = product

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if self.product.attributes.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Dieser Artikel hat schon ein Merkmal mit diesem Namen.")
        return name

    def clean_new_values(self):
        return split_values(self.cleaned_data["new_values"])


class AttributeValueForm(AppendToEndMixin, forms.ModelForm):
    class Meta:
        model = AttributeValue
        fields = ["value", "surcharge"]


class BaseAttributeValueFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        seen = set()
        for form in self.forms:
            if not getattr(form, "cleaned_data", None) or form.cleaned_data.get("DELETE"):
                continue
            value = (form.cleaned_data.get("value") or "").lower()
            if value in seen:
                form.add_error("value", "Dieser Wert kommt doppelt vor.")
            seen.add(value)
        self.values_in_use = seen


AttributeValueFormSet = inlineformset_factory(
    Attribute, AttributeValue, form=AttributeValueForm, formset=BaseAttributeValueFormSet, extra=0, can_delete=True
)


class ProductForm(AppendToEndMixin, forms.ModelForm):
    long_fields = ("name",)  # in Formularen mit Spalten doppelt breit

    class Meta:
        model = Product
        fields = [
            "name",
            "description",
            "category",
            "manufacturer",
            "supplier",
            "supplier_sku",
            "shipper",
            "shipper_sku",
            "external_fee",
            "base_price",
            "is_active",
            "size_chart",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 4}), "size_chart": ImageInput("Größentabelle")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        suppliers = self.fields["supplier"].queryset
        if self.instance.pk is None and suppliers.count() == 1:
            self.fields["supplier"].initial = suppliers.first()
        self.fields["shipper"].empty_label = "– besorgt der Lieferant selbst –"

    def save(self, commit=True):
        if not self.instance._state.adding and "category" in self.changed_data:
            self.instance.sort_order = next_sort_order(self.instance)  # ans Ende der neuen Kategorie
        return super().save(commit)

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("shipper"):
            # Ohne Versender gibt es weder dessen Artikelnummer noch eine Gebühr
            cleaned["shipper_sku"] = ""
            cleaned["external_fee"] = None
        return cleaned


VariantFormSet = modelformset_factory(
    Variant, fields=["is_available", "supplier_sku", "price_override"], extra=0, edit_only=True
)


class ProductImageForm(forms.ModelForm):
    class Meta:
        model = ProductImage
        fields = ["image", "alt_text", "restrict_to"]
        widgets = {"restrict_to": forms.CheckboxSelectMultiple}

    def __init__(self, product, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.product = product
        # Nur Werte, die der Artikel tatsächlich anbietet.
        self.fields["restrict_to"].queryset = AttributeValue.objects.filter(attribute__product=product).select_related(
            "attribute"
        )
        self.fields["restrict_to"].label_from_instance = lambda value: value.label


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    """Mehrere Bilder in einem Feld; jedes wird einzeln geprüft (Bildformat, Endung, Größe)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": "image/*"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = [f for f in (data if isinstance(data, (list, tuple)) else [data]) if f]
        if not files:
            raise forms.ValidationError(self.error_messages["required"], code="required")
        cleaned, errors = [], []
        for file in files:
            try:
                cleaned.append(super().clean(file, initial))
            except forms.ValidationError as error:
                errors.extend(f"{file.name}: {message}" for message in error.messages)
        if errors:
            raise forms.ValidationError(errors)
        return cleaned


class ProductImageUploadForm(ProductImageForm):
    """Ein oder mehrere Bilder auf einmal, hinten angehängt; Beschreibung und Einschränkung gelten für alle."""

    image = MultipleImageField(
        label="Bilder", validators=image_validators,
        help_text="Mehrere Bilder auf einmal möglich, je höchstens 10 MB (JPG, PNG oder WebP).",
    )

    field_order = ["image"]

    class Meta(ProductImageForm.Meta):
        fields = ["alt_text", "restrict_to"]

    def save(self, commit=True):
        """Legt je Datei ein Bild an, in der Reihenfolge der Auswahl hinter den vorhandenen; gibt die Bilder zurück."""
        data = self.cleaned_data
        images = []
        for file in data["image"]:
            image = ProductImage(product=self.instance.product, image=file, alt_text=data["alt_text"])
            image.sort_order = next_sort_order(image)
            image.save()
            image.restrict_to.set(data["restrict_to"])
            images.append(image)
        return images


class ProductImageEditForm(ProductImageForm):
    class Meta(ProductImageForm.Meta):
        fields = ["alt_text", "restrict_to"]


# --- Personalisierung ------------------------------------------------------------


class FontForm(UniqueNameForm):

    class Meta:
        model = Font
        fields = ["name", "file"]
        help_texts = {"file": "TTF oder OTF. Die Lizenz muss die Nutzung im Web erlauben (z. B. Google Fonts)."}

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file and hasattr(file, "read"):
            validate_font_file(file)
        return file


class PersonalizationFieldForm(AppendToEndMixin, forms.ModelForm):
    class Meta:
        model = PersonalizationField
        # Schrift, Farbe und Lage legt die Textebene im Designer fest
        fields = ["label", "required", "text_case", "max_length", "allowed_chars", "extra_chars", "surcharge"]

    def clean_extra_chars(self):
        return clean_extra_chars(self.cleaned_data.get("extra_chars"))


class ColorForm(AppendToEndMixin, UniqueNameForm):
    """Farbe der Palette: Name und Bildschirmfarbe; CMYK und Code je Veredelung (ColorShadeFormSet)."""

    class Meta:
        model = Color
        fields = ["name", "hex"]
        widgets = {"hex": forms.TextInput(attrs={"type": "color"})}
        help_texts = {"name": "z. B. Vereinsrot, Weiß, Gold"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["hex"].initial = "#000000"

    def clean_hex(self):
        return self.cleaned_data["hex"].lower()


class ColorShadeForm(forms.ModelForm):
    class Meta:
        model = ColorShade
        fields = ["finishing", "cmyk", "code"]
        widgets = {
            "cmyk": forms.TextInput(attrs={"placeholder": "z. B. 0/0/0/100", "size": 14}),
            "code": forms.TextInput(attrs={"placeholder": "z. B. Garn 1147"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["finishing"].empty_label = "Veredelung wählen"

    def clean_cmyk(self):
        return format_cmyk(parse_cmyk(self.cleaned_data.get("cmyk")))


class BaseColorShadeFormSet(forms.BaseInlineFormSet):
    """Mindestens eine Veredelung; je noch fehlender Veredelung eine leere Zeile zum Ausfüllen."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Zeilen insgesamt: vorhandene + eine je fehlender Veredelung, mindestens eine
        # (Django rechnet max(vorhandene, min_num) + extra).
        configured = self.get_queryset().count()
        missing = Finishing.objects.exclude(pk__in=self.get_queryset().values("finishing")).count()
        self.extra = max(configured + missing, 1) - max(configured, self.min_num)


ColorShadeFormSet = inlineformset_factory(
    Color, ColorShade, form=ColorShadeForm, formset=BaseColorShadeFormSet, can_delete=True,
    min_num=1, validate_min=True,
)
