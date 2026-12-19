"""E-Mails im Namen eines Mandanten.

Vorlagen liegen unter templates/emails/<name>_subject.txt und <name>.txt.
Links werden immer auf die Subdomain des Mandanten gebaut.
"""

from email.utils import formataddr

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

from .models import Membership
from .tokens import make_verification_token


def send_tenant_mail(request, template, recipients, context=None):
    tenant = request.tenant
    ctx = {
        "tenant": tenant,
        "shop_url": request.build_absolute_uri("/"),
        "login_url": request.build_absolute_uri(reverse("login")),
        "password_reset_url": request.build_absolute_uri(reverse("password_reset")),
        **(context or {}),
    }
    subject = " ".join(render_to_string(f"emails/{template}_subject.txt", ctx).split())
    body = render_to_string(f"emails/{template}.txt", ctx)
    from_email = formataddr((tenant.name, settings.DEFAULT_FROM_EMAIL))
    send_mail(subject, body, from_email, list(recipients))


def send_verification_mail(request, user):
    token = make_verification_token(user, request.tenant)
    url = request.build_absolute_uri(reverse("verify_email", args=[token]))
    send_tenant_mail(request, "verify_email", [user.email], {"user": user, "verify_url": url})


def tenant_admin_recipients(tenant):
    emails = list(
        Membership.objects.filter(
            tenant=tenant, role=Membership.Role.ADMIN, status=Membership.Status.ACTIVE
        ).values_list("user__email", flat=True)
    )
    if not emails and tenant.contact_email:
        emails = [tenant.contact_email]
    return emails


def notify_admins_of_pending(request, membership):
    recipients = tenant_admin_recipients(request.tenant)
    if recipients:
        url = request.build_absolute_uri(reverse("backoffice:members") + "?status=pending")
        send_tenant_mail(request, "admin_pending", recipients, {"membership": membership, "review_url": url})
