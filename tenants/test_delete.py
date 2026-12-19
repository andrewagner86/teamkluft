import io
import shutil
import tempfile
from decimal import Decimal

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, User
from catalog.models import Product, ProductImage, Supplier
from tenants.context import tenant_context
from tenants.models import Tenant
from tenants.services import media_dir, tenant_models

MEDIA_ROOT = tempfile.mkdtemp(prefix="onlineshop-test-media-")
ADMIN_HOST = {"host": f"{settings.SYSTEM_SUBDOMAIN}.{settings.BASE_DOMAIN}"}


@override_settings(MEDIA_ROOT=MEDIA_ROOT, DEBUG=True)
class TenantDeleteTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        with self.captureOnCommitCallbacks(execute=True):
            call_command("seed_demo", stdout=io.StringIO())
        self.demo = Tenant.objects.get(slug="demo")
        # Zweiter Mandant: Anna hat auch dort Zugang, eigener Katalog
        self.other = Tenant.objects.create(name="Verein B", slug="verein-b")
        Membership.objects.create(
            user=User.objects.get(email="anna@demo.example"), tenant=self.other, status=Membership.Status.ACTIVE
        )
        with tenant_context(self.other):
            Product.objects.create(name="Schal", supplier=Supplier.objects.create(name="X"), base_price=Decimal("9"))
        self.root = User.objects.create_superuser("root@example.org", "ein-sicheres-passwort")
        self.client.force_login(self.root)
        self.url = f"/tenants/tenant/{self.demo.pk}/delete/"

    def delete(self, **data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url, data, headers=ADMIN_HOST)

    def test_confirmation_page_shows_what_will_be_deleted(self):
        response = self.client.get(self.url, headers=ADMIN_HOST)
        self.assertContains(response, "7 Bestellungen")
        self.assertContains(response, "5 Artikel")
        self.assertContains(response, "5 Zugänge")
        self.assertContains(response, "4 Konten gehören nur zu diesem Mandanten")

    def test_wrong_slug_deletes_nothing(self):
        response = self.delete(confirm_slug="falsch", delete_accounts="on")
        self.assertContains(response, "Bitte genau „demo“ eingeben")
        self.assertTrue(Tenant.objects.filter(pk=self.demo.pk).exists())

    def test_delete_removes_everything_of_the_tenant_only(self):
        self.assertTrue(media_dir(self.demo.pk).is_dir())
        response = self.delete(confirm_slug="Demo", delete_accounts="on")
        self.assertRedirects(response, "/tenants/tenant/", fetch_redirect_response=False)
        self.assertFalse(Tenant.objects.filter(pk=self.demo.pk).exists())
        for model in tenant_models():
            self.assertFalse(model.all_objects.filter(tenant_id=self.demo.pk).exists(), model.__name__)
        self.assertFalse(ProductImage.objects.exists())
        self.assertFalse(media_dir(self.demo.pk).exists())
        # Konten: nur noch Anna (anderer Mandant), Systemadmins bleiben
        remaining = set(User.objects.filter(email__endswith="@demo.example").values_list("email", flat=True))
        self.assertEqual(remaining, {"anna@demo.example", "system@demo.example"})
        self.assertTrue(Product.all_objects.filter(tenant=self.other).exists())
        self.assertTrue(Membership.objects.filter(tenant=self.other).exists())

    def test_keep_accounts(self):
        self.delete(confirm_slug="demo")
        self.assertFalse(Tenant.objects.filter(pk=self.demo.pk).exists())
        self.assertTrue(User.objects.filter(email="ben@demo.example").exists())

    def test_bulk_delete_action_not_offered(self):
        response = self.client.get("/tenants/tenant/", headers=ADMIN_HOST)
        self.assertNotContains(response, "delete_selected")

    def test_staff_without_permission_is_refused(self):
        staff = User.objects.create_user("staff@example.org", "ein-sicheres-passwort", is_staff=True,
                                         email_verified_at=timezone.now())
        self.client.force_login(staff)
        response = self.client.post(self.url, {"confirm_slug": "demo"}, headers=ADMIN_HOST)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Tenant.objects.filter(pk=self.demo.pk).exists())
