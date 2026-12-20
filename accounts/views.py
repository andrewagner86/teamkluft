from email.utils import formataddr

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordResetView
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from . import throttle
from .emails import notify_admins_of_pending, send_tenant_mail, send_verification_mail
from .forms import (
    INVALID_INVITE,
    TOO_MANY_INVITE_ATTEMPTS,
    EmailChangeForm,
    EmailForm,
    ProfileNameForm,
    ProfilePasswordForm,
    RegistrationForm,
)
from .models import InviteCode, Membership, User
from .tokens import make_email_change_token, read_email_change_token, read_verification_token


def _check_invite(request, value):
    """Gültiger Einladungscode oder (None, Fehlertext). Falsche Codes zählen gegen Durchprobieren."""
    if not value:
        return None, ""
    checks = [("invite_ip", throttle.client_ip(request))]
    if throttle.wait_any(checks):
        return None, TOO_MANY_INVITE_ATTEMPTS
    invite = InviteCode.find_usable(request.tenant, value)
    if invite is None:
        throttle.hit(checks)
        return None, INVALID_INVITE
    return invite, ""


def register(request):
    tenant = request.tenant
    if request.user.is_authenticated:
        return redirect("home")

    code = (request.POST.get("invite_code") if request.method == "POST" else request.GET.get("code")) or ""
    invite, invite_error = _check_invite(request, code)
    if not tenant.registration_open and invite is None:
        # Ohne Selbstregistrierung geht es nur mit gültigem Einladungscode.
        context = {"code": code, "error": invite_error}
        return render(request, "accounts/registration_closed.html", context, status=403)

    form = RegistrationForm(
        request.POST or None,
        invite=invite,
        invite_error=invite_error,
        code_required=not tenant.registration_open,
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
            has_access = Membership.objects.filter(user=existing, tenant=tenant).exists()
            send_tenant_mail(request, "already_registered", [existing.email], {"user": existing, "has_access": has_access})
        else:
            with transaction.atomic():
                user = User.objects.create_user(
                    data["email"], data["password1"], first_name=data["first_name"], last_name=data["last_name"]
                )
                if form.invite:
                    Membership.objects.create(
                        user=user,
                        tenant=tenant,
                        invite_code=form.invite,
                        status=Membership.Status.ACTIVE,
                        decided_at=timezone.now(),
                    )
                else:
                    Membership.objects.create(user=user, tenant=tenant)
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
    user_id, email, tenant_id = payload
    if tenant_id != request.tenant.pk:
        raise Http404
    user = User.objects.filter(pk=user_id, email=email).first()
    if user is None:
        return render(request, "accounts/verify_failed.html", status=400)

    newly_verified = user.email_verified_at is None
    if newly_verified:
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email_verified_at"])

    membership = Membership.objects.filter(user=user, tenant=request.tenant).first()
    if newly_verified and membership and membership.status == Membership.Status.PENDING:
        notify_admins_of_pending(request, membership)
    return render(request, "accounts/verify_done.html", {"membership": membership})


class TenantPasswordResetView(PasswordResetView):
    """Passwort-Reset mit dem Mandanten als Absender. Das neue Passwort gilt für alle Mandanten des Kontos."""

    email_template_name = "emails/password_reset.txt"
    subject_template_name = "emails/password_reset_subject.txt"

    def form_valid(self, form):
        checks = [("mail_address", form.cleaned_data["email"].lower()), ("mail_ip", throttle.client_ip(self.request))]
        if not throttle.check_and_hit(checks):
            # Gleiche Antwort wie beim Versand, aber keine weitere Mail
            return redirect(self.get_success_url())
        self.from_email = formataddr((self.request.tenant.name, settings.DEFAULT_FROM_EMAIL))
        self.extra_email_context = {"tenant": self.request.tenant}
        return super().form_valid(form)


def resend_verification(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(email__iexact=form.cleaned_data["email"], email_verified_at__isnull=True).first()
        checks = [("mail_address", form.cleaned_data["email"]), ("mail_ip", throttle.client_ip(request))]
        allowed = throttle.check_and_hit(checks)
        if allowed and user and Membership.objects.filter(user=user, tenant=request.tenant).exists():
            send_verification_mail(request, user)
        # Gleiche Antwort in jedem Fall, damit sich nicht prüfen lässt, welche Adressen es gibt.
        request.session["registered_email"] = form.cleaned_data["email"]
        return redirect("register_done")
    return render(request, "accounts/resend_verification.html", {"form": form})


# --- Eigenes Profil ------------------------------------------------------------------

PROFILE_FORMS = {"name": ProfileNameForm, "email": EmailChangeForm, "password": ProfilePasswordForm}


@login_required
def profile(request):
    """Name, E-Mail-Adresse und Passwort ändern. Das Konto gilt für alle Shops der Installation."""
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
                token = make_email_change_token(user, new_email, request.tenant)
                url = request.build_absolute_uri(reverse("confirm_email_change", args=[token]))
                send_tenant_mail(request, "email_change", [new_email], {"user": user, "new_email": new_email, "confirm_url": url})
                messages.success(
                    request,
                    f"Wir haben einen Bestätigungslink an {new_email} geschickt. Erst nach dem Klick darauf gilt die neue Adresse.",
                )
            else:
                messages.error(request, "Gerade wurden zu viele E-Mails verschickt. Bitte versuche es später erneut.")
        else:
            form.save()
            update_session_auth_hash(request, user)  # angemeldet bleiben
            send_tenant_mail(request, "password_changed", [user.email], {"user": user})
            messages.success(request, "Dein Passwort wurde geändert.")
        return redirect("profile")

    memberships = Membership.objects.filter(user=user, status=Membership.Status.ACTIVE).select_related("tenant")
    return render(
        request,
        "accounts/profile.html",
        {"forms": forms, "other_shops": [m.tenant for m in memberships if m.tenant_id != request.tenant.pk]},
    )


def confirm_email_change(request, token):
    payload = read_email_change_token(token)
    if payload is None:
        return render(request, "accounts/email_change_failed.html", status=400)
    user_id, old_email, new_email, tenant_id = payload
    if tenant_id != request.tenant.pk:
        raise Http404
    user = User.objects.filter(pk=user_id).first()
    if user is None or user.email not in (old_email, new_email):
        return render(request, "accounts/email_change_failed.html", status=400)
    if user.email == old_email:
        if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
            return render(request, "accounts/email_change_failed.html", {"taken": True}, status=400)
        user.email = new_email
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email", "email_verified_at"])
        send_tenant_mail(request, "email_changed", [old_email], {"user": user, "new_email": new_email})
    return render(request, "accounts/email_change_done.html", {"new_email": new_email})
