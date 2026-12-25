"""Gemeinsame Ausgangslage für Tests rund um Bestellungen."""

import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import timezone
from io import BytesIO

from PIL import Image, ImageFont

from accounts.models import User
from catalog.models import (
    Attribute,
    AttributeValue,
    Color,
    ColorShade,
    Finishing,
    Font,
    PersonalizationField,
    Product,
    ProductImage,
    Supplier,
)
from catalog.services import sync_variants
from designer import services as design_services
from shop.models import ShopSettings

from orders.models import Order, OrderRound

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class OrderTestCase(TestCase):
    """Verein A mit offener Sammelbestellung und einer Jacke in Rot/Blau (Blau +2 €) mit Namensfeld (+5 €)."""

    @classmethod
    def setUpTestData(cls):
        ShopSettings(name="Verein A").save()
        active = {"email_verified_at": timezone.now(), "status": User.Status.ACTIVE}
        cls.user = User.objects.create_user("kunde@example.org", PASSWORD, first_name="Karl", **active)
        cls.other_user = User.objects.create_user("andere@example.org", PASSWORD, **active)
        cls.admin = User.objects.create_user("admin@example.org", PASSWORD, role=User.Role.ADMIN, **active)

        now = timezone.now()
        supplier = Supplier.objects.create(name="Sport GmbH")
        cls.product = Product.objects.create(
            name="Jacke", supplier=supplier, base_price=Decimal("40.00"), supplier_sku="J-1"
        )
        cls.color = Attribute.objects.create(product=cls.product, name="Farbe")
        cls.red = AttributeValue.objects.create(attribute=cls.color, value="Rot")
        cls.blue = AttributeValue.objects.create(attribute=cls.color, value="Blau", surcharge=Decimal("2.00"))
        sync_variants(cls.product)
        cls.font = Font(name="Schrift")
        cls.font.file.save("schrift.ttf", ContentFile(ImageFont.load_default(20).font_bytes), save=False)
        cls.font.save()
        cls.shirt = Product.objects.create(name="Shirt", supplier=supplier, base_price=Decimal("15.00"))
        sync_variants(cls.shirt)
        cls.order_round = OrderRound.objects.create(
            name="Frühjahr", starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=7),
            status=OrderRound.Status.OPEN,
        )
        cls.field = PersonalizationField.objects.create(
            product=cls.product, label="Name", surcharge=Decimal("5.00"), max_length=10,
        )
        # Palette: Werte je Veredelung; der Artikel selbst hat zunächst keine, dann gilt die erste
        cls.print = Finishing.objects.create(name="Druck", sort_order=0)
        cls.white = Color.objects.create(name="Weiß", hex="#ffffff")
        cls.yellow = Color.objects.create(name="Gelb", hex="#ffff00", sort_order=1)
        ColorShade.objects.create(color=cls.white, finishing=cls.print)
        ColorShade.objects.create(color=cls.yellow, finishing=cls.print, cmyk="0/0/100/0", code="Madeira 1023")
        # Schrift und Farbe des Namens stehen im Designer: rote Jacke weiß, blaue Jacke gelb beschriftet
        for value, color in ((cls.red, cls.white), (cls.blue, cls.yellow)):
            buffer = BytesIO()
            Image.new("RGB", (400, 400), "#888888").save(buffer, "PNG")
            image = ProductImage(product=cls.product)
            image.image.save("jacke.png", ContentFile(buffer.getvalue()), save=False)
            image.save()
            image.restrict_to.set([value])
            design_services.add_personalization_layer(image, cls.field, cls.font, (20, 20, 60, 10), palette_color=color)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.user)

    def get(self, path):
        return self.client.get(path)

    def post(self, path, data=None):
        return self.client.post(path, data or {})

    def add(self, value=None, name="", quantity=1, product=None):
        product = product or self.product
        data = {"quantity": quantity}
        if product == self.product:
            data[f"attr_{self.color.pk}"] = (value or self.red).pk
            data[f"pers_{self.field.pk}"] = name
        return self.post(f"/cart/add/{product.pk}/", data)

    def order(self, user=None):
        """Die zuletzt angelegte Bestellung (oder der Warenkorb) des Kontos in der Runde."""
        return Order.objects.filter(order_round=self.order_round, user=user or self.user).latest("pk")

    def set_deadline_passed(self):
        OrderRound.objects.filter(pk=self.order_round.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
