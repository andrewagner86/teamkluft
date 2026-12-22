"""E-Mails im Namen des Shops.

Vorlagen liegen unter templates/emails/<name>_subject.txt und <name>.txt.
Links werden auf die Adresse der Anfrage gebaut.
"""

from email.utils import formataddr

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

from shop.models import ShopSettings

from .models import User
from .tokens import make_verification_token


def shop_from_email(shop=None):
    """Absender mit dem Namen des Shops, z. B. „TSV Musterstadt <shop@…>“."""
    return formataddr(((shop or ShopSettings.load()).name, settings.DEFAULT_FROM_EMAIL))


def send_shop_mail(request, template, recipients, context=None):
    shop = ShopSettings.load()
    ctx = {
        "shop": shop,
        "shop_url": request.build_absolute_uri("/"),
        "login_url": request.build_absolute_uri(reverse("login")),
        "password_reset_url": request.build_absolute_uri(reverse("password_reset")),
        **(context or {}),
    }
    subject = " ".join(render_to_string(f"emails/{template}_subject.txt", ctx).split())
    body = render_to_string(f"emails/{template}.txt", ctx)
    send_mail(subject, body, shop_from_email(shop), list(recipients))


def send_verification_mail(request, user):
    token = make_verification_token(user)
    url = request.build_absolute_uri(reverse("verify_email", args=[token]))
    send_shop_mail(request, "verify_email", [user.email], {"user": user, "verify_url": url})


def admin_recipients():
    emails = list(
        User.objects.filter(role=User.Role.ADMIN, status=User.Status.ACTIVE, is_active=True).values_list("email", flat=True)
    )
    if not emails:
        contact = ShopSettings.load().contact_email
        emails = [contact] if contact else []
    return emails


def notify_admins_of_pending(request, user):
    recipients = admin_recipients()
    if recipients:
        url = request.build_absolute_uri(reverse("backoffice:members") + "?status=pending")
        send_shop_mail(request, "admin_pending", recipients, {"pending_user": user, "review_url": url})
