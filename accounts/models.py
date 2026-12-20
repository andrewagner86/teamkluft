import secrets

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra):
        if not email:
            raise ValueError("Eine E-Mail-Adresse ist erforderlich.")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra["is_staff"] = True
        extra["is_superuser"] = True
        extra.setdefault("email_verified_at", timezone.now())
        return self._create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """Ein Konto pro Person, für die ganze Installation.

    Wofür das Konto gilt, regeln die Mandanten-Zugänge (Membership).
    `is_staff` kennzeichnet Systemadmins, nicht Mandanten-Admins.
    """

    email = models.EmailField("E-Mail", unique=True)
    first_name = models.CharField("Vorname", max_length=150, blank=True)
    last_name = models.CharField("Nachname", max_length=150, blank=True)
    is_active = models.BooleanField("aktiv", default=True)
    is_staff = models.BooleanField("Systemadmin", default=False)
    email_verified_at = models.DateTimeField("E-Mail bestätigt am", null=True, blank=True)
    date_joined = models.DateTimeField("registriert am", default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = "Konto"
        verbose_name_plural = "Konten"
        ordering = ["email"]

    def __str__(self):
        return self.get_full_name() or self.email

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name or self.email

    def clean(self):
        super().clean()
        self.email = self.__class__.objects.normalize_email(self.email).lower()

    @property
    def email_verified(self):
        return self.email_verified_at is not None


class Membership(models.Model):
    """Zugang eines Kontos zu einem Mandanten, mit Rolle und Status pro Mandant."""

    class Role(models.TextChoices):
        CUSTOMER = "customer", "Besteller"
        ADMIN = "admin", "Mandanten-Admin"

    class Status(models.TextChoices):
        PENDING = "pending", "wartet auf Freischaltung"
        ACTIVE = "active", "aktiv"
        REJECTED = "rejected", "abgelehnt"
        BLOCKED = "blocked", "gesperrt"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships", verbose_name="Konto"
    )
    tenant = models.ForeignKey(
        "tenants.Tenant", on_delete=models.CASCADE, related_name="memberships", verbose_name="Mandant"
    )
    role = models.CharField("Rolle", max_length=20, choices=Role.choices, default=Role.CUSTOMER)
    status = models.CharField("Status", max_length=20, choices=Status.choices, default=Status.PENDING)
    invite_code = models.ForeignKey(
        "InviteCode",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="memberships",
        verbose_name="registriert mit Einladungscode",
    )
    created_at = models.DateTimeField("angelegt am", auto_now_add=True)
    decided_at = models.DateTimeField("entschieden am", null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="entschieden von",
    )

    class Meta:
        verbose_name = "Mandanten-Zugang"
        verbose_name_plural = "Mandanten-Zugänge"
        constraints = [models.UniqueConstraint(fields=["user", "tenant"], name="unique_membership_per_tenant")]
        ordering = ["tenant", "user"]

    def __str__(self):
        return f"{self.user} @ {self.tenant} ({self.get_status_display()})"

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    @property
    def is_tenant_admin(self):
        return self.is_active and self.role == self.Role.ADMIN

    # --- Statuswechsel -----------------------------------------------------
    # Erlaubte Übergänge: Aktion -> (erlaubte Ausgangsstatus, Zielstatus)
    TRANSITIONS = {
        "approve": ({Status.PENDING, Status.REJECTED}, Status.ACTIVE),
        "reject": ({Status.PENDING}, Status.REJECTED),
        "block": ({Status.ACTIVE}, Status.BLOCKED),
        "unblock": ({Status.BLOCKED}, Status.ACTIVE),
    }

    def can(self, action):
        allowed_from, _ = self.TRANSITIONS[action]
        return self.status in allowed_from

    def transition(self, action, by):
        allowed_from, target = self.TRANSITIONS[action]
        if self.status not in allowed_from:
            raise ValueError(f"Aktion {action!r} ist im Status {self.status!r} nicht möglich.")
        self.status = target
        self.decided_at = timezone.now()
        self.decided_by = by
        self.save(update_fields=["status", "decided_at", "decided_by"])


# Ohne leicht verwechselbare Zeichen (0/O, 1/I/L), damit Codes sich gut abtippen lassen.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_invite_code():
    part = lambda: "".join(secrets.choice(CODE_ALPHABET) for _ in range(4))  # noqa: E731
    return f"{part()}-{part()}"


def normalize_invite_code(value):
    return "".join((value or "").split()).upper()


class InviteCodeQuerySet(models.QuerySet):
    def usable(self):
        today = timezone.localdate()
        return self.filter(is_active=True).filter(models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=today))


class InviteCode(models.Model):
    """Code für die Registrierung: wer ihn angibt, ist sofort freigeschaltet. Mehrfach nutzbar."""

    tenant = models.ForeignKey(
        "tenants.Tenant", on_delete=models.CASCADE, related_name="invite_codes", verbose_name="Mandant"
    )
    code = models.CharField(
        "Code",
        max_length=40,
        help_text="Groß- und Kleinschreibung sowie Leerzeichen spielen bei der Eingabe keine Rolle.",
    )
    label = models.CharField(
        "Bezeichnung", max_length=200, blank=True, help_text="Nur für die Verwaltung, z. B. „Elternabend U13“."
    )
    valid_until = models.DateField(
        "gültig bis", null=True, blank=True, help_text="Einschließlich dieses Tages. Leer lassen für unbegrenzt."
    )
    is_active = models.BooleanField("aktiv", default=True, help_text="Ausschalten sperrt den Code sofort.")
    created_at = models.DateTimeField("angelegt am", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="angelegt von",
    )

    objects = InviteCodeQuerySet.as_manager()

    class Meta:
        verbose_name = "Einladungscode"
        verbose_name_plural = "Einladungscodes"
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="unique_invite_code_per_tenant")]
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        self.code = normalize_invite_code(self.code)
        super().save(*args, **kwargs)

    @property
    def is_expired(self):
        return self.valid_until is not None and self.valid_until < timezone.localdate()

    @property
    def is_usable(self):
        return self.is_active and not self.is_expired

    @property
    def state(self):
        if not self.is_active:
            return "deaktiviert"
        return "abgelaufen" if self.is_expired else "gültig"

    @classmethod
    def find_usable(cls, tenant, value):
        code = normalize_invite_code(value)
        if not code or tenant is None:
            return None
        return cls.objects.usable().filter(tenant=tenant, code=code).first()


class ThrottleEvent(models.Model):
    """Ein gezählter Versuch (fehlgeschlagene Anmeldung, Mailversand …) für die Begrenzung in accounts.throttle."""

    scope = models.CharField(max_length=50)
    key = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Fehlversuch"
        verbose_name_plural = "Fehlversuche (Sperren)"
        indexes = [models.Index(fields=["scope", "key", "created_at"], name="throttle_lookup")]

    def __str__(self):
        return f"{self.scope}:{self.key}"
