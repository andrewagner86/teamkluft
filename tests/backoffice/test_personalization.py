import io
import shutil
import tempfile
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image, ImageFont

from accounts.models import User
from catalog.models import Color, ColorShade, Finishing, Font, PersonalizationField, Product, ProductImage, Supplier
from designer import services as design_services

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


def font_bytes():
    return ImageFont.load_default(20).font_bytes


def png_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 300), "white").save(buffer, "PNG")
    return buffer.getvalue()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PersonalizationAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            "admin@example.org", PASSWORD, email_verified_at=timezone.now(), role=User.Role.ADMIN, status=User.Status.ACTIVE
        )
        supplier = Supplier.objects.create(name="Sport GmbH")
        cls.product = Product.objects.create(name="Jacke", supplier=supplier, base_price=Decimal("40"))
        cls.font = Font(name="Vereinsschrift")
        cls.font.file.save("schrift.ttf", ContentFile(font_bytes()), save=False)
        cls.font.save()
        cls.stitch = Finishing.objects.create(name="Stick", effect="embroidery")
        cls.white = Color.objects.create(name="Weiß", hex="#ffffff")
        cls.black = Color.objects.create(name="Schwarz", hex="#000000", sort_order=1)
        ColorShade.objects.create(color=cls.white, finishing=cls.stitch, code="Madeira 1001")
        ColorShade.objects.create(color=cls.black, finishing=cls.stitch, code="Madeira 1000")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def url(self, suffix=""):
        return f"/manage/catalog/products/{self.product.pk}/personalization/{suffix}"

    def get(self, path, **params):
        return self.client.get(path, params)

    def post(self, path, data=None, **kwargs):
        return self.client.post(path, data or {}, **kwargs)

    def field_data(self, **overrides):
        data = {
            "label": "Name auf dem Rücken",
            "text_case": "upper",
            "max_length": "12",
            "allowed_chars": "letters",
            "surcharge": "5.00",
            "sort_order": "0",
        }
        data.update(overrides)
        return data

    def linked_layer(self, field, color=None):
        """Textebene im Designer, die das Feld zeigt (Schrift und Farbe kommen von dort)."""
        image = ProductImage(product=self.product)
        image.image.save("ruecken.png", ContentFile(png_bytes()), save=True)
        return design_services.add_personalization_layer(image, field, self.font, (10, 40, 80, 15), palette_color=color)

    # --- Schriften ---------------------------------------------------------------

    def test_upload_font(self):
        upload = SimpleUploadedFile("caladea-bold.ttf", font_bytes(), content_type="font/ttf")
        response = self.post("/manage/catalog/fonts/new/", {"name": "Caladea Bold", "file": upload})
        self.assertRedirects(response, "/manage/catalog/fonts/", fetch_redirect_response=False)
        font = Font.objects.get(name="Caladea Bold")
        self.assertTrue(font.file.name.startswith("fonts/"))

    def test_invalid_font_rejected(self):
        upload = SimpleUploadedFile("kaputt.ttf", b"keine schrift", content_type="font/ttf")
        response = self.post("/manage/catalog/fonts/new/", {"name": "Kaputt", "file": upload})
        self.assertContains(response, "keine gültige")
        self.assertFalse(Font.objects.filter(name="Kaputt").exists())

    def test_wrong_extension_rejected(self):
        upload = SimpleUploadedFile("schrift.woff2", font_bytes(), content_type="font/woff2")
        response = self.post("/manage/catalog/fonts/new/", {"name": "Web", "file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Font.objects.filter(name="Web").exists())

    def test_font_in_use_cannot_be_deleted(self):
        self.linked_layer(PersonalizationField.objects.create(product=self.product))
        response = self.post(f"/manage/catalog/fonts/{self.font.pk}/delete/", follow=True)
        self.assertContains(response, "wird noch in Designs verwendet")
        self.assertTrue(Font.objects.filter(pk=self.font.pk).exists())

    def test_fonts_page_renders(self):
        self.assertContains(self.get("/manage/catalog/fonts/"), self.font.css_family)

    def test_rename_font_keeps_file(self):
        name = self.font.file.name
        response = self.post(f"/manage/catalog/fonts/{self.font.pk}/", {"name": "Vereinsschrift Block"})
        self.assertRedirects(response, "/manage/catalog/fonts/", fetch_redirect_response=False)
        self.font.refresh_from_db()
        self.assertEqual((self.font.name, self.font.file.name), ("Vereinsschrift Block", name))

    # --- Personalisierungsfelder ---------------------------------------------------

    def test_create_field_with_rules_only(self):
        response = self.post(self.url("new/"), self.field_data())
        field = PersonalizationField.objects.get(product=self.product)
        self.assertRedirects(response, self.url(f"{field.pk}/"), fetch_redirect_response=False)
        self.assertEqual((field.label, field.max_length, field.placeholder), ("Name auf dem Rücken", 12, "MUSTERMANN"))
        response = self.get(self.url(f"{field.pk}/"))
        self.assertContains(response, "in keinem Design")  # Hinweis: im Designer verknüpfen

    def test_form_has_no_font_color_or_area(self):
        response = self.get(self.url("new/"))
        for name in ("font", "colors", "area_x"):
            self.assertNotContains(response, f'name="{name}"')

    def test_extra_chars_saved_and_missing_glyphs_reported(self):
        response = self.post(self.url("new/"), self.field_data(extra_chars=" | # ( ) # "), follow=True)
        field = PersonalizationField.objects.get(product=self.product)
        self.assertEqual(field.extra_chars, "|#()")
        self.linked_layer(field)
        self.assertNotContains(self.get(self.url(f"{field.pk}/")), "erlaubten Zeichen nicht")

        response = self.post(self.url(f"{field.pk}/"), self.field_data(extra_chars="#\u2603"), follow=True)
        self.assertContains(response, "enthält diese erlaubten Zeichen nicht: \u2603")

    # --- Farbpalette ---------------------------------------------------------------

    def color_data(self, *rows, **overrides):
        """Formular einer Farbe; rows: Dicts je Veredelung (finishing, cmyk, code, id)."""
        data = {"name": "Orange", "hex": "#000000", "sort_order": "0",
                "rows-TOTAL_FORMS": str(len(rows)), "rows-INITIAL_FORMS": "0"}
        for index, row in enumerate(rows):
            row = {"cmyk": "", "code": "", **row}
            data.update({f"rows-{index}-{key}": value for key, value in row.items()})
        data.update(overrides)
        return data

    def test_color_with_values_per_finishing(self):
        flex = Finishing.objects.create(name="Flex", effect="flex")
        response = self.post("/manage/catalog/colors/new/", self.color_data(
            {"finishing": self.stitch.pk, "code": "Madeira 1147"},
            {"finishing": flex.pk, "cmyk": "C0 M100 Y100 K20"},
            {"finishing": ""},  # leere Zeile wird ignoriert
            name="Vereinsrot", hex="#CC0000",
        ))
        self.assertRedirects(response, "/manage/catalog/colors/", fetch_redirect_response=False)
        color = Color.objects.get(name="Vereinsrot")
        self.assertEqual(color.hex, "#cc0000")
        stitched, flexed = color.resolve(self.stitch.pk), color.resolve(flex.pk)
        self.assertEqual((stitched.hex, stitched.cmyk, stitched.code), ("#cc0000", "", "Madeira 1147"))
        self.assertEqual((flexed.hex, flexed.cmyk, flexed.code), ("#cc0000", "0/100/100/20", ""))
        self.assertContains(self.get("/manage/catalog/colors/"), "Madeira 1147")

    def test_color_selectable_only_at_listed_finishings(self):
        flex = Finishing.objects.create(name="Flex", effect="flex")
        self.assertTrue(self.white.allowed_for(self.stitch.pk))
        self.assertFalse(self.white.allowed_for(flex.pk))
        self.assertTrue(self.white.allowed_for(None))  # Artikel ohne Veredelung: die erste eingetragene
        self.assertEqual(self.white.resolve(flex.pk).code, "Madeira 1001")

    def test_same_finishing_twice_rejected(self):
        shade = self.white.shades.get()
        response = self.post(f"/manage/catalog/colors/{self.white.pk}/", self.color_data(
            {"id": shade.pk, "finishing": self.stitch.pk}, {"finishing": self.stitch.pk},
            name="Weiß", hex="#ffffff", **{"rows-INITIAL_FORMS": "1"},
        ))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.white.shades.count(), 1)

    def test_color_needs_at_least_one_finishing(self):
        response = self.post("/manage/catalog/colors/new/", self.color_data({"finishing": ""}))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Color.objects.filter(name="Orange").exists())

    def test_form_offers_a_row_per_missing_finishing(self):
        Finishing.objects.create(name="Flex", effect="flex")
        self.assertEqual(self.get("/manage/catalog/colors/new/").context["formset"].total_form_count(), 2)
        self.assertEqual(self.get(f"/manage/catalog/colors/{self.white.pk}/").context["formset"].total_form_count(), 2)

    def test_colors_page_with_tabs(self):
        response = self.get("/manage/catalog/colors/")
        self.assertContains(response, "Madeira 1001")
        for label in ("Veredelungen", "Farben", "Schriften"):
            self.assertContains(response, label)
        self.assertNotContains(self.get("/manage/catalog/colors/new/"), "leer: wie oben")

    def test_invalid_cmyk_rejected(self):
        response = self.post("/manage/catalog/colors/new/", self.color_data({"finishing": self.stitch.pk, "cmyk": "0/40/120/0"}))
        self.assertContains(response, "vier Werte von 0 bis 100")
        self.assertFalse(Color.objects.filter(name="Orange").exists())

    def test_color_in_use_cannot_be_deleted(self):
        self.linked_layer(PersonalizationField.objects.create(product=self.product), color=self.white)
        response = self.post(f"/manage/catalog/colors/{self.white.pk}/delete/", follow=True)
        self.assertContains(response, "wird noch in Designs verwendet")
        self.post(f"/manage/catalog/colors/{self.black.pk}/delete/")
        self.assertEqual(list(Color.objects.all()), [self.white])

    def test_edit_page_shows_designs_with_field(self):
        field = PersonalizationField.objects.create(product=self.product)
        layer = self.linked_layer(field)
        response = self.get(self.url(f"{field.pk}/"))
        self.assertContains(response, f"/images/{layer.design.image.pk}/design/")
        self.assertContains(response, "preview.jpg")
        self.assertContains(self.get(self.url()), f"/images/{layer.design.image.pk}/design/")  # auch in der Liste

    def test_server_preview(self):
        field = PersonalizationField.objects.create(product=self.product)
        red = Color.objects.create(name="Rot", hex="#ff0000")
        ColorShade.objects.create(color=red, finishing=self.stitch)
        self.linked_layer(field, color=red)

        response = self.get(self.url(f"{field.pk}/preview.jpg"), text="müller")
        self.assertEqual(response["Content-Type"], "image/jpeg")
        preview = Image.open(io.BytesIO(response.content)).convert("RGB")
        self.assertEqual(preview.size, (800, 800))
        self.assertTrue(any(r > 200 and g < 60 and b < 60 for r, g, b in preview.getdata()))

    def test_server_preview_needs_design(self):
        field = PersonalizationField.objects.create(product=self.product)
        self.assertEqual(self.get(self.url(f"{field.pk}/preview.jpg")).status_code, 404)

    def test_server_preview_rejects_invalid_text(self):
        field = PersonalizationField.objects.create(product=self.product)
        response = self.get(self.url(f"{field.pk}/preview.jpg"), text="Tim17")
        self.assertEqual(response.status_code, 400)

    def test_field_used_in_design_cannot_be_deleted(self):
        field = PersonalizationField.objects.create(product=self.product)
        self.linked_layer(field)
        response = self.post(self.url(f"{field.pk}/delete/"), follow=True)
        self.assertContains(response, "noch in Designs verwendet")
        self.assertTrue(PersonalizationField.objects.exists())
        self.product.delete()  # mit dem Artikel gehen Feld und Ebenen
        self.assertFalse(PersonalizationField.objects.exists())

    def test_delete_field(self):
        field = PersonalizationField.objects.create(product=self.product)
        self.post(self.url(f"{field.pk}/delete/"))
        self.assertFalse(PersonalizationField.objects.exists())

    def test_field_of_other_product_not_accessible(self):
        other_product = Product.objects.create(name="Hose", supplier=self.product.supplier, base_price=1)
        field = PersonalizationField.objects.create(product=other_product)
        self.assertEqual(self.get(self.url(f"{field.pk}/")).status_code, 404)

    def test_product_page_lists_fields(self):
        PersonalizationField.objects.create(product=self.product, label="Rückenname")
        response = self.get(f"/manage/catalog/products/{self.product.pk}/personalization/")
        self.assertContains(response, "Rückenname")
        self.assertContains(response, "Personalisierung (1)")
