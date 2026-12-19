import io
import shutil
import tempfile
from decimal import Decimal

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import Membership, User
from catalog.models import Attribute, AttributeValue, Category, Product, ProductImage, ProductOption, Supplier
from tenants.context import tenant_context
from tenants.models import Tenant

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")


def host(sub):
    return f"{sub}.{settings.BASE_DOMAIN}"


def png_upload(name="bild.png"):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class CatalogAdminTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        cls.admin = User.objects.create_user("admin@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(
            user=cls.admin, tenant=cls.tenant, role=Membership.Role.ADMIN, status=Membership.Status.ACTIVE
        )
        with tenant_context(cls.tenant):
            cls.supplier = Supplier.objects.create(name="Sport GmbH")
            cls.color = Attribute.objects.create(name="Farbe")
            cls.red = AttributeValue.objects.create(attribute=cls.color, value="Rot")
            cls.blue = AttributeValue.objects.create(attribute=cls.color, value="Blau")
            cls.size = Attribute.objects.create(name="Größe", sort_order=1)
            cls.m = AttributeValue.objects.create(attribute=cls.size, value="M")
            cls.xl = AttributeValue.objects.create(attribute=cls.size, value="XL")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def get(self, path, sub="verein-a"):
        return self.client.get(path, headers={"host": host(sub)})

    def post(self, path, data=None, sub="verein-a", **kwargs):
        return self.client.post(path, data or {}, headers={"host": host(sub)}, **kwargs)

    def create_product(self, **data):
        payload = {"name": "Jacke", "supplier": self.supplier.pk, "base_price": "40.00", "sort_order": 0, "is_active": "on"}
        payload.update(data)
        response = self.post("/manage/catalog/products/new/", payload)
        product = Product.all_objects.get(name=payload["name"])
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/", fetch_redirect_response=False)
        return product


class ProductTests(CatalogAdminTestCase):
    def test_create_product_assigns_tenant_and_default_variant(self):
        product = self.create_product()
        self.assertEqual(product.tenant, self.tenant)
        self.assertEqual(product.variants.count(), 1)

    def test_create_requires_supplier_first(self):
        Supplier.all_objects.all().delete()
        response = self.get("/manage/catalog/products/new/")
        self.assertRedirects(response, "/manage/catalog/suppliers/", fetch_redirect_response=False)

    def test_edit_page_renders(self):
        product = self.create_product()
        response = self.get(f"/manage/catalog/products/{product.pk}/")
        self.assertContains(response, "Merkmale &amp; Aufpreise")
        self.assertContains(response, "Rot")

    def test_options_create_variants_with_prices(self):
        product = self.create_product()
        response = self.post(
            f"/manage/catalog/products/{product.pk}/options/",
            {
                f"use_{self.red.pk}": "on",
                f"surcharge_{self.red.pk}": "0",
                f"use_{self.blue.pk}": "on",
                f"surcharge_{self.blue.pk}": "0",
                f"use_{self.m.pk}": "on",
                f"surcharge_{self.m.pk}": "0",
                f"use_{self.xl.pk}": "on",
                f"surcharge_{self.xl.pk}": "3.00",
            },
        )
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/", fetch_redirect_response=False)
        self.assertEqual(product.variants.count(), 4)
        self.assertEqual(ProductOption.objects.get(product=product, value=self.xl).surcharge, Decimal("3.00"))

        page = self.get(f"/manage/catalog/products/{product.pk}/")
        self.assertContains(page, "Blau / XL")
        self.assertContains(page, "43,00 €")

        # Option abwählen entfernt Varianten
        self.post(
            f"/manage/catalog/products/{product.pk}/options/",
            {f"use_{self.red.pk}": "on", f"use_{self.m.pk}": "on"},
        )
        self.assertEqual(product.variants.count(), 1)

    def test_variant_settings(self):
        product = self.create_product()
        variant = product.variants.get()
        response = self.post(
            f"/manage/catalog/products/{product.pk}/variants/",
            {
                "variants-TOTAL_FORMS": "1",
                "variants-INITIAL_FORMS": "1",
                "variants-0-id": variant.pk,
                "variants-0-supplier_sku": "J-100",
                "variants-0-price_override": "39.90",
            },
        )
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/", fetch_redirect_response=False)
        variant.refresh_from_db()
        self.assertFalse(variant.is_available)
        self.assertEqual(variant.supplier_sku, "J-100")
        self.assertEqual(variant.price_override, Decimal("39.90"))

    def test_variant_of_other_product_cannot_be_changed(self):
        product = self.create_product()
        other_product = self.create_product(name="Hose")
        foreign_variant = other_product.variants.get()
        self.post(
            f"/manage/catalog/products/{product.pk}/variants/",
            {
                "variants-TOTAL_FORMS": "1",
                "variants-INITIAL_FORMS": "1",
                "variants-0-id": foreign_variant.pk,
                "variants-0-supplier_sku": "GEHACKT",
            },
        )
        foreign_variant.refresh_from_db()
        self.assertEqual(foreign_variant.supplier_sku, "")

    def test_product_of_other_tenant_not_accessible(self):
        with tenant_context(self.other):
            supplier = Supplier.objects.create(name="Andere")
            foreign = Product.objects.create(name="Fremd", supplier=supplier, base_price=1)
        self.assertEqual(self.get(f"/manage/catalog/products/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.post(f"/manage/catalog/products/{foreign.pk}/delete/").status_code, 404)
        self.assertTrue(Product.all_objects.filter(pk=foreign.pk).exists())

    def test_list_shows_only_own_products(self):
        self.create_product()
        with tenant_context(self.other):
            supplier = Supplier.objects.create(name="Andere")
            Product.objects.create(name="Fremdartikel", supplier=supplier, base_price=1)
        response = self.get("/manage/catalog/products/")
        self.assertContains(response, "Jacke")
        self.assertNotContains(response, "Fremdartikel")

    def test_delete_product(self):
        product = self.create_product()
        self.post(f"/manage/catalog/products/{product.pk}/delete/")
        self.assertFalse(Product.all_objects.filter(pk=product.pk).exists())

    def test_customer_has_no_access(self):
        customer = User.objects.create_user("kunde@example.org", PASSWORD, email_verified_at=timezone.now())
        Membership.objects.create(user=customer, tenant=self.tenant, status=Membership.Status.ACTIVE)
        self.client.force_login(customer)
        self.assertEqual(self.get("/manage/catalog/products/").status_code, 403)


class ProductImageTests(CatalogAdminTestCase):
    def test_upload_restrict_and_delete(self):
        product = self.create_product()
        ProductOption.objects.create(product=product, value=self.red)
        response = self.post(
            f"/manage/catalog/products/{product.pk}/images/",
            {"image": png_upload(), "alt_text": "Vorne", "sort_order": 0, "restrict_to": [self.red.pk]},
        )
        self.assertRedirects(response, f"/manage/catalog/products/{product.pk}/", fetch_redirect_response=False)
        image = product.images.get()
        self.assertTrue(image.image.name.startswith(f"tenants/{self.tenant.pk}/products/"))
        self.assertEqual(list(image.restrict_to.all()), [self.red])

        self.post(f"/manage/catalog/products/{product.pk}/images/{image.pk}/delete/")
        self.assertFalse(ProductImage.objects.filter(pk=image.pk).exists())

    def test_restriction_limited_to_product_options(self):
        product = self.create_product()
        ProductOption.objects.create(product=product, value=self.red)
        response = self.post(
            f"/manage/catalog/products/{product.pk}/images/",
            {"image": png_upload(), "sort_order": 0, "restrict_to": [self.blue.pk]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(product.images.exists())

    def test_non_image_rejected(self):
        product = self.create_product()
        fake = SimpleUploadedFile("bild.png", b"kein bild", content_type="image/png")
        response = self.post(f"/manage/catalog/products/{product.pk}/images/", {"image": fake, "sort_order": 0})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(product.images.exists())


class AttributeTests(CatalogAdminTestCase):
    def test_create_attribute_with_values(self):
        response = self.post(
            "/manage/catalog/attributes/new/",
            {
                "name": "Schnitt",
                "sort_order": 3,
                "values-TOTAL_FORMS": "3",
                "values-INITIAL_FORMS": "0",
                "values-0-value": "Damen",
                "values-0-sort_order": "1",
                "values-1-value": "Herren",
                "values-1-sort_order": "2",
                # Leere Zusatzzeile, wie der Browser sie schickt (Reihenfolge mit 0 vorbelegt)
                "values-2-value": "",
                "values-2-sort_order": "0",
            },
        )
        self.assertRedirects(response, "/manage/catalog/attributes/", fetch_redirect_response=False)
        attribute = Attribute.all_objects.get(name="Schnitt")
        self.assertEqual(attribute.tenant, self.tenant)
        self.assertEqual([v.value for v in attribute.values.all()], ["Damen", "Herren"])

    def test_duplicate_attribute_name(self):
        response = self.post(
            "/manage/catalog/attributes/new/",
            {"name": "farbe", "sort_order": 0, "values-TOTAL_FORMS": "0", "values-INITIAL_FORMS": "0"},
        )
        self.assertContains(response, "bereits vergeben")

    def test_value_in_use_cannot_be_deleted(self):
        product = self.create_product()
        ProductOption.objects.create(product=product, value=self.red)
        response = self.post(
            f"/manage/catalog/attributes/{self.color.pk}/",
            {
                "name": "Farbe",
                "sort_order": 0,
                "values-TOTAL_FORMS": "2",
                "values-INITIAL_FORMS": "2",
                "values-0-id": self.red.pk,
                "values-0-value": "Rot",
                "values-0-sort_order": "0",
                "values-0-DELETE": "on",
                "values-1-id": self.blue.pk,
                "values-1-value": "Blau",
                "values-1-sort_order": "0",
            },
        )
        self.assertContains(response, "noch von Artikeln verwendet")
        self.assertTrue(AttributeValue.objects.filter(pk=self.red.pk).exists())


class SimpleListTests(CatalogAdminTestCase):
    def test_category_crud(self):
        self.post("/manage/catalog/categories/", {"name": "Jacken", "sort_order": 1})
        category = Category.all_objects.get(name="Jacken")
        self.assertEqual(category.tenant, self.tenant)
        self.post(f"/manage/catalog/categories/{category.pk}/", {"name": "Jacken & Westen", "sort_order": 1})
        category.refresh_from_db()
        self.assertEqual(category.name, "Jacken & Westen")
        self.post(f"/manage/catalog/categories/{category.pk}/delete/")
        self.assertFalse(Category.all_objects.filter(pk=category.pk).exists())

    def test_supplier_in_use_cannot_be_deleted(self):
        self.create_product()
        response = self.post(f"/manage/catalog/suppliers/{self.supplier.pk}/delete/", follow=True)
        self.assertContains(response, "noch von Artikeln verwendet")
        self.assertTrue(Supplier.all_objects.filter(pk=self.supplier.pk).exists())

    def test_pages_render(self):
        for path in ["/manage/catalog/suppliers/", "/manage/catalog/categories/", "/manage/catalog/attributes/",
                     f"/manage/catalog/attributes/{self.color.pk}/", "/manage/catalog/products/new/"]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path).status_code, 200)
