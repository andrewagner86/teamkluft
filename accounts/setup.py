"""Einrichtung eines neuen Shops: das erste Admin-Konto über /setup/ mit Einrichtungscode.

Solange es keinen freigeschalteten Admin gibt, leiten Startseite, Anmeldung und Registrierung
auf /setup/ um. Dort legt an, wer den Einrichtungscode kennt. Der Code steht beim Start des
Containers im Log (Befehl setup_code). Er ist aus dem SECRET_KEY abgeleitet, damit alle Worker
denselben kennen, ohne dass er gespeichert werden muss, und gilt nur, solange kein Admin existiert.
"""

import functools
import hashlib
import hmac

from django.conf import settings
from django.shortcuts import redirect

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # ohne 0/O und 1/I, gut abzutippen
LENGTH = 12


def code():
    """Einrichtungscode dieser Installation, z. B. „K7QM-2HXP-9TAD“."""
    digest = hmac.new(settings.SECRET_KEY.encode(), b"teamkluft-setup-code", hashlib.sha256).digest()
    chars = "".join(ALPHABET[byte % len(ALPHABET)] for byte in digest[:LENGTH])
    return "-".join(chars[i:i + 4] for i in range(0, LENGTH, 4))


def normalize(value):
    return "".join(ch for ch in str(value).upper() if ch.isalnum())


def check(value):
    return hmac.compare_digest(normalize(value), normalize(code()))


def needs_setup():
    """Gibt es noch keinen freigeschalteten Admin?"""
    from .models import User

    return not User.objects.filter(role=User.Role.ADMIN, status=User.Status.ACTIVE, is_active=True).exists()


def redirect_to_setup(view):
    """Für Einstiegsseiten: ohne Admin geht es zuerst zur Einrichtung."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if needs_setup():
            return redirect("setup")
        return view(request, *args, **kwargs)

    return wrapper
