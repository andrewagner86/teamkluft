from django import forms
from django.contrib import admin

from tenants.models import Tenant

from .models import Supplier

SUPPLIER_FIELDS = ["name", "contact_person", "email", "phone", "customer_number"]


class SupplierAddForm(forms.ModelForm):
    """Beim Anlegen im Systemadmin gibt es keinen aktiven Mandanten, daher wird er explizit gewählt."""

    tenant = forms.ModelChoiceField(queryset=Tenant.objects.all(), label="Mandant")

    class Meta:
        model = Supplier
        fields = SUPPLIER_FIELDS

    def save(self, commit=True):
        self.instance.tenant = self.cleaned_data["tenant"]
        return super().save(commit)


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    """Systemadmin-Sicht über alle Mandanten. Mandanten-Admins bekommen später eine eigene Oberfläche."""

    list_display = ["name", "tenant", "contact_person", "email"]
    list_filter = ["tenant"]
    search_fields = ["name"]
    readonly_fields = ["tenant"]

    def get_fields(self, request, obj=None):
        return ["tenant", *SUPPLIER_FIELDS]

    def get_readonly_fields(self, request, obj=None):
        return ["tenant"] if obj else []

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = SupplierAddForm
        return super().get_form(request, obj, **kwargs)
