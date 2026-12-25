"""Gemeinsame Hilfen für Tests."""

from django.utils import timezone

from accounts.models import User


def create_admin(email="vorstand@example.org"):
    """Ein aktives Admin-Konto: Ohne Admin leitet der Shop auf die Einrichtungsseite um."""
    return User.objects.create_user(
        email, "admin-passwort-1", email_verified_at=timezone.now(), role=User.Role.ADMIN, status=User.Status.ACTIVE
    )
