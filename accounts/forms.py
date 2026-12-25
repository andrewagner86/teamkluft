from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.urls import reverse
from django.utils.html import format_html

from . import throttle
from .models import InviteCode, User, generate_invite_code, normalize_invite_code

INVALID_INVITE = "Dieser Einladungscode ist ungültig oder abgelaufen."
TOO_MANY_INVITE_ATTEMPTS = "Zu viele falsche Einladungscodes von deinem Anschluss. Bitte versuche es später erneut."

STATUS_MESSAGES = {
    User.Status.PENDING: "Dein Zugang wartet noch auf die Freischaltung.",
    User.Status.REJECTED: "Dein Zugang zu diesem Shop wurde abgelehnt.",
    User.Status.BLOCKED: "Dein Zugang zu diesem Shop ist gesperrt.",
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


class ShopAuthenticationForm(ThrottledLoginMixin, AuthenticationForm):
    """Anmeldung nur mit bestätigter E-Mail und freigeschaltetem Konto."""

    username = forms.EmailField(label="E-Mail", widget=forms.EmailInput(attrs={"autofocus": True}))

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "E-Mail oder Passwort ist falsch.",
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
        if not user.is_member:
            raise forms.ValidationError(STATUS_MESSAGES[user.status], code=user.status)


class RegistrationForm(forms.Form):
    first_name = forms.CharField(label="Vorname", max_length=150)
    last_name = forms.CharField(label="Nachname", max_length=150)
    email = forms.EmailField(label="E-Mail")
    password1 = forms.CharField(label="Passwort", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Passwort wiederholen", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    invite_code = forms.CharField(
        label="Einladungscode",
        max_length=40,
        required=False,
        help_text="Hast du vom Verein einen Code bekommen, ist dein Zugang nach der Bestätigung deiner E-Mail sofort aktiv.",
    )
    privacy_accepted = forms.BooleanField(label="Ich habe die Datenschutzerklärung gelesen.")

    def __init__(self, *args, invite=None, invite_error="", code_required=False, **kwargs):
        """invite/invite_error: Ergebnis der Code-Prüfung in der View (dort wird gegen Durchprobieren gezählt)."""
        super().__init__(*args, **kwargs)
        self.invite = invite
        self.invite_error = invite_error
        if code_required:
            field = self.fields["invite_code"]
            field.required = True
            field.help_text = "Die Registrierung ist nur mit einem Einladungscode des Vereins möglich."

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data["email"]).lower()

    def clean_invite_code(self):
        if self.invite_error:
            raise forms.ValidationError(self.invite_error, code="invalid_invite")
        return self.cleaned_data["invite_code"]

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


class SetupForm(forms.Form):
    """Erstes Admin-Konto mit Einrichtungscode. Den Code prüft die View (gegen Durchprobieren gezählt)."""

    code = forms.CharField(
        label="Einrichtungscode", max_length=40,
        help_text="Steht beim Start im Log des Containers: <code>docker compose logs web</code>",
    )
    shop_name = forms.CharField(label="Name des Shops", max_length=200, help_text="z. B. „TSV Musterstadt“")
    first_name = forms.CharField(label="Vorname", max_length=150)
    last_name = forms.CharField(label="Nachname", max_length=150)
    email = forms.EmailField(label="E-Mail")
    password1 = forms.CharField(label="Passwort", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Passwort wiederholen", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def __init__(self, *args, code_error="", **kwargs):
        super().__init__(*args, **kwargs)
        self.code_error = code_error

    def clean_code(self):
        if self.code_error:
            raise forms.ValidationError(self.code_error, code="invalid_code")
        return self.cleaned_data["code"]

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


class InviteCodeForm(forms.ModelForm):
    class Meta:
        model = InviteCode
        fields = ["code", "label", "valid_until", "is_active"]
        widgets = {"valid_until": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["code"]
        field.widget.attrs.update(autocomplete="off", autocapitalize="characters")
        if self.instance.pk is None:
            field.required = False
            field.help_text = "Leer lassen, dann wird ein zufälliger Code erzeugt."

    def clean_code(self):
        code = normalize_invite_code(self.cleaned_data["code"])
        if not code:
            if self.instance.pk:
                raise forms.ValidationError("Bitte einen Code angeben.")
            code = generate_invite_code()
            while InviteCode.objects.filter(code=code).exists():
                code = generate_invite_code()
        elif len(code) < 6:
            raise forms.ValidationError("Der Code muss mindestens 6 Zeichen haben, damit er nicht leicht zu erraten ist.")
        duplicates = InviteCode.objects.filter(code=code).exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise forms.ValidationError("Diesen Code gibt es schon.")
        return code


# --- Eigenes Profil ------------------------------------------------------------------


class ProfileNameForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.fields:
            self.fields[name].required = True


class CurrentPasswordMixin:
    """Prüft das aktuelle Passwort. Fehlversuche zählen wie falsche Anmeldungen."""

    wrong_password = "Das Passwort ist nicht richtig."

    def check_current_password(self, field):
        password = self.cleaned_data.get(field) or ""
        checks = [("login_account_ip", f"{self.user.email}|{throttle.client_ip(self.request)}"), ("login_account", self.user.email)]
        wait = throttle.wait_any(checks)
        if wait:
            raise forms.ValidationError(
                f"Zu viele falsche Passwörter. Bitte warte {throttle.minutes_text(wait)}.", code="throttled"
            )
        if not self.user.check_password(password):
            throttle.hit(checks)
            raise forms.ValidationError(self.wrong_password, code="password_incorrect")
        return password


class EmailChangeForm(CurrentPasswordMixin, forms.Form):
    new_email = forms.EmailField(label="Neue E-Mail-Adresse")
    password = forms.CharField(
        label="Aktuelles Passwort", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )

    def __init__(self, *args, user, request, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.request = request

    def clean_new_email(self):
        email = User.objects.normalize_email(self.cleaned_data["new_email"]).lower()
        if email == self.user.email:
            raise forms.ValidationError("Das ist bereits deine E-Mail-Adresse.")
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Diese Adresse wird schon von einem anderen Konto verwendet.")
        return email

    def clean_password(self):
        return self.check_current_password("password")


class ProfilePasswordForm(CurrentPasswordMixin, forms.Form):
    old_password = forms.CharField(
        label="Aktuelles Passwort", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )
    new_password1 = forms.CharField(
        label="Neues Passwort", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )
    new_password2 = forms.CharField(
        label="Neues Passwort wiederholen", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )

    def __init__(self, *args, user, request, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.request = request

    def clean_old_password(self):
        return self.check_current_password("old_password")

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("new_password1"), cleaned.get("new_password2")
        if p1 and p2 and p1 != p2:
            self.add_error("new_password2", "Die Passwörter stimmen nicht überein.")
        elif p1:
            try:
                password_validation.validate_password(p1, self.user)
            except forms.ValidationError as error:
                self.add_error("new_password1", error)
        return cleaned

    def save(self):
        self.user.set_password(self.cleaned_data["new_password1"])
        self.user.save(update_fields=["password"])
        return self.user
