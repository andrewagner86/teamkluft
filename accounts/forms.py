from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.urls import reverse
from django.utils.html import format_html

from . import throttle
from .models import Membership, User

STATUS_MESSAGES = {
    Membership.Status.PENDING: "Dein Zugang wartet noch auf die Freischaltung.",
    Membership.Status.REJECTED: "Dein Zugang zu diesem Shop wurde abgelehnt.",
    Membership.Status.BLOCKED: "Dein Zugang zu diesem Shop ist gesperrt.",
}


class ThrottledLoginMixin:
    """Sperrt die Anmeldung nach zu vielen falschen Passwörtern, unabhängig davon, ob das Konto existiert.

    Auch das richtige Passwort wird während der Sperre abgelehnt, sonst ließe sich weiter raten.
    """

    def _throttle_checks(self):
        email = (self.cleaned_data.get("username") or "").lower()
        ip = throttle.client_ip(self.request) if self.request else "unbekannt"
        return [("login_account_ip", f"{email}|{ip}"), ("login_account", email), ("login_ip", ip)]

    def clean(self):
        if not (self.cleaned_data.get("username") and self.cleaned_data.get("password")):
            return super().clean()
        checks = self._throttle_checks()
        wait = throttle.wait_any(checks)
        if wait:
            raise forms.ValidationError(
                f"Zu viele fehlgeschlagene Anmeldeversuche. Bitte versuche es in {throttle.minutes_text(wait)} erneut "
                "oder setze dein Passwort zurück.",
                code="throttled",
            )
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            if self.user_cache is None:  # falsches Passwort oder unbekannte E-Mail
                throttle.hit(checks)
            raise
        throttle.clear(checks[:1])
        return cleaned


class TenantAuthenticationForm(ThrottledLoginMixin, AuthenticationForm):
    """Anmeldung nur mit bestätigter E-Mail und aktivem Zugang zum Mandanten der Subdomain."""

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
        if not user.email_verified:
            raise forms.ValidationError(
                format_html(
                    'Bitte bestätige zuerst deine E-Mail-Adresse. <a href="{}">Bestätigungslink erneut senden</a>',
                    reverse("resend_verification"),
                ),
                code="unverified",
            )
        tenant = getattr(self.request, "tenant", None)
        membership = Membership.objects.filter(user=user, tenant=tenant).first() if tenant else None
        if membership is None:
            raise forms.ValidationError(self.error_messages["no_access"], code="no_access")
        if not membership.is_active:
            raise forms.ValidationError(STATUS_MESSAGES[membership.status], code=membership.status)


class RegistrationForm(forms.Form):
    first_name = forms.CharField(label="Vorname", max_length=150)
    last_name = forms.CharField(label="Nachname", max_length=150)
    email = forms.EmailField(label="E-Mail")
    password1 = forms.CharField(label="Passwort", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Passwort wiederholen", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    team = forms.CharField(label="Mannschaft / Abteilung", max_length=200, required=False)
    note = forms.CharField(
        label="Wer bist du?",
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Hilft dem Verein bei der Freischaltung, z. B. „Mutter von Lena, U12“.",
    )
    privacy_accepted = forms.BooleanField(label="Ich habe die Datenschutzerklärung gelesen.")

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data["email"]).lower()

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Die Passwörter stimmen nicht überein.")
        elif p1:
            candidate = User(
                email=cleaned.get("email", ""), first_name=cleaned.get("first_name", ""), last_name=cleaned.get("last_name", "")
            )
            try:
                password_validation.validate_password(p1, candidate)
            except forms.ValidationError as error:
                self.add_error("password1", error)
        return cleaned


class EmailForm(forms.Form):
    email = forms.EmailField(label="E-Mail")

    def clean_email(self):
        return self.cleaned_data["email"].lower()


class GrantAccessForm(EmailForm):
    role = forms.ChoiceField(label="Rolle", choices=Membership.Role.choices, initial=Membership.Role.CUSTOMER)
