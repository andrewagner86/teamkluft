from django import forms

from .models import TenantAwareModel


class TenantModelForm(forms.ModelForm):
    """ModelForm, deren Auswahlfelder nur Datensätze des aktiven Mandanten anbieten.

    Ohne das würde Django für Fremdschlüssel den Standard-Manager (alle
    Mandanten) nehmen. Alle Formulare im Mandantenbereich sollten hiervon erben.
    """

    # Felder, die pro Mandant eindeutig sein müssen (z. B. Name). Django selbst prüft
    # solche Constraints im Formular nicht, weil `tenant` kein Formularfeld ist.
    tenant_unique_fields = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.ModelChoiceField):
                model = field.queryset.model
                if issubclass(model, TenantAwareModel):
                    field.queryset = model.objects.all()

    def clean(self):
        cleaned = super().clean()
        model = self._meta.model
        for name in self.tenant_unique_fields:
            value = cleaned.get(name)
            if value in (None, ""):
                continue
            duplicates = model.objects.filter(**{f"{name}__iexact": value}).exclude(pk=self.instance.pk)
            if duplicates.exists():
                self.add_error(name, "Dieser Name ist bereits vergeben.")
        return cleaned
