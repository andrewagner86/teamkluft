"""Formular-Widgets für mehrere Apps."""

from django import forms


class ImageInput(forms.ClearableFileInput):
    """Dateiauswahl, darunter das aktuelle Bild statt des Dateinamens und „… entfernen“."""

    template_name = "widgets/image_input.html"

    def __init__(self, noun="Bild", attrs=None):
        super().__init__({"accept": "image/png,image/jpeg,image/webp", **(attrs or {})})
        self.noun = noun

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["noun"] = self.noun
        return context
