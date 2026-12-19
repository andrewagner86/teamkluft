from django.db import models

from tenants.models import TenantAwareModel


class Supplier(TenantAwareModel):
    """Lieferant eines Mandanten. Aktuell einer pro Mandant, später mehrere möglich."""

    name = models.CharField("Name", max_length=200)
    contact_person = models.CharField("Ansprechpartner", max_length=200, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    phone = models.CharField("Telefon", max_length=50, blank=True)
    customer_number = models.CharField("Kundennummer des Vereins", max_length=100, blank=True)

    class Meta(TenantAwareModel.Meta):
        verbose_name = "Lieferant"
        verbose_name_plural = "Lieferanten"
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name"], name="unique_supplier_name_per_tenant")]

    def __str__(self):
        return self.name
