from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from tenants.context import tenant_context
from tenants.models import Tenant

from . import services
from .forms import CategoryForm, ProductForm
from .models import Attribute, AttributeValue, Category, Product, ProductOption, Supplier
from .services import price_range, select_images, sync_variants, variant_price
from .templatetags.catalog_tags import euro, price_range_label


class CatalogTestCase(TestCase):
    """Ein Mandant mit Farbe (Rot, Blau) und Größe (S, M, XL) und einer Jacke."""

    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        with tenant_context(cls.tenant):
            cls.supplier = Supplier.objects.create(name="Sport GmbH")
            color = Attribute.objects.create(name="Farbe", sort_order=1)
            size = Attribute.objects.create(name="Größe", sort_order=2)
            cls.red = AttributeValue.objects.create(attribute=color, value="Rot")
            cls.blue = AttributeValue.objects.create(attribute=color, value="Blau")
            cls.s = AttributeValue.objects.create(attribute=size, value="S", sort_order=1)
            cls.m = AttributeValue.objects.create(attribute=size, value="M", sort_order=2)
            cls.xl = AttributeValue.objects.create(attribute=size, value="XL", sort_order=3)
            cls.product = Product.objects.create(name="Jacke", supplier=cls.supplier, base_price=Decimal("40.00"))

    def add_options(self, *values_with_surcharge):
        for value, surcharge in values_with_surcharge:
            ProductOption.objects.create(product=self.product, value=value, surcharge=Decimal(surcharge))


class SyncVariantsTests(CatalogTestCase):
    def test_product_without_attributes_has_single_variant(self):
        sync_variants(self.product)
        self.assertEqual([v.key for v in self.product.variants.all()], [""])
        self.assertEqual(self.product.variants.get().label, "Standard")

    def test_cartesian_product(self):
        self.add_options((self.red, 0), (self.blue, 0), (self.s, 0), (self.m, 0))
        sync_variants(self.product)
        labels = sorted(v.label for v in self.product.variants.prefetch_related("values"))
        self.assertEqual(labels, ["Blau / M", "Blau / S", "Rot / M", "Rot / S"])

    def test_existing_variants_keep_settings_and_obsolete_are_removed(self):
        self.add_options((self.red, 0), (self.s, 0), (self.m, 0))
        sync_variants(self.product)
        red_s = self.product.variants.get(key=services.variant_key([self.red.pk, self.s.pk]))
        red_s.is_available = False
        red_s.save()

        ProductOption.objects.filter(product=self.product, value=self.m).delete()
        self.add_options((self.xl, 0))
        sync_variants(self.product)

        keys = set(self.product.variants.values_list("key", flat=True))
        self.assertEqual(keys, {services.variant_key([self.red.pk, v.pk]) for v in (self.s, self.xl)})
        red_s.refresh_from_db()
        self.assertFalse(red_s.is_available)

    def test_too_many_variants(self):
        self.add_options((self.red, 0), (self.blue, 0), (self.s, 0))
        with self.settings(), self.assertRaises(ValidationError):
            original = services.MAX_VARIANTS
            services.MAX_VARIANTS = 1
            try:
                sync_variants(self.product)
            finally:
                services.MAX_VARIANTS = original


class PriceTests(CatalogTestCase):
    def test_base_plus_surcharges(self):
        self.add_options((self.red, "0"), (self.blue, "1.50"), (self.m, "0"), (self.xl, "3.00"))
        sync_variants(self.product)
        variant = self.product.variants.get(key=services.variant_key([self.blue.pk, self.xl.pk]))
        self.assertEqual(variant_price(self.product, variant), Decimal("44.50"))

    def test_negative_surcharge(self):
        self.add_options((self.s, "-5.00"))
        sync_variants(self.product)
        self.assertEqual(variant_price(self.product, self.product.variants.get()), Decimal("35.00"))

    def test_price_override(self):
        self.add_options((self.xl, "3.00"))
        sync_variants(self.product)
        variant = self.product.variants.get()
        variant.price_override = Decimal("50.00")
        self.assertEqual(variant_price(self.product, variant), Decimal("50.00"))

    def test_price_range_ignores_unavailable(self):
        self.add_options((self.s, "0"), (self.xl, "5.00"))
        sync_variants(self.product)
        self.assertEqual(price_range(self.product), (Decimal("40.00"), Decimal("45.00")))
        self.product.variants.filter(key=str(self.xl.pk)).update(is_available=False)
        self.assertEqual(price_range(self.product), (Decimal("40.00"), Decimal("40.00")))
        self.product.variants.update(is_available=False)
        self.assertIsNone(price_range(self.product))


class SelectImagesTests(TestCase):
    images = [
        {"url": "general", "restrict": []},
        {"url": "red", "restrict": [1]},
        {"url": "red-xl", "restrict": [1, 5]},
    ]

    def urls(self, selection):
        return [img["url"] for img in select_images(self.images, selection)]

    def test_no_selection_shows_general(self):
        self.assertEqual(self.urls([]), ["general"])

    def test_matching_specific_images_replace_general(self):
        self.assertEqual(self.urls([1]), ["red"])
        self.assertEqual(self.urls([1, 5]), ["red", "red-xl"])

    def test_non_matching_selection_falls_back_to_general(self):
        self.assertEqual(self.urls([2, 5]), ["general"])


class FormatTests(TestCase):
    def test_euro(self):
        self.assertEqual(euro(Decimal("1234.5")), "1.234,50 €")
        self.assertEqual(euro(Decimal("-5")), "-5,00 €")

    def test_price_range_label(self):
        self.assertEqual(price_range_label((Decimal("20"), Decimal("20"))), "20,00 €")
        self.assertEqual(price_range_label((Decimal("20"), Decimal("25"))), "ab 20,00 €")
        self.assertEqual(price_range_label(None), "nicht lieferbar")


class TenantFormTests(CatalogTestCase):
    def test_choices_limited_to_current_tenant(self):
        with tenant_context(self.other):
            Supplier.objects.create(name="Fremder Lieferant")
            Category.objects.create(name="Fremde Kategorie")
        with tenant_context(self.tenant):
            form = ProductForm()
            self.assertEqual(list(form.fields["supplier"].queryset), [self.supplier])
            self.assertEqual(list(form.fields["category"].queryset), [])
            # Einziger Lieferant wird vorbelegt
            self.assertEqual(form.fields["supplier"].initial, self.supplier)

    def test_foreign_supplier_rejected(self):
        with tenant_context(self.other):
            foreign = Supplier.objects.create(name="Fremder Lieferant")
        with tenant_context(self.tenant):
            form = ProductForm({"name": "X", "supplier": foreign.pk, "base_price": "10", "sort_order": 0})
            self.assertFalse(form.is_valid())
            self.assertIn("supplier", form.errors)

    def test_unique_name_per_tenant(self):
        with tenant_context(self.tenant):
            Category.objects.create(name="Jacken")
            self.assertFalse(CategoryForm({"name": "jacken", "sort_order": 0}).is_valid())
        with tenant_context(self.other):
            self.assertTrue(CategoryForm({"name": "Jacken", "sort_order": 0}).is_valid())
