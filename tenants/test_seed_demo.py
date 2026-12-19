import io
import shutil
import tempfile

from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from accounts.models import User
from catalog.models import Product, ProductImage
from orders.models import Order, OrderRound
from tenants.models import Tenant

MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")


@override_settings(MEDIA_ROOT=MEDIA_ROOT, DEBUG=True)
class SeedDemoTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def seed(self, *args):
        with self.captureOnCommitCallbacks(execute=True):
            call_command("seed_demo", *args, stdout=io.StringIO())

    def test_creates_demo_and_reset_recreates(self):
        self.seed()
        tenant = Tenant.objects.get(slug="demo")
        self.assertEqual(Product.all_objects.filter(tenant=tenant).count(), 5)
        self.assertEqual(OrderRound.all_objects.filter(tenant=tenant, status="open").count(), 1)
        image = ProductImage.objects.filter(product__tenant=tenant).first()
        self.assertTrue(image.image.name.endswith(".jpg"))

        with self.assertRaises(CommandError):
            call_command("seed_demo", stdout=io.StringIO())

        self.seed("--reset")
        self.assertEqual(Tenant.objects.filter(slug="demo").count(), 1)
        self.assertEqual(User.objects.filter(email="anna@demo.example").count(), 1)
        self.assertEqual(Order.all_objects.filter(tenant__slug="demo", status="submitted").count(), 6)

    def test_demo_pages_render(self):
        self.seed()
        tenant = Tenant.objects.get(slug="demo")
        host = {"host": f"demo.{settings.BASE_DOMAIN}"}
        self.client.force_login(User.objects.get(email="verein@demo.example"))
        past = OrderRound.all_objects.get(tenant=tenant, name="Herbst 2026")
        for path in ["/", f"/products/{Product.all_objects.get(tenant=tenant, name='Trainingsjacke').pk}/",
                     "/manage/members/", f"/manage/rounds/{past.pk}/", f"/manage/rounds/{past.pk}/handout/",
                     f"/manage/rounds/{past.pk}/reports/personalizations.pdf"]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, headers=host).status_code, 200)

    @override_settings(DEBUG=False)
    def test_refused_without_debug(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo", stdout=io.StringIO())
