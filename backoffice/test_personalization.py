import io
import shutil
import tempfile
from decimal import Decimal

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image, ImageFont

from accounts.models import Membership, User
from catalog.models import Font, PersonalizationColor, PersonalizationField, Product, ProductImage, Supplier
from tenants.context import tenant_context
from tenants.models import Tenant

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")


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
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.admin = User.objects.create_user("admin@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(
            user=cls.admin, tenant=cls.tenant, role=Membership.Role.ADMIN, status=Membership.Status.ACTIVE
        )
        with tenant_context(cls.tenant):
            supplier = Supplier.objects.create(name="Sport GmbH")
            cls.product = Product.objects.create(name="Jacke", supplier=supplier, base_price=Decimal("40"))
            cls.font = Font(name="Vereinsschrift")
            cls.font.file.save("schrift.ttf", ContentFile(font_bytes()), save=False)
            cls.font.save()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def url(self, suffix=""):
        return f"/manage/catalog/products/{self.product.pk}/personalization/{suffix}"

    def get(self, path, sub="verein-a", **params):
        return self.client.get(path, params, headers={"host": f"{sub}.{settings.BASE_DOMAIN}"})

    def post(self, path, data=None, sub="verein-a", **kwargs):
        return self.client.post(path, data or {}, headers={"host": f"{sub}.{settings.BASE_DOMAIN}"}, **kwargs)

    def field_data(self, **overrides):
        data = {
            "label": "Name auf dem Rücken",
            "font": self.font.pk,
            "text_case": "upper",
            "max_length": "12",
            "allowed_chars": "letters",
            "surcharge": "5.00",
            "sort_order": "0",
            "area_x": "10",
            "area_y": "20",
            "area_width": "80",
            "area_height": "15",
            "colors-TOTAL_FORMS": "3",
            "colors-INITIAL_FORMS": "0",
            "colors-MIN_NUM_FORMS": "1",
            "colors-0-name": "Weiß",
            "colors-0-hex": "#ffffff",
            "colors-0-sort_order": "0",
            # Leere Zusatzzeilen, wie der Browser sie mit dem Farbwähler schickt
            "colors-1-name": "",
            "colors-1-hex": "#000000",
            "colors-1-sort_order": "0",
            "colors-2-name": "",
            "colors-2-hex": "#000000",
            "colors-2-sort_order": "0",
        }
        data.update(overrides)
        return data

    # --- Schriften ---------------------------------------------------------------

    def test_upload_font(self):
        upload = SimpleUploadedFile("caladea-bold.ttf", font_bytes(), content_type="font/ttf")
        response = self.post("/manage/catalog/fonts/", {"name": "Caladea Bold", "file": upload})
        self.assertRedirects(response, "/manage/catalog/fonts/", fetch_redirect_response=False)
        font = Font.all_objects.get(name="Caladea Bold")
        self.assertEqual(font.tenant, self.tenant)
        self.assertTrue(font.file.name.startswith(f"tenants/{self.tenant.pk}/fonts/"))

    def test_invalid_font_rejected(self):
        upload = SimpleUploadedFile("kaputt.ttf", b"keine schrift", content_type="font/ttf")
        response = self.post("/manage/catalog/fonts/", {"name": "Kaputt", "file": upload})
        self.assertContains(response, "keine gültige")
        self.assertFalse(Font.all_objects.filter(name="Kaputt").exists())

    def test_wrong_extension_rejected(self):
        upload = SimpleUploadedFile("schrift.woff2", font_bytes(), content_type="font/woff2")
        response = self.post("/manage/catalog/fonts/", {"name": "Web", "file": upload})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Font.all_objects.filter(name="Web").exists())

    def test_font_in_use_cannot_be_deleted(self):
        PersonalizationField.objects.create(product=self.product, font=self.font)
        response = self.post(f"/manage/catalog/fonts/{self.font.pk}/delete/", follow=True)
        self.assertContains(response, "noch für Personalisierungen verwendet")
        self.assertTrue(Font.all_objects.filter(pk=self.font.pk).exists())

    def test_fonts_page_renders(self):
        self.assertContains(self.get("/manage/catalog/fonts/"), self.font.css_family)

    # --- Personalisierungsfelder ---------------------------------------------------

    def test_create_field_with_colors_and_area(self):
        response = self.post(self.url("new/"), self.field_data())
        field = PersonalizationField.objects.get(product=self.product)
        self.assertRedirects(response, self.url(f"{field.pk}/"), fetch_redirect_response=False)
        self.assertEqual(field.area, (10.0, 20.0, 80.0, 15.0))
        self.assertEqual([c.name for c in field.colors.all()], ["Weiß"])

    def test_at_least_one_color_required(self):
        data = self.field_data(**{"colors-0-name": "", "colors-0-hex": "#000000"})
        response = self.post(self.url("new/"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PersonalizationField.objects.exists())

    def test_area_must_be_complete_and_inside_image(self):
        response = self.post(self.url("new/"), self.field_data(area_height=""))
        self.assertContains(response, "alle vier Werte")
        response = self.post(self.url("new/"), self.field_data(area_x="50", area_width="60"))
        self.assertContains(response, "innerhalb des Bildes")
        self.assertFalse(PersonalizationField.objects.exists())

    def test_area_optional(self):
        data = self.field_data(area_x="", area_y="", area_width="", area_height="")
        self.post(self.url("new/"), data)
        self.assertIsNone(PersonalizationField.objects.get().area)

    def test_foreign_font_not_selectable(self):
        with tenant_context(self.other):
            foreign = Font(name="Fremd")
            foreign.file.save("fremd.ttf", ContentFile(font_bytes()), save=False)
            foreign.save()
        response = self.post(self.url("new/"), self.field_data(font=foreign.pk))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PersonalizationField.objects.exists())

    def test_requires_font_first(self):
        Font.all_objects.all().delete()
        self.assertRedirects(self.get(self.url("new/")), "/manage/catalog/fonts/", fetch_redirect_response=False)

    def test_edit_page_with_preview_image(self):
        field = PersonalizationField.objects.create(product=self.product, font=self.font)
        image = ProductImage(product=self.product, shows_personalization=True)
        image.image.save("ruecken.png", ContentFile(png_bytes()), save=True)
        response = self.get(self.url(f"{field.pk}/"))
        self.assertContains(response, "data-area-editor")
        self.assertContains(response, image.large_url)

    def test_server_preview(self):
        field = PersonalizationField.objects.create(
            product=self.product, font=self.font, area_x=10, area_y=10, area_width=80, area_height=20
        )
        PersonalizationColor.objects.create(field=field, name="Rot", hex="#ff0000")
        image = ProductImage(product=self.product, shows_personalization=True)
        image.image.save("ruecken.png", ContentFile(png_bytes()), save=True)

        response = self.get(self.url(f"{field.pk}/preview.png"), text="müller")
        self.assertEqual(response["Content-Type"], "image/png")
        preview = Image.open(io.BytesIO(response.content)).convert("RGB")
        self.assertEqual(preview.size, (300, 300))
        self.assertIn((255, 0, 0), set(preview.getdata()))

    def test_server_preview_rejects_invalid_text(self):
        field = PersonalizationField.objects.create(product=self.product, font=self.font)
        response = self.get(self.url(f"{field.pk}/preview.png"), text="Tim17")
        self.assertEqual(response.status_code, 400)

    def test_delete_field(self):
        field = PersonalizationField.objects.create(product=self.product, font=self.font)
        self.post(self.url(f"{field.pk}/delete/"))
        self.assertFalse(PersonalizationField.objects.exists())

    def test_field_of_other_product_not_accessible(self):
        with tenant_context(self.tenant):
            other_product = Product.objects.create(name="Hose", supplier=self.product.supplier, base_price=1)
        field = PersonalizationField.objects.create(product=other_product, font=self.font)
        self.assertEqual(self.get(self.url(f"{field.pk}/")).status_code, 404)

    def test_product_page_lists_fields(self):
        PersonalizationField.objects.create(product=self.product, font=self.font, label="Rückenname")
        response = self.get(f"/manage/catalog/products/{self.product.pk}/")
        self.assertContains(response, "Rückenname")
        self.assertContains(response, "Personalisierung (1)")
