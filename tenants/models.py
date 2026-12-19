from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from .context import NoTenantError, get_current_tenant

# Subdomains, die nie als Mandant vergeben werden dürfen.
RESERVED_SLUGS = {"admin", "www", "mail", "api", "static", "media"}

slug_validator = RegexValidator(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$",
    "Nur Kleinbuchstaben, Ziffern und Bindestriche; nicht mit Bindestrich beginnen oder enden.",
)


def validate_not_reserved(value):
    if value in RESERVED_SLUGS:
        raise ValidationError("Diese Subdomain ist reserviert.")


class Tenant(models.Model):
    """Ein Verein, eine Abteilung oder ein Projekt mit eigenem Shop."""

    name = models.CharField("Name", max_length=200)
    slug = models.CharField(
        "Subdomain",
        max_length=63,
        unique=True,
        validators=[slug_validator, validate_not_reserved],
        help_text="Der Shop ist unter <subdomain>.<Basisdomain> erreichbar.",
    )
    is_active = models.BooleanField("aktiv", default=True)
    contact_email = models.EmailField(
        "Kontakt-E-Mail", blank=True, help_text="Erhält Hinweise auf neue Registrierungen, solange es keinen Mandanten-Admin gibt."
    )
    registration_open = models.BooleanField(
        "Selbstregistrierung erlaubt",
        default=True,
        help_text="Wenn aus, können nur bestehende Konten berechtigt werden.",
    )
    privacy_policy = models.TextField("Datenschutzerklärung", blank=True)
    imprint = models.TextField("Impressum", blank=True)
    created_at = models.DateTimeField("angelegt am", auto_now_add=True)

    class Meta:
        verbose_name = "Mandant"
        verbose_name_plural = "Mandanten"
        ordering = ["name"]

    def __str__(self):
        return self.name


class TenantManager(models.Manager):
    """Liefert nur Datensätze des aktiven Mandanten.

    Ohne aktiven Mandanten wird ein Fehler ausgelöst statt still alle
    Datensätze zu liefern. Mandantenübergreifend (nur Systemadmin, Befehle)
    geht es über `all_objects`.
    """

    def get_queryset(self):
        tenant = get_current_tenant()
        if tenant is None:
            raise NoTenantError(f"{self.model.__name__}.objects braucht einen aktiven Mandanten.")
        return super().get_queryset().filter(tenant=tenant)


class TenantAwareModel(models.Model):
    """Basisklasse für alle fachlichen Daten, die einem Mandanten gehören.

    - `objects` ist auf den aktiven Mandanten gefiltert.
    - `all_objects` ist ungefiltert und Standard-Manager für Django intern
      (Admin, Beziehungen). In Shop-Code immer `objects` verwenden.
    - Beim Speichern wird der aktive Mandant automatisch gesetzt.

    Unterklassen mit eigener Meta-Klasse müssen von TenantAwareModel.Meta erben.
    """

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, verbose_name="Mandant", editable=False)

    all_objects = models.Manager()
    objects = TenantManager()

    class Meta:
        abstract = True
        default_manager_name = "all_objects"

    def save(self, *args, **kwargs):
        current = get_current_tenant()
        if self.tenant_id is None:
            if current is None:
                raise NoTenantError(f"{type(self).__name__} kann ohne Mandant nicht gespeichert werden.")
            self.tenant = current
        elif current is not None and self.tenant_id != current.pk:
            raise NoTenantError(f"{type(self).__name__} gehört zu einem anderen Mandanten.")
        super().save(*args, **kwargs)
