from django import forms
from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse

from accounts.admin import MembershipInline

from . import services
from .models import Tenant


class TenantDeleteForm(forms.Form):
    """Rückfrage vor dem Löschen: die Subdomain muss abgetippt werden."""

    confirm_slug = forms.CharField(label="Zur Bestätigung die Subdomain eintippen", max_length=63)
    delete_accounts = forms.BooleanField(
        label="Konten löschen, die zu keinem anderen Mandanten gehören",
        required=False,
        initial=True,
        help_text="Ohne Haken bleiben die Konten ohne Zugang bestehen.",
    )

    def __init__(self, tenant, *args, **kwargs):
        self.tenant = tenant
        super().__init__(*args, **kwargs)

    def clean_confirm_slug(self):
        value = self.cleaned_data["confirm_slug"].strip().lower()
        if value != self.tenant.slug:
            raise forms.ValidationError(f"Bitte genau „{self.tenant.slug}“ eingeben.")
        return value


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "is_active", "registration_open", "created_at"]
    list_filter = ["is_active", "registration_open"]
    search_fields = ["name", "slug"]
    inlines = [MembershipInline]

    def get_actions(self, request):
        # Sammel-Löschen würde die Rückfrage umgehen
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    def delete_view(self, request, object_id, extra_context=None):
        tenant = self.get_object(request, unquote(object_id))
        if tenant is None:
            return self._get_obj_does_not_exist_redirect(request, self.opts, object_id)
        if not self.has_delete_permission(request, tenant):
            raise PermissionDenied

        form = TenantDeleteForm(tenant, request.POST or None)
        if request.method == "POST" and form.is_valid():
            name = str(tenant)
            self.log_deletions(request, Tenant.objects.filter(pk=tenant.pk))
            deleted_accounts = services.delete_tenant(tenant, delete_accounts=form.cleaned_data["delete_accounts"])
            messages.success(
                request,
                f"Mandant „{name}“ mit allen Daten gelöscht"
                + (f", dazu {deleted_accounts} Konten." if deleted_accounts else "."),
            )
            return redirect(reverse("admin:tenants_tenant_changelist"))

        context = {
            **self.admin_site.each_context(request),
            "title": f"Mandant „{tenant}“ löschen",
            "opts": self.opts,
            "object": tenant,
            "summary": services.deletion_summary(tenant),
            "form": form,
            **(extra_context or {}),
        }
        return TemplateResponse(request, "admin/tenants/tenant/delete_confirmation.html", context)
