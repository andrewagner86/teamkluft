"""Begrenzung von Versuchen gegen Passwort-Ausprobieren und Mail-Spam.

Gezählt wird in der Datenbank (ThrottleEvent), damit alle Gunicorn-Worker und
Container denselben Stand sehen. Jede Grenze ist (Anzahl, Zeitfenster).
"""

import ipaddress
import math
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import ThrottleEvent

LIMITS = {
    # Anmeldung: Konto + Anschluss streng, Konto insgesamt (verteilte Angriffe) und Anschluss insgesamt lockerer
    "login_account_ip": (5, timedelta(minutes=15)),
    "login_account": (20, timedelta(hours=1)),
    "login_ip": (30, timedelta(minutes=15)),
    # Mails, die jemand für eine fremde Adresse auslösen könnte
    "mail_address": (3, timedelta(hours=1)),
    "mail_ip": (10, timedelta(hours=1)),
    "register_ip": (10, timedelta(hours=1)),
    # Falsche Einladungscodes (gegen Durchprobieren)
    "invite_ip": (10, timedelta(hours=1)),
    # Falsche Einrichtungscodes (erstes Admin-Konto)
    "setup_ip": (10, timedelta(hours=1)),
}
RETENTION = timedelta(days=1)


def client_ip(request):
    """IP des Besuchers. Hinter SHOP_TRUSTED_PROXIES Reverse-Proxys aus X-Forwarded-For.

    IPv6-Adressen werden auf ihr /64-Netz gekürzt, weil ein Anschluss meist ein ganzes Netz hat.
    """
    address = request.META.get("REMOTE_ADDR", "")
    proxies = settings.TRUSTED_PROXIES
    if proxies:
        forwarded = [part.strip() for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if part.strip()]
        if len(forwarded) >= proxies:
            address = forwarded[-proxies]
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address[:100] or "unbekannt"
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def wait_seconds(scope, key):
    """0, wenn erlaubt, sonst Sekunden bis zum nächsten erlaubten Versuch."""
    limit, window = LIMITS[scope]
    now = timezone.now()
    recent = list(
        ThrottleEvent.objects.filter(scope=scope, key=key, created_at__gte=now - window)
        .order_by("-created_at")
        .values_list("created_at", flat=True)[:limit]
    )
    if len(recent) < limit:
        return 0
    return max(1, math.ceil((recent[-1] + window - now).total_seconds()))


def wait_any(checks):
    """checks: [(scope, key), …] – längste Wartezeit oder 0."""
    return max((wait_seconds(scope, key) for scope, key in checks), default=0)


def hit(checks):
    now = timezone.now()
    ThrottleEvent.objects.bulk_create([ThrottleEvent(scope=scope, key=key[:255]) for scope, key in checks])
    ThrottleEvent.objects.filter(created_at__lt=now - RETENTION).delete()


def clear(checks):
    for scope, key in checks:
        ThrottleEvent.objects.filter(scope=scope, key=key).delete()


def check_and_hit(checks):
    """Für Mailversand: zählt den Versuch und sagt, ob er erlaubt ist."""
    allowed = not wait_any(checks)
    hit(checks)
    return allowed


def minutes_text(seconds):
    minutes = max(1, math.ceil(seconds / 60))
    return "einer Minute" if minutes == 1 else f"{minutes} Minuten"
