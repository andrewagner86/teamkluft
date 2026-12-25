from pathlib import Path

from django import forms
from django.core.files.base import ContentFile

from catalog.forms import UniqueNameForm

from . import sources
from .models import Motif


class MotifForm(UniqueNameForm):
    """Motiv hochladen; die Datei wird beim Prüfen in ein PNG mit Transparenz umgewandelt."""

    class Meta:
        model = Motif
        fields = ["name", "source", "remove_background"]
        help_texts = {
            "source": "EPS, PDF, AI, SVG, DXF, PNG oder WebP (am besten mit transparentem Hintergrund); "
            "JPG nur mit „Hintergrund entfernen“. Höchstens 20 MB."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["source"].widget.attrs["accept"] = ",".join(f".{ext}" for ext in sources.EXTENSIONS)
        self.converted = None

    def clean(self):
        cleaned = super().clean()
        upload = cleaned.get("source")
        changed = "source" in self.changed_data or "remove_background" in self.changed_data
        if upload and changed and not self.errors:
            if hasattr(upload, "read"):
                upload.seek(0)
                data, name = upload.read(), upload.name
                upload.seek(0)
            else:  # unveränderte Datei, nur „Hintergrund entfernen“ umgeschaltet
                with upload.open("rb") as handle:
                    data, name = handle.read(), upload.name
            try:
                self.converted = sources.convert(data, name, cleaned.get("remove_background", False))
            except forms.ValidationError as error:
                self.add_error("source", error)
        return cleaned

    def save(self, commit=True):
        motif = super().save(commit=False)
        if self.converted is not None:
            name = Path(motif.source.name or "motiv").stem + ".png"
            motif.image.save(name, ContentFile(sources.to_png_bytes(self.converted)), save=False)
        if commit:
            motif.save()
        return motif
