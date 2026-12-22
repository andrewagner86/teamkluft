from decimal import Decimal

from django import forms
from django.forms import inlineformset_factory, modelformset_factory

from .models import (
    Attribute,
    AttributeValue,
    Category,
    Font,
    PersonalizationColor,
    PersonalizationField,
    Product,
    ProductImage,
    ProductOption,
    Supplier,
    Variant,
)
from .personalization import validate_font_file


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
        fields = ["name", "contact_person", "email", "phone", "customer_number"]


class CategoryForm(UniqueNameForm):

    class Meta:
        model = Category
        fields = ["name", "sort_order"]


class AttributeForm(UniqueNameForm):

    class Meta:
        model = Attribute
        fields = ["name", "sort_order"]
        help_texts = {"name": "z. B. Farbe, Größe, Schnitt"}


AttributeValueFormSet = inlineformset_factory(
    Attribute, AttributeValue, fields=["value", "sort_order"], extra=3, can_delete=True
)


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name",
            "description",
            "category",
            "supplier",
            "supplier_sku",
            "base_price",
            "sort_order",
            "is_active",
            "size_chart",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        suppliers = self.fields["supplier"].queryset
        if self.instance.pk is None and suppliers.count() == 1:
            self.fields["supplier"].initial = suppliers.first()


class ProductOptionsForm(forms.Form):
    """Auswahl der Merkmalswerte eines Artikels mit Aufpreis.

    Pro Wert gibt es eine Checkbox `use_<id>` und ein Feld `surcharge_<id>`.
    """

    def __init__(self, product, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.product = product
        existing = {o.value_id: o for o in product.options.all()}
        self.attributes = list(Attribute.objects.prefetch_related("values"))
        self.rows = []  # für das Template: [(attribute, [(value, use_field, surcharge_field), ...]), ...]
        for attribute in self.attributes:
            entries = []
            for value in attribute.values.all():
                option = existing.get(value.pk)
                self.fields[f"use_{value.pk}"] = forms.BooleanField(required=False, initial=option is not None)
                self.fields[f"surcharge_{value.pk}"] = forms.DecimalField(
                    required=False,
                    max_digits=8,
                    decimal_places=2,
                    initial=option.surcharge if option else Decimal("0"),
                )
                entries.append((value, self[f"use_{value.pk}"], self[f"surcharge_{value.pk}"]))
            self.rows.append((attribute, entries))

    def save(self):
        """Speichert die Optionen. Das Erzeugen der Varianten übernimmt der Aufrufer."""
        existing = {o.value_id: o for o in self.product.options.all()}
        for attribute in self.attributes:
            for value in attribute.values.all():
                use = self.cleaned_data.get(f"use_{value.pk}")
                surcharge = self.cleaned_data.get(f"surcharge_{value.pk}") or Decimal("0")
                option = existing.get(value.pk)
                if use and option is None:
                    ProductOption.objects.create(product=self.product, value=value, surcharge=surcharge)
                elif use and option.surcharge != surcharge:
                    option.surcharge = surcharge
                    option.save(update_fields=["surcharge"])
                elif not use and option is not None:
                    option.delete()


VariantFormSet = modelformset_factory(
    Variant, fields=["is_available", "supplier_sku", "price_override"], extra=0, edit_only=True
)


class ProductImageForm(forms.ModelForm):
    class Meta:
        model = ProductImage
        fields = ["image", "alt_text", "sort_order", "restrict_to", "shows_personalization"]
        widgets = {"restrict_to": forms.CheckboxSelectMultiple}

    def __init__(self, product, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.product = product
        # Nur Werte, die der Artikel tatsächlich anbietet.
        self.fields["restrict_to"].queryset = AttributeValue.objects.filter(product_options__product=product).select_related(
            "attribute"
        )
        self.fields["restrict_to"].label_from_instance = lambda value: value.label


class ProductImageEditForm(ProductImageForm):
    class Meta(ProductImageForm.Meta):
        fields = ["alt_text", "sort_order", "restrict_to", "shows_personalization"]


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


class PersonalizationFieldForm(forms.ModelForm):
    class Meta:
        model = PersonalizationField
        fields = [
            "label",
            "required",
            "font",
            "text_case",
            "max_length",
            "allowed_chars",
            "surcharge",
            "sort_order",
            "area_x",
            "area_y",
            "area_width",
            "area_height",
        ]

    def clean(self):
        cleaned = super().clean()
        area = [cleaned.get(f) for f in ("area_x", "area_y", "area_width", "area_height")]
        if any(v is not None for v in area):
            if any(v is None for v in area):
                raise forms.ValidationError("Für den Vorschau-Bereich alle vier Werte angeben oder alle leer lassen.")
            x, y, w, h = area
            if min(area) < 0 or w <= 0 or h <= 0 or x + w > 100 or y + h > 100:
                raise forms.ValidationError("Der Vorschau-Bereich muss innerhalb des Bildes liegen (0–100 %).")
        return cleaned


class PersonalizationColorForm(forms.ModelForm):
    class Meta:
        model = PersonalizationColor
        fields = ["name", "hex", "sort_order"]
        widgets = {"hex": forms.TextInput(attrs={"type": "color"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Der Farbwähler schickt immer einen Wert; so gelten leere Zusatzzeilen als unverändert.
        self.fields["hex"].initial = "#000000"


PersonalizationColorFormSet = inlineformset_factory(
    PersonalizationField,
    PersonalizationColor,
    form=PersonalizationColorForm,
    extra=2,
    min_num=1,
    validate_min=True,
    can_delete=True,
)
