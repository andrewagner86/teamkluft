from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import TestCase

from catalog.models import Supplier

from .context import NoTenantError, tenant_context
from .middleware import split_host
from .models import Tenant


def host(sub):
    return f"{sub}.{settings.BASE_DOMAIN}"


class SplitHostTests(TestCase):
    def test_subdomain(self):
        self.assertEqual(split_host(host("verein-a")), "verein-a")

    def test_port_and_case(self):
        self.assertEqual(split_host(host("Verein-A").upper() + ":8000"), "verein-a")

    def test_base_domain_and_nested_and_foreign(self):
        self.assertIsNone(split_host(settings.BASE_DOMAIN))
        self.assertIsNone(split_host(host("a.b")))
        self.assertIsNone(split_host("verein-a.example.org"))


class TenantRoutingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tenant = Tenant.objects.create(name="Verein A", slug="verein-a")
        Tenant.objects.create(name="Inaktiv", slug="inaktiv", is_active=False)

    def test_tenant_home(self):
        response = self.client.get("/", headers={"host": host("verein-a")})
        self.assertContains(response, "Willkommen bei Verein A")

    def test_unknown_and_inactive_tenant_404(self):
        self.assertEqual(self.client.get("/", headers={"host": host("gibtsnicht")}).status_code, 404)
        self.assertEqual(self.client.get("/", headers={"host": host("inaktiv")}).status_code, 404)

    def test_base_domain_404(self):
        self.assertEqual(self.client.get("/", headers={"host": settings.BASE_DOMAIN}).status_code, 404)

    def test_system_subdomain_serves_admin(self):
        response = self.client.get("/", headers={"host": host(settings.SYSTEM_SUBDOMAIN)})
        self.assertRedirects(response, "/login/?next=/", fetch_redirect_response=False)

    def test_system_admin_logout(self):
        from accounts.models import User

        User.objects.create_superuser("system@example.org", "Geheim-123456")
        self.client.login(username="system@example.org", password="Geheim-123456")
        headers = {"host": host(settings.SYSTEM_SUBDOMAIN)}
        response = self.client.post("/logout/", headers=headers, follow=True)
        self.assertEqual(
            [url for url, _ in response.redirect_chain], ["/home/", "/", "/login/?next=/"]
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_admin_not_reachable_on_tenant(self):
        response = self.client.get("/login/", headers={"host": host("verein-a")})
        self.assertEqual(response.status_code, 404)

    def test_healthcheck_without_valid_host(self):
        response = self.client.get("/healthz", headers={"host": "127.0.0.1"})
        self.assertEqual(response.content, b"ok")


class TenantSlugTests(TestCase):
    def test_reserved_and_invalid_slugs(self):
        for slug in ["admin", "www", "-abc", "abc-", "Ab", "a_b"]:
            with self.subTest(slug=slug), self.assertRaises(ValidationError):
                Tenant(name="X", slug=slug).full_clean()


class TenantIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Tenant.objects.create(name="Verein A", slug="verein-a")
        cls.b = Tenant.objects.create(name="Verein B", slug="verein-b")

    def test_objects_only_returns_current_tenant(self):
        with tenant_context(self.a):
            Supplier.objects.create(name="Lieferant A")
        with tenant_context(self.b):
            Supplier.objects.create(name="Lieferant B")
            self.assertEqual(list(Supplier.objects.values_list("name", flat=True)), ["Lieferant B"])
        self.assertEqual(Supplier.all_objects.count(), 2)

    def test_tenant_is_set_automatically(self):
        with tenant_context(self.a):
            supplier = Supplier.objects.create(name="Lieferant")
        self.assertEqual(supplier.tenant, self.a)

    def test_no_tenant_raises(self):
        with self.assertRaises(NoTenantError):
            list(Supplier.objects.all())
        with self.assertRaises(NoTenantError):
            Supplier(name="ohne Mandant").save()

    def test_cannot_save_foreign_tenant_record(self):
        with tenant_context(self.a):
            supplier = Supplier.objects.create(name="Lieferant A")
        with tenant_context(self.b), self.assertRaises(NoTenantError):
            supplier.save()

    def test_get_of_foreign_record_fails(self):
        with tenant_context(self.a):
            supplier = Supplier.objects.create(name="Lieferant A")
        with tenant_context(self.b), self.assertRaises(Supplier.DoesNotExist):
            Supplier.objects.get(pk=supplier.pk)
