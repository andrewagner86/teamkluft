from email.utils import formataddr

from django.conf import settings
from django.contrib.auth.views import PasswordResetView
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from .emails import notify_admins_of_pending, send_tenant_mail, send_verification_mail
from .forms import EmailForm, RegistrationForm
from .models import Membership, User
from .tokens import read_verification_token


def register(request):
    tenant = request.tenant
    if not tenant.registration_open:
        return render(request, "accounts/registration_closed.html", status=403)
    if request.user.is_authenticated:
        return redirect("home")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        existing = User.objects.filter(email__iexact=data["email"]).first()
        if existing:
            # Nicht verraten, dass die Adresse schon registriert ist: gleiche Antwort,
            # aber eine Hinweis-Mail an den Inhaber der Adresse.
            has_access = Membership.objects.filter(user=existing, tenant=tenant).exists()
            send_tenant_mail(request, "already_registered", [existing.email], {"user": existing, "has_access": has_access})
        else:
            with transaction.atomic():
                user = User.objects.create_user(
                    data["email"], data["password1"], first_name=data["first_name"], last_name=data["last_name"]
                )
                Membership.objects.create(user=user, tenant=tenant, team=data["team"], note=data["note"])
            send_verification_mail(request, user)
        request.session["registered_email"] = data["email"]
        return redirect("register_done")

    return render(request, "accounts/register.html", {"form": form})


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
        self.from_email = formataddr((self.request.tenant.name, settings.DEFAULT_FROM_EMAIL))
        self.extra_email_context = {"tenant": self.request.tenant}
        return super().form_valid(form)


def resend_verification(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(email__iexact=form.cleaned_data["email"], email_verified_at__isnull=True).first()
        if user and Membership.objects.filter(user=user, tenant=request.tenant).exists():
            send_verification_mail(request, user)
        # Gleiche Antwort in jedem Fall, damit sich nicht prüfen lässt, welche Adressen es gibt.
        request.session["registered_email"] = form.cleaned_data["email"]
        return redirect("register_done")
    return render(request, "accounts/resend_verification.html", {"form": form})
