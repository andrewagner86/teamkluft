"""Signierte Links zur Bestätigung der E-Mail-Adresse.

Der Token enthält Konto, E-Mail-Adresse und Mandant. Ändert sich die
Adresse, wird ein alter Link ungültig. Gültigkeit: 3 Tage.
"""

from django.core import signing

SALT = "accounts.email-verification"
MAX_AGE = 3 * 24 * 60 * 60


def make_verification_token(user, tenant):
    return signing.dumps({"u": user.pk, "e": user.email, "t": tenant.pk}, salt=SALT)


def read_verification_token(token):
    """Gibt (user_id, email, tenant_id) zurück oder None bei ungültigem/abgelaufenem Token."""
    try:
        data = signing.loads(token, salt=SALT, max_age=MAX_AGE)
        return data["u"], data["e"], data["t"]
    except (signing.BadSignature, KeyError, TypeError):
        return None


EMAIL_CHANGE_SALT = "accounts.email-change"


def make_email_change_token(user, new_email, tenant):
    """Link an die neue Adresse. Wird ungültig, sobald sich die alte Adresse geändert hat."""
    return signing.dumps({"u": user.pk, "o": user.email, "n": new_email, "t": tenant.pk}, salt=EMAIL_CHANGE_SALT)


def read_email_change_token(token):
    """Gibt (user_id, alte Adresse, neue Adresse, tenant_id) zurück oder None."""
    try:
        data = signing.loads(token, salt=EMAIL_CHANGE_SALT, max_age=MAX_AGE)
        return data["u"], data["o"], data["n"], data["t"]
    except (signing.BadSignature, KeyError, TypeError):
        return None
