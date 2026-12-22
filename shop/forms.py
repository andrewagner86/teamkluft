from django import forms

from .models import ShopSettings


class ShopSettingsForm(forms.ModelForm):
    class Meta:
        model = ShopSettings
        fields = ["name", "contact_email", "registration_open", "privacy_policy", "imprint"]
        widgets = {
            "privacy_policy": forms.Textarea(attrs={"rows": 10}),
            "imprint": forms.Textarea(attrs={"rows": 6}),
        }
