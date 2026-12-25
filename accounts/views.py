from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordResetView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from . import setup, throttle
from shop.models import ShopSettings

from .emails import notify_admins_of_pending, send_shop_mail, send_verification_mail, shop_from_email
from .forms import (
    INVALID_INVITE,
    TOO_MANY_INVITE_ATTEMPTS,
    EmailChangeForm,
    EmailForm,
    ProfileNameForm,
    ProfilePasswordForm,
    RegistrationForm,
    SetupForm,
    ShopAuthenticationForm,
)
from .models import InviteCode, User
from .tokens import make_email_change_token, read_email_change_token, read_verification_token


def _check_invite(request, value):
    """Gültiger Einladungscode oder (None, Fehlertext). Falsche Codes zählen gegen Durchprobieren."""
    if not value:
        return None, ""
    checks = [("invite_ip", throttle.client_ip(request))]
    if throttle.wait_any(checks):
        return None, TOO_MANY_INVITE_ATTEMPTS
    invite = InviteCode.find_usable(value)
    if invite is None:
        throttle.hit(checks)
        return None, INVALID_INVITE
    return invite, ""


TOO_MANY_SETUP_ATTEMPTS = "Zu viele falsche Einrichtungscodes von deinem Anschluss. Bitte versuche es später erneut."


def setup_view(request):
    """Erstes Admin-Konto anlegen. Nur solange es keinen Admin gibt, und nur mit Einrichtungscode."""
    if not setup.needs_setup():
        return redirect("home")
    shop = ShopSettings.load()
    code_error = ""
    if request.method == "POST":
        checks = [("setup_ip", throttle.client_ip(request))]
        if throttle.wait_any(checks):
            code_error = TOO_MANY_SETUP_ATTEMPTS
        elif not setup.check(request.POST.get("code", "")):
            throttle.hit(checks)
            code_error = "Der Einrichtungscode stimmt nicht."
    form = SetupForm(request.POST or None, code_error=code_error, initial={"shop_name": "" if shop.name == "Vereinsshop" else shop.name})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            # Wer den Code kennt, richtet den Shop ein: Eine schon registrierte Adresse wird zum Admin.
            user = User.objects.filter(email__iexact=data["email"]).first()
            if user is None:
                user = User.objects.create_superuser(data["email"], data["password1"])
            user.set_password(data["password1"])
            user.first_name, user.last_name = data["first_name"], data["last_name"]
            user.role, user.status, user.is_active = User.Role.ADMIN, User.Status.ACTIVE, True
            user.is_staff = user.is_superuser = True
            user.email_verified_at = user.email_verified_at or timezone.now()
            user.decided_at = timezone.now()
            user.save()
            shop.name = data["shop_name"]
            if not shop.contact_email:
                shop.contact_email = data["email"]
            shop.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(
            request, "Der Shop ist eingerichtet und du bist als Admin angemeldet. Trag jetzt Logo, Impressum und Datenschutzerklärung ein."
        )
        return redirect("backoffice:settings")
    return render(request, "accounts/setup.html", {"form": form}, status=400 if form.errors else 200)


class ShopLoginView(LoginView):
    authentication_form = ShopAuthenticationForm
    redirect_authenticated_user = True

    def dispatch(self, request, *args, **kwargs):
        if setup.needs_setup():
            return redirect("setup")
        return super().dispatch(request, *args, **kwargs)


@setup.redirect_to_setup
def register(request):
    shop = ShopSettings.load()
    if request.user.is_authenticated:
        return redirect("home")

    code = (request.POST.get("invite_code") if request.method == "POST" else request.GET.get("code")) or ""
    invite, invite_error = _check_invite(request, code)
    if not shop.registration_open and invite is None:
        # Ohne Selbstregistrierung geht es nur mit gültigem Einladungscode.
        context = {"code": code, "error": invite_error}
        return render(request, "accounts/registration_closed.html", context, status=403)

    form = RegistrationForm(
        request.POST or None,
        invite=invite,
        invite_error=invite_error,
        code_required=not shop.registration_open,
        initial={"invite_code": code},
    )
    if request.method == "POST" and form.is_valid():
        ip = throttle.client_ip(request)
        if not throttle.check_and_hit([("register_ip", ip)]):
            form.add_error(None, "Von deinem Anschluss kamen gerade sehr viele Registrierungen. Bitte versuche es später erneut.")
            return render(request, "accounts/register.html", {"form": form}, status=429)
        data = form.cleaned_data
        mail_allowed = throttle.check_and_hit([("mail_address", data["email"]), ("mail_ip", ip)])
        existing = User.objects.filter(email__iexact=data["email"]).first()
        if existing:
            # Nicht verraten, dass die Adresse schon registriert ist: gleiche Antwort,
            # aber eine Hinweis-Mail an den Inhaber der Adresse (begrenzt, gegen Mail-Spam).
            if not mail_allowed:
                request.session["registered_email"] = data["email"]
                return redirect("register_done")
            send_shop_mail(request, "already_registered", [existing.email], {"user": existing})
        else:
            extra = {}
            if form.invite:
                extra = {"invite_code": form.invite, "status": User.Status.ACTIVE, "decided_at": timezone.now()}
            with transaction.atomic():
                user = User.objects.create_user(
                    data["email"], data["password1"], first_name=data["first_name"], last_name=data["last_name"], **extra
                )
            send_verification_mail(request, user)
        request.session["registered_email"] = data["email"]
        return redirect("register_done")

    return render(request, "accounts/register.html", {"form": form, "invite": invite})


def register_done(request):
    return render(request, "accounts/register_done.html", {"email": request.session.get("registered_email")})


def verify_email(request, token):
    payload = read_verification_token(token)
    if payload is None:
        return render(request, "accounts/verify_failed.html", status=400)
    user_id, email = payload
    user = User.objects.filter(pk=user_id, email=email).first()
    if user is None:
        return render(request, "accounts/verify_failed.html", status=400)

    newly_verified = user.email_verified_at is None
    if newly_verified:
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email_verified_at"])

    if newly_verified and user.status == User.Status.PENDING:
        notify_admins_of_pending(request, user)
    return render(request, "accounts/verify_done.html", {"verified_user": user})


class ShopPasswordResetView(PasswordResetView):
    """Passwort-Reset mit dem Shop als Absender und Schutz gegen Mail-Spam."""

    email_template_name = "emails/password_reset.txt"
    subject_template_name = "emails/password_reset_subject.txt"

    def form_valid(self, form):
        checks = [("mail_address", form.cleaned_data["email"].lower()), ("mail_ip", throttle.client_ip(self.request))]
        if not throttle.check_and_hit(checks):
            # Gleiche Antwort wie beim Versand, aber keine weitere Mail
            return redirect(self.get_success_url())
        shop = ShopSettings.load()
        self.from_email = shop_from_email(shop)
        self.extra_email_context = {"shop": shop}
        return super().form_valid(form)


def resend_verification(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(email__iexact=form.cleaned_data["email"], email_verified_at__isnull=True).first()
        checks = [("mail_address", form.cleaned_data["email"]), ("mail_ip", throttle.client_ip(request))]
        allowed = throttle.check_and_hit(checks)
        if allowed and user:
            send_verification_mail(request, user)
        # Gleiche Antwort in jedem Fall, damit sich nicht prüfen lässt, welche Adressen es gibt.
        request.session["registered_email"] = form.cleaned_data["email"]
        return redirect("register_done")
    return render(request, "accounts/resend_verification.html", {"form": form})


# --- Eigenes Profil ------------------------------------------------------------------

PROFILE_FORMS = {"name": ProfileNameForm, "email": EmailChangeForm, "password": ProfilePasswordForm}


@login_required
def profile(request):
    """Name, E-Mail-Adresse und Passwort ändern."""
    user = request.user
    action = request.POST.get("action") if request.method == "POST" else None
    if action is not None and action not in PROFILE_FORMS:
        action = None

    def build(name, bound):
        data = request.POST if bound else None
        if name == "name":
            return ProfileNameForm(data, instance=user, prefix=name)
        return PROFILE_FORMS[name](data, user=user, request=request, prefix=name)

    forms = {name: build(name, name == action) for name in PROFILE_FORMS}
    if action and forms[action].is_valid():
        form = forms[action]
        if action == "name":
            form.save()
            messages.success(request, "Dein Name wurde gespeichert.")
        elif action == "email":
            new_email = form.cleaned_data["new_email"]
            checks = [("mail_address", new_email), ("mail_ip", throttle.client_ip(request))]
            if throttle.check_and_hit(checks):
                token = make_email_change_token(user, new_email)
                url = request.build_absolute_uri(reverse("confirm_email_change", args=[token]))
                send_shop_mail(request, "email_change", [new_email], {"user": user, "new_email": new_email, "confirm_url": url})
                messages.success(
                    request,
                    f"Wir haben einen Bestätigungslink an {new_email} geschickt. Erst nach dem Klick darauf gilt die neue Adresse.",
                )
            else:
                messages.error(request, "Gerade wurden zu viele E-Mails verschickt. Bitte versuche es später erneut.")
        else:
            form.save()
            update_session_auth_hash(request, user)  # angemeldet bleiben
            send_shop_mail(request, "password_changed", [user.email], {"user": user})
            messages.success(request, "Dein Passwort wurde geändert.")
        return redirect("profile")

    return render(request, "accounts/profile.html", {"forms": forms})


def confirm_email_change(request, token):
    payload = read_email_change_token(token)
    if payload is None:
        return render(request, "accounts/email_change_failed.html", status=400)
    user_id, old_email, new_email = payload
    user = User.objects.filter(pk=user_id).first()
    if user is None or user.email not in (old_email, new_email):
        return render(request, "accounts/email_change_failed.html", status=400)
    if user.email == old_email:
        if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
            return render(request, "accounts/email_change_failed.html", {"taken": True}, status=400)
        user.email = new_email
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email", "email_verified_at"])
        send_shop_mail(request, "email_changed", [old_email], {"user": user, "new_email": new_email})
    return render(request, "accounts/email_change_done.html", {"new_email": new_email})
