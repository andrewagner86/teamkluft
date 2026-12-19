from django import forms

from tenants.forms import TenantModelForm

from .models import OrderRound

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
