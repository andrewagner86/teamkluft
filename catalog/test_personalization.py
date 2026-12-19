"""Tests der Personalisierungsregeln.

Die Fälle in NormalizeTests/CleanTextTests beschreiben auch das Verhalten von
static/js/personalization.js, das dieselben Regeln umsetzen muss.
"""

import io
import shutil
import tempfile
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image, ImageFont

from accounts.models import Membership, User
from tenants.context import tenant_context
from tenants.models import Tenant

from .models import Font, PersonalizationColor, PersonalizationField, Product, ProductImage, Supplier
from .personalization import clean_text, fit_font_size, normalize, render_preview

TextCase = PersonalizationField.TextCase
AllowedChars = PersonalizationField.AllowedChars
MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")
PASSWORD = "ein-sicheres-passwort"


def test_font_bytes():
    """Echte TrueType-Schrift (Aileron), die Pillow eingebettet mitbringt."""
    return ImageFont.load_default(20).font_bytes


def png_bytes(size=(400, 400), color="white"):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


class NormalizeTests(SimpleTestCase):
    def test_whitespace_collapsed(self):
        self.assertEqual(normalize("  Anna   Lena ", TextCase.AS_TYPED), "Anna Lena")

    def test_upper_with_umlauts_and_sharp_s(self):
        self.assertEqual(normalize("Jörg Weiß", TextCase.UPPER), "JÖRG WEISS")

    def test_lower(self):
        self.assertEqual(normalize("MÜLLER", TextCase.LOWER), "müller")

    def test_title_handles_hyphen_and_spaces(self):
        self.assertEqual(normalize("anna-LENA müller", TextCase.TITLE), "Anna-Lena Müller")

    def test_empty(self):
        self.assertEqual(normalize(None, TextCase.UPPER), "")


class CleanTextTests(SimpleTestCase):
    def field(self, **kwargs):
        defaults = {"label": "Name", "required": False, "max_length": 10, "allowed_chars": AllowedChars.LETTERS,
                    "text_case": TextCase.UPPER}
        defaults.update(kwargs)
        return PersonalizationField(**defaults)

    def test_valid_text_is_normalized(self):
        self.assertEqual(clean_text(self.field(max_length=15), " o'neil-smith "), "O'NEIL-SMITH")

    def test_optional_empty(self):
        self.assertEqual(clean_text(self.field(), "   "), "")

    def test_required_empty(self):
        with self.assertRaisesMessage(ValidationError, "ausfüllen"):
            clean_text(self.field(required=True), "")

    def test_digits_not_allowed_for_letters(self):
        with self.assertRaisesMessage(ValidationError, "Nicht erlaubte Zeichen: 1 7"):
            clean_text(self.field(), "Tim17")

    def test_letters_digits(self):
        self.assertEqual(clean_text(self.field(allowed_chars=AllowedChars.LETTERS_DIGITS), "Tim 17"), "TIM 17")

    def test_digits_only(self):
        self.assertEqual(clean_text(self.field(allowed_chars=AllowedChars.DIGITS), "07"), "07")
        with self.assertRaises(ValidationError):
            clean_text(self.field(allowed_chars=AllowedChars.DIGITS), "7a")

    def test_special_characters_rejected(self):
        with self.assertRaisesMessage(ValidationError, "Nicht erlaubte Zeichen: !"):
            clean_text(self.field(), "Hallo!")

    def test_length_checked_after_normalization(self):
        # „ß“ wird zu „SS“: 10 Zeichen eingegeben, 11 nach der Umwandlung
        with self.assertRaisesMessage(ValidationError, "Höchstens 10 Zeichen (aktuell 11)"):
            clean_text(self.field(), "Großmannxy")


class FitFontSizeTests(SimpleTestCase):
    def test_short_text_uses_area_height(self):
        size, readable = fit_font_size(0.5, area_width=1000, area_height=100)
        self.assertAlmostEqual(size, 80)
        self.assertTrue(readable)

    def test_height_limits_when_text_fits(self):
        # Breite würde 1000 * 0.95 / 10 = 95 px erlauben, die Höhe begrenzt auf 80 px
        size, _ = fit_font_size(10, area_width=1000, area_height=100)
        self.assertAlmostEqual(size, 80)

    def test_long_text_is_scaled_to_width(self):
        size, readable = fit_font_size(20, area_width=1000, area_height=100)
        self.assertAlmostEqual(size, 47.5)
        self.assertTrue(readable)

    def test_very_long_text_not_readable(self):
        size, readable = fit_font_size(30, area_width=1000, area_height=100)
        self.assertAlmostEqual(size, 1000 * 0.95 / 30)
        self.assertFalse(readable)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class RenderAndShopTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.user = User.objects.create_user("kunde@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(user=cls.user, tenant=cls.tenant, status=Membership.Status.ACTIVE)
        with tenant_context(cls.tenant):
            supplier = Supplier.objects.create(name="Sport GmbH")
            cls.product = Product.objects.create(name="Jacke", supplier=supplier, base_price=Decimal("40"))
            cls.font = Font(name="Vereinsschrift")
            cls.font.file.save("vereinsschrift.ttf", ContentFile(test_font_bytes()), save=False)
            cls.font.save()
        cls.field = PersonalizationField.objects.create(
            product=cls.product, font=cls.font, surcharge=Decimal("5.00"),
            area_x=10, area_y=20, area_width=80, area_height=20,
        )
        PersonalizationColor.objects.create(field=cls.field, name="Weiß", hex="#ffffff")
        PersonalizationColor.objects.create(field=cls.field, name="Schwarz", hex="#000000", sort_order=1)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def get(self, path):
        return self.client.get(path, headers={"host": f"verein-a.{settings.BASE_DOMAIN}"})

    def test_render_on_image_draws_text_inside_area(self):
        base = io.BytesIO(png_bytes((400, 400), "white"))
        png = render_preview(self.field, "MUSTERMANN", "#000000", base)
        image = Image.open(io.BytesIO(png)).convert("RGB")
        self.assertEqual(image.size, (400, 400))
        # Text liegt im Bereich (x 40–360, y 80–160), darüber bleibt alles weiß
        dark_inside = [p for p in image.crop((40, 80, 360, 160)).getdata() if p != (255, 255, 255)]
        dark_outside = [p for p in image.crop((0, 0, 400, 75)).getdata() if p != (255, 255, 255)]
        self.assertTrue(dark_inside)
        self.assertFalse(dark_outside)

    def test_render_neutral_without_image(self):
        png = render_preview(self.field, "TIM", "#ffffff", None)
        self.assertEqual(Image.open(io.BytesIO(png)).size, (800, 200))

    def test_render_empty_text(self):
        png = render_preview(self.field, "", "#ffffff", None)
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_product_page_contains_personalization(self):
        image = ProductImage(product=self.product, shows_personalization=True)
        image.image.save("ruecken.png", ContentFile(png_bytes()), save=True)
        self.client.force_login(self.user)
        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, "data-personalization")
        field = response.context["data"]["personalization"][0]
        self.assertEqual(field["case"], "upper")
        self.assertEqual(field["surcharge"], "5.00")
        self.assertEqual(field["area"], (10.0, 20.0, 80.0, 20.0))
        self.assertEqual([c["hex"] for c in field["colors"]], ["#ffffff", "#000000"])
        self.assertTrue(response.context["data"]["images"][0]["preview"])

    def test_font_served_with_font_content_type(self):
        self.client.force_login(self.user)
        response = self.get(self.font.file.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "font/ttf")
