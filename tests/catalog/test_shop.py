import io
import json
import shutil
import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User
from tests.helpers import create_admin

from catalog.models import Attribute, AttributeValue, Category, Product, ProductImage, Supplier
from catalog.services import sync_variants

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


def png_upload():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "blue").save(buffer, "PNG")
    return SimpleUploadedFile("bild.png", buffer.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ShopTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_admin()
        cls.user = User.objects.create_user(
            "kunde@example.org", PASSWORD, email_verified_at=timezone.now(), status=User.Status.ACTIVE
        )
        supplier = Supplier.objects.create(name="Sport GmbH")
        jackets = Category.objects.create(name="Jacken", sort_order=1)
        cls.product = Product.objects.create(
            name="Trainingsjacke", supplier=supplier, base_price=Decimal("40.00"), category=jackets
        )
        color = Attribute.objects.create(product=cls.product, name="Farbe")
        cls.red = AttributeValue.objects.create(attribute=color, value="Rot", surcharge=Decimal("2.50"))
        sync_variants(cls.product)
        cls.inactive = Product.objects.create(name="Altes Shirt", supplier=supplier, base_price=10, is_active=False)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def get(self, path):
        return self.client.get(path)

    def test_catalog_requires_login(self):
        response = self.get(f"/products/{self.product.pk}/")
        self.assertRedirects(response, f"/account/login/?next=/products/{self.product.pk}/", fetch_redirect_response=False)
        self.assertNotContains(self.get("/"), "Trainingsjacke")

    def test_home_lists_active_products_with_price(self):
        self.client.force_login(self.user)
        response = self.get("/")
        self.assertContains(response, "Jacken")
        self.assertContains(response, "Trainingsjacke")
        self.assertContains(response, "42,50 €")
        self.assertNotContains(response, "Altes Shirt")

    def test_product_detail_contains_variant_data(self):
        self.client.force_login(self.user)
        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, "Trainingsjacke")
        data = response.context["data"]
        self.assertEqual(data["attributes"][0]["values"], [{"id": self.red.pk, "label": "Rot"}])
        self.assertEqual(data["variants"][0]["price"], "42.50")
        self.assertContains(response, 'id="product-data"')
        json.loads(json.dumps(data))  # JSON-fähig

    def test_inactive_and_unknown_products_404(self):
        self.client.force_login(self.user)
        self.assertEqual(self.get(f"/products/{self.inactive.pk}/").status_code, 404)
        self.assertEqual(self.get("/products/99999/").status_code, 404)

    def test_media_served_without_path_traversal(self):
        image = ProductImage.objects.create(product=self.product, image=png_upload())
        self.client.force_login(self.user)
        url = image.image.url
        response = self.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.get("/media/../config/settings.py").status_code, 404)

    def test_gallery_shows_all_images_until_a_color_is_chosen(self):
        blue = AttributeValue.objects.create(attribute=self.red.attribute, value="Blau")
        sync_variants(self.product)
        for color in (self.red, blue):
            image = ProductImage.objects.create(product=self.product, image=png_upload(), alt_text=f"Jacke {color}")
            image.restrict_to.add(color)
        self.client.force_login(self.user)

        response = self.get(f"/products/{self.product.pk}/")
        self.assertContains(response, "data-gallery-main", count=1)
        self.assertContains(response, "data-gallery-thumb=", count=2)
        self.assertContains(response, 'aria-current="true"', count=1)
        self.assertEqual([i["alt"] for i in response.context["initial_images"]], ["Jacke Rot", "Jacke Blau"])

        # Nach einem Fehler beim Bestellen mit gewählter Farbe: nur deren Bild, ohne Vorschauleiste
        response = self.client.post(f"/cart/add/{self.product.pk}/", {f"attr_{blue.attribute_id}": blue.pk, "quantity": "0"})
        self.assertEqual([i["alt"] for i in response.context["initial_images"]], ["Jacke Blau"])
        self.assertNotContains(response, "data-gallery-thumb=", status_code=400)
