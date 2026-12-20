"""Legt einen Demo-Mandanten mit Katalog, Sammelbestellungen und Testkonten zum Ausprobieren an.

    python manage.py seed_demo           # anlegen (bricht ab, wenn es den Demo-Mandanten schon gibt)
    python manage.py seed_demo --reset   # vorhandene Demo-Daten löschen und neu anlegen

Nur mit DJANGO_DEBUG=1, damit die Testkonten nie versehentlich in einer echten Installation landen.
"""

import io
from datetime import date, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageColor, ImageDraw, ImageFont

from accounts.models import InviteCode, Membership, User
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Font,
    PersonalizationColor,
    PersonalizationField,
    Product,
    ProductImage,
    ProductOption,
    Supplier,
)
from catalog.services import sync_variants, variant_key, variant_price
from catalog.templatetags.catalog_tags import euro
from orders.models import Order, OrderItem, OrderItemPersonalization, OrderRound, PickupSlot
from orders.services import log
from tenants.context import tenant_context
from tenants.models import Tenant
from tenants.services import delete_tenant

SLUG = "demo"
EMAIL_DOMAIN = "demo.example"
PASSWORD = "Demo-Passwort-1"
INVITE_CODE = "TSV-WILLKOMMEN"

COLORS = {"Rot": "#c62828", "Blau": "#1e4fa3", "Schwarz": "#222222", "Grau": "#8a8f98"}
LIGHT_BACKGROUND = "#eef0f3"

# Bereich für den Namen auf dem Rückenbild, in Prozent (links, oben, Breite, Höhe)
NAME_AREA = (27, 24, 46, 11)


def _font(size):
    return ImageFont.load_default(size)


def _darker(hex_color, factor=0.65):
    r, g, b = ImageColor.getrgb(hex_color)[:3]
    return (int(r * factor), int(g * factor), int(b * factor))


def _garment(color, kind, label):
    """Einfache Zeichnung eines Kleidungsstücks als Platzhalter-Produktbild (1200 × 1400 px)."""
    width, height = 1200, 1400
    image = Image.new("RGB", (width, height), LIGHT_BACKGROUND)
    draw = ImageDraw.Draw(image)
    fill = COLORS[color]
    if kind in ("shirt", "jacket", "hoodie"):
        body = [(330, 260), (470, 200), (730, 200), (870, 260), (1080, 520), (950, 610), (870, 520),
                (870, 1240), (330, 1240), (330, 520), (250, 610), (120, 520)]
        draw.polygon(body, fill=fill)
        front = label.endswith("vorne")
        if kind == "hoodie":
            draw.polygon([(450, 210), (510, 110), (690, 110), (750, 210), (690, 300), (510, 300)], fill=fill)
            if front:
                draw.polygon([(500, 230), (700, 230), (650, 300), (550, 300)], fill=_darker(fill))
                draw.rectangle((450, 780, 750, 920), outline="#ffffff", width=6)  # Bauchtasche
        elif front:
            draw.ellipse((480, 170, 720, 290), fill=LIGHT_BACKGROUND)
        if kind == "jacket" and front:
            draw.line((600, 230, 600, 1240), fill="#d0d0d0", width=10)
        if front:
            draw.ellipse((640, 380, 760, 500), outline="#ffffff", width=8)  # Vereinswappen
    elif kind == "pants":
        draw.polygon([(380, 160), (820, 160), (880, 1300), (650, 1300), (600, 520), (550, 1300), (320, 1300)], fill=fill)
        draw.rectangle((380, 160, 820, 230), fill="#00000030")
    elif kind == "cap":
        draw.pieslice((280, 360, 920, 1000), 180, 360, fill=fill)
        draw.rectangle((280, 670, 920, 740), fill=fill)
        draw.ellipse((560, 330, 640, 400), fill=fill)
    draw.text((width / 2, 1320), label, font=_font(46), fill="#555555", anchor="mm")
    output = io.BytesIO()
    image.save(output, "PNG")
    return ContentFile(output.getvalue(), name="demo.png")


def _size_chart():
    rows = [("Gr.", "Brust (cm)", "Lg. (cm)"), ("S", "96", "68"), ("M", "102", "70"),
            ("L", "108", "72"), ("XL", "114", "74"), ("XXL", "120", "76")]
    image = Image.new("RGB", (900, 80 + 70 * len(rows)), "white")
    draw = ImageDraw.Draw(image)
    for r, row in enumerate(rows):
        y = 40 + r * 70
        for c, text in enumerate(row):
            draw.text((60 + c * 280, y + 35), text, font=_font(34), fill="#111111", anchor="lm")
        draw.line((40, y + 70, 860, y + 70), fill="#cccccc", width=2)
    output = io.BytesIO()
    image.save(output, "PNG")
    return ContentFile(output.getvalue(), name="groessen.png")


class Command(BaseCommand):
    help = "Legt den Demo-Mandanten „TSV Musterstadt“ mit Beispieldaten und Testkonten an (nur mit DJANGO_DEBUG=1)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Vorhandene Demo-Daten vorher löschen")

    def handle(self, *args, reset=False, **options):
        if not settings.DEBUG:
            raise CommandError("Nur mit DJANGO_DEBUG=1 erlaubt: der Befehl legt Konten mit bekanntem Passwort an.")
        existing = Tenant.objects.filter(slug=SLUG).first()
        if existing and not reset:
            raise CommandError("Den Demo-Mandanten gibt es schon. Mit --reset wird er gelöscht und neu angelegt.")
        if reset:
            self.reset(existing)
        with transaction.atomic():
            self.create()
        self.summary()

    # --- Löschen -------------------------------------------------------------

    def reset(self, tenant):
        with transaction.atomic():
            if tenant:
                delete_tenant(tenant, delete_accounts=True)  # Reihenfolge und Dateien regelt der Service
            User.objects.filter(email__endswith=f"@{EMAIL_DOMAIN}", orders__isnull=True).delete()
        self.stdout.write("Vorhandene Demo-Daten gelöscht.")

    # --- Anlegen -------------------------------------------------------------

    def create(self):
        now = timezone.now()
        self.tenant = Tenant.objects.create(
            name="TSV Musterstadt",
            slug=SLUG,
            contact_email=f"vorstand@{EMAIL_DOMAIN}",
            registration_open=True,
            privacy_policy="Demo-Datenschutzerklärung. In einer echten Installation steht hier der Text des Vereins.",
            imprint="TSV Musterstadt e. V. (Demo)\nMusterstraße 1\n12345 Musterstadt",
        )
        if not User.objects.filter(email=f"system@{EMAIL_DOMAIN}").exists():
            User.objects.create_superuser(f"system@{EMAIL_DOMAIN}", PASSWORD, first_name="System", last_name="Admin")

        self.users = {}
        for key, first, last, role, status in [
            ("verein", "Vera", "Vorstand", Membership.Role.ADMIN, Membership.Status.ACTIVE),
            ("anna", "Anna", "Albers", Membership.Role.CUSTOMER, Membership.Status.ACTIVE),
            ("ben", "Ben", "Becker", Membership.Role.CUSTOMER, Membership.Status.ACTIVE),
            ("clara", "Clara", "Conrad", Membership.Role.CUSTOMER, Membership.Status.ACTIVE),
            ("david", "David", "Dorn", Membership.Role.CUSTOMER, Membership.Status.PENDING),
        ]:
            email = f"{key}@{EMAIL_DOMAIN}"
            user = User.objects.filter(email=email).first() or User.objects.create_user(
                email, PASSWORD, first_name=first, last_name=last, email_verified_at=now
            )
            Membership.objects.create(user=user, tenant=self.tenant, role=role, status=status)
            self.users[key] = user

        today = timezone.localdate()
        InviteCode.objects.create(
            tenant=self.tenant, code=INVITE_CODE, label="Elternabend Jugend", valid_until=today + timedelta(days=60),
            created_by=self.users["verein"],
        )
        InviteCode.objects.create(
            tenant=self.tenant, code="SOMMER-2026", label="Sommerfest (abgelaufen)", valid_until=today - timedelta(days=30),
            created_by=self.users["verein"],
        )

        with tenant_context(self.tenant):
            self.create_catalog()
            self.create_rounds(now)

    def create_catalog(self):
        supplier = Supplier.objects.create(
            name="Teamsport Beispiel GmbH", contact_person="Frau Muster", email=f"bestellung@{EMAIL_DOMAIN}",
            customer_number="K-4711",
        )
        tops = Category.objects.create(name="Oberteile", sort_order=0)
        bottoms = Category.objects.create(name="Hosen", sort_order=1)
        extras = Category.objects.create(name="Zubehör", sort_order=2)

        color = Attribute.objects.create(name="Farbe", sort_order=0)
        self.colors = {name: AttributeValue.objects.create(attribute=color, value=name, sort_order=i)
                       for i, name in enumerate(["Rot", "Blau", "Schwarz", "Grau"])}
        size = Attribute.objects.create(name="Größe", sort_order=1)
        self.sizes = {name: AttributeValue.objects.create(attribute=size, value=name, sort_order=i)
                      for i, name in enumerate(["128", "140", "152", "164", "S", "M", "L", "XL", "XXL"])}

        self.font = Font(name="Demo-Schrift (Platzhalter für Caladea Bold)")
        self.font.file.save("demo.ttf", ContentFile(ImageFont.load_default(20).font_bytes), save=False)
        self.font.save()

        all_sizes = list(self.sizes)
        adult = ["S", "M", "L", "XL", "XXL"]
        self.jacket = self.product(
            "Trainingsjacke", tops, supplier, "TJ-200", "39.90", "jacket", ["Rot", "Blau"], all_sizes,
            description="Leichte Trainingsjacke mit Vereinswappen auf der Brust. Auf Wunsch mit Namen auf dem Rücken.",
            surcharges={"XXL": "3.00"}, size_chart=True, personalize=True,
        )
        self.shirt = self.product(
            "Funktionsshirt", tops, supplier, "FS-100", "19.90", "shirt", ["Rot", "Blau", "Schwarz"], all_sizes,
            description="Atmungsaktives Trikot-Shirt für Training und Spiel.", personalize=True,
        )
        self.hoodie = self.product(
            "Kapuzenpullover", tops, supplier, "KP-300", "34.90", "hoodie", ["Grau", "Schwarz"], adult,
            description="Warmer Hoodie mit Bauchtasche.", surcharges={"XXL": "3.00"},
        )
        self.pants = self.product(
            "Trainingshose", bottoms, supplier, "TH-210", "29.90", "pants", ["Schwarz"], all_sizes,
            description="Passend zur Trainingsjacke, mit Reißverschlusstaschen.",
        )
        self.cap = self.product(
            "Wintermütze", extras, supplier, "WM-01", "12.50", "cap", ["Rot"], [],
            description="Strickmütze in Vereinsfarbe, eine Größe.", option_colors=False,
        )
        # Ein Variantenbeispiel: Funktionsshirt Schwarz in 128 ist nicht lieferbar
        variant = self.shirt.variants.get(key=variant_key([self.colors["Schwarz"].pk, self.sizes["128"].pk]))
        variant.is_available = False
        variant.save()

    def product(self, name, category, supplier, sku, price, kind, colors, sizes, description="",
                surcharges=None, size_chart=False, personalize=False, option_colors=True):
        product = Product.objects.create(
            name=name, category=category, supplier=supplier, supplier_sku=sku, base_price=Decimal(price),
            description=description, sort_order=0,
        )
        if size_chart:
            product.size_chart = _size_chart()  # wird beim Speichern verkleinert (catalog.signals)
            product.save()
        surcharges = surcharges or {}
        if option_colors:
            for c in colors:
                ProductOption.objects.create(product=product, value=self.colors[c])
        for s in sizes:
            ProductOption.objects.create(product=product, value=self.sizes[s], surcharge=Decimal(surcharges.get(s, "0")))
        sync_variants(product)

        for i, c in enumerate(colors):
            # Beschriftung ohne Umlaute: der Platzhalterschrift fehlen sie
            views = [("vorne", False), ("hinten", personalize)] if kind != "cap" else [("Ansicht", False)]
            for j, (view, preview) in enumerate(views):
                image = ProductImage.objects.create(
                    product=product, image=_garment(c, kind, f"{c}, {view}"),
                    alt_text=f"{name} {c}, {'Rückseite' if view == 'hinten' else 'Vorderseite'}",
                    sort_order=i * 10 + j,
                    shows_personalization=preview,
                )
                if option_colors and len(colors) > 1:
                    image.restrict_to.add(self.colors[c])

        if personalize:
            field = PersonalizationField.objects.create(
                product=product, label="Name auf dem Rücken", max_length=12, font=self.font,
                surcharge=Decimal("5.00"), area_x=NAME_AREA[0], area_y=NAME_AREA[1],
                area_width=NAME_AREA[2], area_height=NAME_AREA[3],
            )
            PersonalizationColor.objects.create(field=field, name="Weiß", hex="#ffffff", sort_order=0)
            PersonalizationColor.objects.create(field=field, name="Gold", hex="#d4a72c", sort_order=1)
        return product

    def item(self, order, product, color=None, size=None, quantity=1, name="", name_color="Weiß"):
        values = [self.colors[color].pk] if color else []
        values += [self.sizes[size].pk] if size else []
        variant = product.variants.get(key=variant_key(values))
        field = product.personalization_fields.first() if name else None
        item = OrderItem.objects.create(
            order=order, product=product, variant=variant, product_name=product.name,
            variant_label=variant.label if variant.key else "", supplier_sku=variant.supplier_sku or product.supplier_sku,
            quantity=quantity, unit_price=variant_price(product, variant),
            personalization_price=field.surcharge if field else Decimal("0"),
        )
        if field:
            pcolor = field.colors.get(name=name_color)
            OrderItemPersonalization.objects.create(
                item=item, field=field, label=field.label, text=name.upper(), color_name=pcolor.name, color_hex=pcolor.hex
            )
        return item

    def order(self, order_round, user_key, status, submitted_at=None, comment=""):
        return Order.objects.create(
            order_round=order_round, user=self.users[user_key], status=status, submitted_at=submitted_at, comment=comment
        )

    def create_rounds(self, now):
        today = timezone.localdate()
        # Laufende Sammelbestellung
        current = OrderRound.objects.create(
            name="Frühjahr 2027", starts_at=now - timedelta(days=3), ends_at=now + timedelta(days=14),
            status=OrderRound.Status.OPEN,
            note="Lieferung voraussichtlich 4–6 Wochen nach Bestellschluss. Bezahlt wird bar bei der Abholung.",
        )
        anna = self.order(current, "anna", Order.Status.SUBMITTED, now - timedelta(days=1), "Bitte zusammen packen.")
        self.item(anna, self.jacket, "Blau", "152", name="Emma")
        self.item(anna, self.shirt, "Blau", "140", quantity=2)
        anna_later = self.order(current, "anna", Order.Status.SUBMITTED, now - timedelta(hours=3))
        self.item(anna_later, self.cap)
        ben_cart = self.order(current, "ben", Order.Status.DRAFT)
        self.item(ben_cart, self.hoodie, "Grau", "XL")

        # Vergangene Sammelbestellung, geliefert: zum Ausprobieren von Auswertungen und Ausgabe
        past = OrderRound.objects.create(
            name="Herbst 2026", starts_at=now - timedelta(days=90), ends_at=now - timedelta(days=60),
            status=OrderRound.Status.DELIVERED, pickup_announced_at=now - timedelta(days=5),
        )
        for offset, start, end, location in [(2, time(17), time(19), "Vereinsheim"), (5, time(10), time(12), "Vereinsheim")]:
            PickupSlot.objects.create(order_round=past, date=today + timedelta(days=offset), start_time=start,
                                      end_time=end, location=location)
        for slot_offset in (20, 22):
            PickupSlot.objects.create(order_round=current, date=today + timedelta(days=slot_offset),
                                      start_time=time(18), end_time=time(20), location="Vereinsheim, Raum 2")

        submitted = now - timedelta(days=70)
        a = self.order(past, "anna", Order.Status.SUBMITTED, submitted)
        self.item(a, self.jacket, "Rot", "M", name="Anna", name_color="Gold")
        self.item(a, self.cap, quantity=2)
        a2 = self.order(past, "anna", Order.Status.SUBMITTED, submitted + timedelta(days=4))
        self.item(a2, self.pants, "Schwarz", "M")
        b = self.order(past, "ben", Order.Status.SUBMITTED, submitted)
        self.item(b, self.jacket, "Blau", "XXL", name="Becker")
        self.item(b, self.pants, "Schwarz", "XL")
        b.paid_at, b.paid_amount, b.picked_up_at = now - timedelta(days=1), b.total, now - timedelta(days=1)
        b.save()
        log(b, self.users["verein"], f"Bezahlt: {euro(b.total)}")
        log(b, self.users["verein"], "Abgeholt")
        c = self.order(past, "clara", Order.Status.SUBMITTED, submitted)
        self.item(c, self.shirt, "Rot", "128", quantity=3)
        self.item(c, self.shirt, "Rot", "140", name="Clara")
        self.order(past, "verein", Order.Status.CANCELLED, submitted)

    # --- Ausgabe -------------------------------------------------------------

    def summary(self):
        port = "8000"
        base = settings.BASE_DOMAIN
        self.stdout.write(self.style.SUCCESS("\nDemo-Daten angelegt."))
        self.stdout.write(f"""
Server starten:   $env:DJANGO_DEBUG = "1"; .\\.venv\\Scripts\\python manage.py runserver
Shop:             http://{SLUG}.{base}:{port}/
Verwaltung:       http://{SLUG}.{base}:{port}/manage/
Systemverwaltung: http://{settings.SYSTEM_SUBDOMAIN}.{base}:{port}/

Passwort für alle Konten: {PASSWORD}
  verein@{EMAIL_DOMAIN}   Mandanten-Admin (Vera Vorstand)
  anna@{EMAIL_DOMAIN}     Besteller, zwei Bestellungen abgeschickt
  ben@{EMAIL_DOMAIN}      Besteller, Warenkorb noch nicht abgeschickt
  clara@{EMAIL_DOMAIN}    Besteller, noch nichts in der laufenden Runde
  david@{EMAIL_DOMAIN}    wartet auf Freischaltung
  system@{EMAIL_DOMAIN}   Systemadmin (nur Systemverwaltung)

Einladungscode (sofort freigeschaltet): {INVITE_CODE}
  http://{SLUG}.{base}:{port}/account/register/?code={INVITE_CODE}

E-Mails erscheinen in der Konsole des Servers.
""")
