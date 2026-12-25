"""Tests der Personalisierungsregeln.

Die Fälle in NormalizeTests/CleanTextTests beschreiben auch das Verhalten von
static/js/personalization.js, das dieselben Regeln umsetzen muss.
"""

import io
import shutil
import tempfile
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image, ImageFont

from accounts.models import User

from designer import services as design_services

from catalog.models import Color, Font, PersonalizationField, Product, ProductImage, Supplier
from catalog.personalization import allowed_description, clean_extra_chars, clean_text, missing_glyphs, normalize

TextCase = PersonalizationField.TextCase
AllowedChars = PersonalizationField.AllowedChars
MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")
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

    def test_title_after_brackets_but_not_after_apostrophe_or_digit(self):
        self.assertEqual(normalize("(anna) o'neil #7 3d", TextCase.TITLE), "(Anna) O'neil #7 3d")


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
        with self.assertRaisesMessage(ValidationError, "Nicht erlaubte Zeichen: 1 7. Erlaubt: Buchstaben"):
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

    def test_default_extra_chars(self):
        self.assertEqual(PersonalizationField().extra_chars, "-.'")

    def test_extra_chars_allowed(self):
        field = self.field(allowed_chars=AllowedChars.LETTERS_DIGITS, extra_chars="|#()", max_length=20)
        self.assertEqual(clean_text(field, "Tim | #7 (Kapitän)"), "TIM | #7 (KAPITÄN)")
        with self.assertRaisesMessage(ValidationError, "Nicht erlaubte Zeichen: -"):
            clean_text(field, "Anna-Lena")

    def test_extra_chars_with_digits_only(self):
        field = self.field(allowed_chars=AllowedChars.DIGITS, extra_chars="#")
        self.assertEqual(clean_text(field, "#7"), "#7")
        with self.assertRaisesMessage(ValidationError, "Nicht erlaubte Zeichen: ( )"):
            clean_text(field, "(7)")

    def test_length_checked_after_normalization(self):
        # „ß“ wird zu „SS“: 10 Zeichen eingegeben, 11 nach der Umwandlung
        with self.assertRaisesMessage(ValidationError, "Höchstens 10 Zeichen (aktuell 11)"):
            clean_text(self.field(), "Großmannxy")


class AllowedCharsTests(SimpleTestCase):
    def test_clean_extra_chars_removes_spaces_and_duplicates(self):
        self.assertEqual(clean_extra_chars(" | # ( ) || "), "|#()")
        self.assertEqual(clean_extra_chars(None), "")

    def test_clean_extra_chars_rejects_control_characters(self):
        with self.assertRaisesMessage(ValidationError, "sichtbare Zeichen"):
            clean_extra_chars("#\u200b")

    def test_description(self):
        field = PersonalizationField(allowed_chars=AllowedChars.LETTERS_DIGITS, extra_chars="|#")
        self.assertEqual(allowed_description(field), "Erlaubt: Buchstaben, Ziffern, Leerzeichen und | #.")
        field = PersonalizationField(allowed_chars=AllowedChars.DIGITS, extra_chars="")
        self.assertEqual(allowed_description(field), "Erlaubt: Ziffern.")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class RenderAndShopTests(TestCase):
    """Der Name erscheint dort, wo die verknüpfte Textebene im Design steht."""

    AREA = (10, 20, 80, 20)  # Prozent von 800×400: x 80–720, y 80–160

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            "kunde@example.org", PASSWORD, email_verified_at=timezone.now(), status=User.Status.ACTIVE
        )
        supplier = Supplier.objects.create(name="Sport GmbH")
        cls.product = Product.objects.create(name="Jacke", supplier=supplier, base_price=Decimal("40"))
        cls.font = Font(name="Vereinsschrift")
        cls.font.file.save("vereinsschrift.ttf", ContentFile(test_font_bytes()), save=False)
        cls.font.save()
        cls.field = PersonalizationField.objects.create(product=cls.product, surcharge=Decimal("5.00"))
        cls.color = Color.objects.create(name="Schwarz", hex="#000000")
        cls.image = ProductImage(product=cls.product)
        cls.image.image.save("ruecken.png", ContentFile(png_bytes((800, 400))), save=True)
        cls.layer = design_services.add_personalization_layer(cls.image, cls.field, cls.font, cls.AREA, palette_color=cls.color)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def get(self, path):
        return self.client.get(path)

    def ink_box(self, text):
        data = design_services.personalized_image(self.product, [], {self.field.pk: text}, max_size=800)
        image = Image.open(io.BytesIO(data)).convert("L")
        self.assertEqual(image.size, (800, 400))
        return image.point(lambda v: 255 if v < 128 else 0).getbbox()

    def test_name_is_drawn_where_the_layer_is(self):
        box = self.ink_box("MUSTERMANN")
        # Großbuchstaben füllen den Bereich (y 80–160), waagerecht mittig
        self.assertAlmostEqual(box[1], 80, delta=3)
        self.assertAlmostEqual(box[3], 160, delta=3)
        self.assertAlmostEqual((box[0] + box[2]) / 2, 400, delta=4)

    def test_long_name_is_wider_not_smaller(self):
        short, long = self.ink_box("TIM"), self.ink_box("MAXIMILIAN")
        for box in (short, long):
            self.assertAlmostEqual(box[1], 80, delta=3)
            self.assertAlmostEqual(box[3], 160, delta=3)
        self.assertGreater(long[2] - long[0], 2.5 * (short[2] - short[0]))

    def test_article_image_shows_no_placeholder(self):
        with self.image.image.open("rb") as handle, Image.open(handle) as stored:
            self.assertIsNone(stored.convert("L").point(lambda v: 255 if v < 128 else 0).getbbox())

    def test_missing_glyphs(self):
        self.assertEqual(missing_glyphs(self.font, "|#()-.'\u2603"), ["\u2603"])

    def test_product_page_contains_personalization(self):
        self.client.force_login(self.user)
        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, "data-personalization")
        self.assertNotContains(response, "data-pers-color")  # keine eigene Schriftfarbe
        data = response.context["data"]
        field = data["personalization"][0]
        self.assertEqual(field["case"], "upper")
        self.assertEqual(field["surcharge"], "5.00")
        self.assertEqual(field["extra"], "-.'")
        # die erlaubten Zeichen stehen nicht unter dem Feld, sondern nur im Fehler-Tooltip
        self.assertEqual(field["allowedHint"], "Erlaubt: Buchstaben, Leerzeichen und - . '.")
        self.assertNotContains(response, "Erlaubt: Buchstaben, Leerzeichen und - . &#x27;.")  # kein sichtbarer Text
        personal = data["images"][0]["personal"]
        self.assertEqual(len(personal), 1)
        self.assertEqual((personal[0]["field"], personal[0]["hex"], personal[0]["placeholder"]),
                         (self.field.pk, "#000000", "MUSTERMANN"))
        self.assertEqual(personal[0]["corners"], self.layer.corners)
        self.assertEqual(data["fonts"][str(self.font.pk)]["url"], self.font.file.url)

    def test_font_served_with_font_content_type(self):
        self.client.force_login(self.user)
        response = self.get(self.font.file.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "font/ttf")
