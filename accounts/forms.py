from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .models import Membership

STATUS_MESSAGES = {
    Membership.Status.PENDING: "Dein Zugang wartet noch auf die Freischaltung.",
    Membership.Status.REJECTED: "Dein Zugang zu diesem Shop wurde abgelehnt.",
    Membership.Status.BLOCKED: "Dein Zugang zu diesem Shop ist gesperrt.",
}


class TenantAuthenticationForm(AuthenticationForm):
    """Anmeldung nur mit aktivem Zugang zum Mandanten der aufgerufenen Subdomain."""

    username = forms.EmailField(label="E-Mail", widget=forms.EmailInput(attrs={"autofocus": True}))

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "E-Mail oder Passwort ist falsch.",
        "no_access": "Mit diesem Konto hast du keinen Zugang zu diesem Shop.",
    }

    def clean_username(self):
        return self.cleaned_data["username"].lower()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        tenant = getattr(self.request, "tenant", None)
        membership = Membership.objects.filter(user=user, tenant=tenant).first() if tenant else None
        if membership is None:
            raise forms.ValidationError(self.error_messages["no_access"], code="no_access")
        if not membership.is_active:
            raise forms.ValidationError(STATUS_MESSAGES[membership.status], code=membership.status)
