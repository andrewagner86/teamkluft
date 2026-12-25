from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from catalog import services
from catalog.forms import CategoryForm, ProductForm
from catalog.models import Attribute, AttributeValue, Category, Product, Supplier
from catalog.services import price_range, select_images, sync_variants, variant_price
from catalog.templatetags.catalog_tags import euro, price_range_label


class CatalogTestCase(TestCase):
    """Farbe (Rot, Blau) und Größe (S, M, XL) und einer Jacke."""

    @classmethod
    def setUpTestData(cls):
        cls.supplier = Supplier.objects.create(name="Sport GmbH")
        cls.product = Product.objects.create(name="Jacke", supplier=cls.supplier, base_price=Decimal("40.00"))
        cls.color = Attribute.objects.create(product=cls.product, name="Farbe", sort_order=1)
        cls.size = Attribute.objects.create(product=cls.product, name="Größe", sort_order=2)

    ORDER = {"Rot": 0, "Blau": 1, "S": 1, "M": 2, "XL": 3}

    def add_options(self, *values_with_surcharge):
        """Werte am Artikel anlegen (jeder Wert eines Artikel-Merkmals wird angeboten)."""
        for name, surcharge in values_with_surcharge:
            attribute = self.color if name in ("Rot", "Blau") else self.size
            AttributeValue.objects.create(
                attribute=attribute, value=name, sort_order=self.ORDER[name], surcharge=Decimal(surcharge)
            )

    def v(self, name):
        return AttributeValue.objects.get(attribute__product=self.product, value=name)


class SyncVariantsTests(CatalogTestCase):
    def test_product_without_attributes_has_single_variant(self):
        sync_variants(self.product)
        self.assertEqual([v.key for v in self.product.variants.all()], [""])
        self.assertEqual(self.product.variants.get().label, "Standard")

    def test_cartesian_product(self):
        self.add_options(("Rot", 0), ("Blau", 0), ("S", 0), ("M", 0))
        sync_variants(self.product)
        labels = sorted(v.label for v in self.product.variants.prefetch_related("values"))
        self.assertEqual(labels, ["Blau / M", "Blau / S", "Rot / M", "Rot / S"])

    def test_existing_variants_keep_settings_and_obsolete_are_removed(self):
        self.add_options(("Rot", 0), ("S", 0), ("M", 0))
        sync_variants(self.product)
        red_s = self.product.variants.get(key=services.variant_key([self.v("Rot").pk, self.v("S").pk]))
        red_s.is_available = False
        red_s.save()

        self.v("M").delete()
        self.add_options(("XL", 0))
        sync_variants(self.product)

        keys = set(self.product.variants.values_list("key", flat=True))
        self.assertEqual(keys, {services.variant_key([self.v("Rot").pk, v.pk]) for v in (self.v("S"), self.v("XL"))})
        red_s.refresh_from_db()
        self.assertFalse(red_s.is_available)

    def test_too_many_variants(self):
        self.add_options(("Rot", 0), ("Blau", 0), ("S", 0))
        with self.settings(), self.assertRaises(ValidationError):
            original = services.MAX_VARIANTS
            services.MAX_VARIANTS = 1
            try:
                sync_variants(self.product)
            finally:
                services.MAX_VARIANTS = original


class PriceTests(CatalogTestCase):
    def test_base_plus_surcharges(self):
        self.add_options(("Rot", "0"), ("Blau", "1.50"), ("M", "0"), ("XL", "3.00"))
        sync_variants(self.product)
        variant = self.product.variants.get(key=services.variant_key([self.v("Blau").pk, self.v("XL").pk]))
        self.assertEqual(variant_price(self.product, variant), Decimal("44.50"))

    def test_negative_surcharge(self):
        self.add_options(("S", "-5.00"))
        sync_variants(self.product)
        self.assertEqual(variant_price(self.product, self.product.variants.get()), Decimal("35.00"))

    def test_price_override(self):
        self.add_options(("XL", "3.00"))
        sync_variants(self.product)
        variant = self.product.variants.get()
        variant.price_override = Decimal("50.00")
        self.assertEqual(variant_price(self.product, variant), Decimal("50.00"))

    def test_price_range_ignores_unavailable(self):
        self.add_options(("S", "0"), ("XL", "5.00"))
        sync_variants(self.product)
        self.assertEqual(price_range(self.product), (Decimal("40.00"), Decimal("45.00")))
        self.product.variants.filter(key=str(self.v("XL").pk)).update(is_available=False)
        self.assertEqual(price_range(self.product), (Decimal("40.00"), Decimal("40.00")))
        self.product.variants.update(is_available=False)
        self.assertIsNone(price_range(self.product))


class SelectImagesTests(TestCase):
    # Farbe (Merkmal 10): Rot = 1, Blau = 2; Größe (Merkmal 20): M = 5, XL = 6
    attributes = {1: 10, 2: 10, 5: 20, 6: 20}
    images = [
        {"url": "general", "restrict": []},
        {"url": "red", "restrict": [1]},
        {"url": "blue", "restrict": [2]},
        {"url": "red-or-blue", "restrict": [1, 2]},
        {"url": "red-xl", "restrict": [1, 6]},
    ]

    def urls(self, selection, images=None):
        return [img["url"] for img in select_images(images or self.images, selection, self.attributes)]

    def test_no_selection_shows_all_images(self):
        self.assertEqual(self.urls([]), ["general", "red", "blue", "red-or-blue", "red-xl"])

    def test_color_shows_its_images_and_general_ones(self):
        self.assertEqual(self.urls([1]), ["general", "red", "red-or-blue", "red-xl"])
        self.assertEqual(self.urls([2]), ["general", "blue", "red-or-blue"])

    def test_size_only_narrows_images_restricted_by_size(self):
        self.assertEqual(self.urls([5]), ["general", "red", "blue", "red-or-blue"])
        self.assertEqual(self.urls([1, 6]), ["general", "red", "red-or-blue", "red-xl"])

    def test_nothing_fits_shows_all_instead_of_none(self):
        images = [{"url": "red", "restrict": [1]}]
        self.assertEqual(self.urls([2], images), ["red"])


class FormatTests(TestCase):
    def test_euro(self):
        self.assertEqual(euro(Decimal("1234.5")), "1.234,50 €")
        self.assertEqual(euro(Decimal("-5")), "-5,00 €")

    def test_price_range_label(self):
        self.assertEqual(price_range_label((Decimal("20"), Decimal("20"))), "20,00 €")
        self.assertEqual(price_range_label((Decimal("20"), Decimal("25"))), "ab 20,00 €")
        self.assertEqual(price_range_label(None), "nicht lieferbar")


class FormTests(CatalogTestCase):
    def test_only_supplier_is_preselected(self):
        form = ProductForm()
        self.assertEqual(form.fields["supplier"].initial, self.supplier)
        Supplier.objects.create(name="Zweiter Lieferant")
        self.assertIsNone(ProductForm().fields["supplier"].initial)

    def test_unique_name_ignores_case(self):
        Category.objects.create(name="Jacken")
        form = CategoryForm({"name": "jacken", "sort_order": 0})
        self.assertFalse(form.is_valid())
        self.assertIn("bereits vergeben", form.errors["name"][0])
        self.assertTrue(CategoryForm({"name": "Hosen", "sort_order": 0}).is_valid())

    def test_unique_name_enforced_in_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Supplier.objects.create(name="sport gmbh")
