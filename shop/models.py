from django.db import models


class ShopSettings(models.Model):
    """Grundeinstellungen des Shops. Es gibt genau einen Datensatz (pk=1), gepflegt unter /manage/settings/."""

    name = models.CharField("Name des Shops", max_length=200, default="Vereinsshop", help_text="z. B. „TSV Musterstadt“")
    contact_email = models.EmailField(
        "Kontakt-E-Mail",
        blank=True,
        help_text="Erhält Hinweise auf neue Registrierungen, solange es keinen Admin gibt, und wird Besuchern genannt.",
    )
    registration_open = models.BooleanField(
        "Selbstregistrierung erlaubt",
        default=True,
        help_text="Wenn aus, ist die Registrierung nur mit Einladungscode möglich.",
    )
    privacy_policy = models.TextField("Datenschutzerklärung", blank=True)
    imprint = models.TextField("Impressum", blank=True)

    class Meta:
        verbose_name = "Shop-Einstellungen"
        verbose_name_plural = "Shop-Einstellungen"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        settings, _ = cls.objects.get_or_create(pk=1)
        return settings
