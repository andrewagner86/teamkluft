import io
import json
import shutil
import tempfile
from decimal import Decimal

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import Membership, User
from tenants.context import tenant_context
from tenants.models import Tenant

from .models import Attribute, AttributeValue, Category, Product, ProductImage, ProductOption, Supplier
from .services import sync_variants

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")


def host(sub):
    return f"{sub}.{settings.BASE_DOMAIN}"


def png_upload():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "blue").save(buffer, "PNG")
    return SimpleUploadedFile("bild.png", buffer.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ShopTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.user = User.objects.create_user("kunde@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(user=cls.user, tenant=cls.tenant, status=Membership.Status.ACTIVE)
        with tenant_context(cls.tenant):
            supplier = Supplier.objects.create(name="Sport GmbH")
            jackets = Category.objects.create(name="Jacken", sort_order=1)
            color = Attribute.objects.create(name="Farbe")
            cls.red = AttributeValue.objects.create(attribute=color, value="Rot")
            cls.product = Product.objects.create(
                name="Trainingsjacke", supplier=supplier, base_price=Decimal("40.00"), category=jackets
            )
            ProductOption.objects.create(product=cls.product, value=cls.red, surcharge=Decimal("2.50"))
            sync_variants(cls.product)
            cls.inactive = Product.objects.create(name="Altes Shirt", supplier=supplier, base_price=10, is_active=False)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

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

    def test_inactive_and_foreign_products_404(self):
        self.client.force_login(self.user)
        self.assertEqual(self.get(f"/products/{self.inactive.pk}/").status_code, 404)
        with tenant_context(self.other):
            supplier = Supplier.objects.create(name="Andere")
            foreign = Product.objects.create(name="Fremd", supplier=supplier, base_price=1)
        self.assertEqual(self.get(f"/products/{foreign.pk}/").status_code, 404)

    def test_media_only_served_for_own_tenant(self):
        image = ProductImage.objects.create(product=self.product, image=png_upload())
        self.client.force_login(self.user)
        url = image.image.url
        response = self.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.get(url, sub="verein-b").status_code, 404)
        self.assertEqual(self.get("/media/../config/settings.py").status_code, 404)
