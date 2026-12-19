from django import forms
from django.core.exceptions import ValidationError

from catalog.personalization import clean_text
from catalog.templatetags.catalog_tags import euro
from tenants.forms import TenantModelForm

from .models import OrderItem, OrderRound, PickupSlot

DATETIME_FORMAT = "%Y-%m-%dT%H:%M"


class DateTimeLocalInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, **kwargs):
        super().__init__(format=DATETIME_FORMAT, **kwargs)


class OrderRoundForm(TenantModelForm):
    class Meta:
        model = OrderRound
        fields = ["name", "starts_at", "ends_at", "products", "note"]
        widgets = {
            "starts_at": DateTimeLocalInput(),
            "ends_at": DateTimeLocalInput(),
            "products": forms.CheckboxSelectMultiple,
            "note": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {"note": "Erscheint auf der Startseite und in der Bestellbestätigung, z. B. Hinweise zur Lieferzeit."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("starts_at", "ends_at"):
            self.fields[name].input_formats = [DATETIME_FORMAT]
        self.fields["products"].queryset = self.fields["products"].queryset.filter(is_active=True)

    def clean(self):
        cleaned = super().clean()
        starts_at, ends_at = cleaned.get("starts_at"), cleaned.get("ends_at")
        if starts_at and ends_at and ends_at <= starts_at:
            self.add_error("ends_at", "Der Bestellschluss muss nach dem Beginn liegen.")
        return cleaned


class PickupSlotForm(forms.ModelForm):
    class Meta:
        model = PickupSlot
        fields = ["date", "start_time", "end_time", "location", "note"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "start_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "end_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "location": forms.TextInput(attrs={"placeholder": "z. B. Vereinsheim"}),
        }

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_time"), cleaned.get("end_time")
        if start and end and end <= start:
            self.add_error("end_time", "„bis“ muss nach „von“ liegen.")
        return cleaned


PickupSlotFormSet = forms.inlineformset_factory(
    OrderRound, PickupSlot, form=PickupSlotForm, extra=2, can_delete=True
)


class OrderNoteForm(forms.Form):
    admin_note = forms.CharField(
        label="Interne Notiz", required=False, widget=forms.Textarea(attrs={"rows": 2}), max_length=2000
    )


class OrderItemCorrectionForm(forms.ModelForm):
    """Korrektur einer Position durch einen Admin, inklusive Personalisierungstexten."""

    notify = forms.BooleanField(label="Besteller per E-Mail über die Korrektur informieren", required=False)

    class Meta:
        model = OrderItem
        fields = ["quantity", "recipient", "unit_price", "personalization_price"]
        labels = {"unit_price": "Einzelpreis (Artikel)", "personalization_price": "Aufpreis Personalisierung pro Stück"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["quantity"].widget.attrs.update(min=1, max=20)
        self.personalizations = list(self.instance.personalizations.select_related("field"))
        for p in self.personalizations:
            self.fields[f"pers_{p.pk}"] = forms.CharField(
                label=p.label, initial=p.text, max_length=100, required=bool(p.field and p.field.required),
                help_text="Wird wie im Shop in die vorgegebene Schreibweise umgewandelt." if p.field else "",
            )

    def clean(self):
        cleaned = super().clean()
        for p in self.personalizations:
            name = f"pers_{p.pk}"
            if name not in cleaned:
                continue
            raw = cleaned[name]
            try:
                cleaned[name] = clean_text(p.field, raw) if p.field else " ".join(raw.split())
            except ValidationError as error:
                self.add_error(name, error)
        return cleaned

    def changes(self):
        """Beschreibung der Änderungen für Protokoll und E-Mail."""
        result = []
        labels = {"quantity": "Menge", "recipient": "für", "unit_price": "Einzelpreis", "personalization_price": "Aufpreis Personalisierung"}
        for name, label in labels.items():
            old, new = self.initial.get(name), self.cleaned_data.get(name)
            if name in ("unit_price", "personalization_price"):
                if old is not None and new is not None and old != new:
                    result.append(f"{label}: {euro(old)} → {euro(new)}")
            elif (old or "") != (new or ""):
                result.append(f"{label}: {old or '–'} → {new or '–'}")
        for p in self.personalizations:
            new = self.cleaned_data.get(f"pers_{p.pk}", p.text)
            if new != p.text:
                result.append(f"{p.label}: {p.text or '–'} → {new or '–'}")
        return result

    def save(self, commit=True):
        item = super().save(commit=commit)
        if commit:
            for p in self.personalizations:
                new = self.cleaned_data.get(f"pers_{p.pk}", p.text)
                if new != p.text:
                    if new:
                        p.text = new
                        p.save(update_fields=["text"])
                    else:
                        p.delete()
        return item
