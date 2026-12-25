import io
import json
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from accounts.models import User
from catalog.models import (
    Finishing,
    FinishingImage,
    Font,
    PersonalizationField,
    Product,
    ProductFinishing,
    ProductImage,
    Supplier,
)
from catalog.services import catalog_data, with_finishing

from designer import render, services, sources
from designer.models import Design, Layer, Motif

PASSWORD = "ein-sicheres-passwort"
MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")
FULL = [[0.25, 0.25], [0.75, 0.25], [0.75, 0.75], [0.25, 0.75]]

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" viewBox="0 0 200 100">
<rect x="10" y="10" width="180" height="80" fill="#c00"/></svg>"""


def image_bytes(size=(200, 200), color="white", fmt="PNG", mode="RGB"):
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, fmt)
    return buffer.getvalue()


def logo_on_white(fmt="JPEG"):
    """Weißer Hintergrund, roter Ring mit weißem Loch in der Mitte."""
    image = Image.new("RGB", (120, 120), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 100, 100), fill="red")
    draw.ellipse((50, 50, 70, 70), fill="white")
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


def pdf_bytes():
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(200, 100))
    pdf.setFillColorRGB(0, 0, 1)
    pdf.rect(20, 20, 160, 60, fill=1, stroke=0)
    pdf.save()
    return buffer.getvalue()


def dxf_bytes():
    import ezdxf

    document = ezdxf.new()
    space = document.modelspace()
    space.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
    space.add_line((0, 0), (100, 50))
    stream = io.StringIO()
    document.write(stream)
    return stream.getvalue().encode()


class SourceTests(SimpleTestCase):
    def test_png_keeps_transparency_and_is_cropped(self):
        image = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((10, 20, 39, 59), fill="red")
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        result = sources.convert(buffer.getvalue(), "logo.png")
        self.assertEqual(result.mode, "RGBA")
        self.assertEqual(result.size, (30, 40))

    def test_svg(self):
        result = sources.convert(SVG, "logo.svg")
        self.assertEqual(result.mode, "RGBA")
        self.assertGreater(result.width, result.height)
        self.assertEqual(result.getpixel((result.width // 2, result.height // 2))[:3], (204, 0, 0))

    def test_pdf(self):
        result = sources.convert(pdf_bytes(), "logo.pdf")
        r, g, b, a = result.getpixel((result.width // 2, result.height // 2))
        self.assertEqual(a, 255)
        self.assertGreater(b, 200)
        self.assertLess(r, 50)

    def test_dxf(self):
        result = sources.convert(dxf_bytes(), "logo.dxf")
        self.assertEqual(result.mode, "RGBA")
        self.assertGreater(result.width, 0)

    def test_jpg_only_with_background_removal(self):
        with self.assertRaises(ValidationError):
            sources.convert(logo_on_white(), "logo.jpg")
        result = sources.convert(logo_on_white(), "logo.jpg", remove_background=True)
        self.assertEqual(result.getpixel((0, 0))[3], 0)  # Ecke außerhalb des Rings frei
        # Das eingeschlossene Loch bleibt stehen, es ist nicht mit dem Rand verbunden.
        self.assertEqual(result.getpixel((result.width // 2, result.height // 2))[3], 255)

    def test_png_with_background_removal(self):
        result = sources.convert(logo_on_white("PNG"), "logo.png", remove_background=True)
        self.assertEqual(result.getpixel((0, 0))[3], 0)

    def test_unknown_type_and_broken_files(self):
        with self.assertRaises(ValidationError):
            sources.convert(image_bytes(fmt="GIF"), "logo.gif")
        with self.assertRaises(ValidationError):
            sources.convert(b"kaputt", "logo.png")
        with self.assertRaises(ValidationError):
            sources.convert(b"kaputt", "logo.svg")
        with self.assertRaises(ValidationError):
            sources.convert(b"kaputt", "logo.pdf")

    def test_empty_image(self):
        with self.assertRaises(ValidationError):
            sources.convert(image_bytes(mode="RGBA", color=(0, 0, 0, 0)), "leer.png")

    def test_eps_resolution_follows_bounding_box(self):
        # A3-Seite (842 pt): sonst bei 600 dpi über 40 Megapixel
        self.assertEqual(sources.eps_resolution(b"%!PS\n%%BoundingBox: 0 0 595 842\n"), 342)
        self.assertEqual(sources.eps_resolution(b"%%BoundingBox: 0 0 100 50\n%%HiResBoundingBox: 0 0 100.5 50.2\n"), 2400)
        self.assertEqual(sources.eps_resolution(b"%%BoundingBox: (atend)\n"), 300)

    @skipUnless(sources.ghostscript(), "Ghostscript ist nicht installiert")
    def test_large_eps_page(self):
        eps = (b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 1191 1684\n"
               b"1 0 0 setrgbcolor 100 100 991 1484 rectfill\nshowpage\n")
        result = sources.convert(eps, "plakat.eps")
        self.assertEqual(max(result.size), sources.MAX_SIZE)

    @skipUnless(sources.ghostscript(), "Ghostscript ist nicht installiert")
    def test_eps(self):
        eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 50\n0 0 1 setrgbcolor 10 10 80 30 rectfill\nshowpage\n"
        result = sources.convert(eps, "logo.eps")
        self.assertEqual(result.mode, "RGBA")


class RenderTests(SimpleTestCase):
    def test_homography_maps_corners(self):
        source = [(0, 0), (10, 0), (10, 10), (0, 10)]
        target = [(5, 5), (30, 8), (28, 40), (2, 35)]
        h = render.homography(source, target)
        for (x, y), (u, v) in zip(source, target):
            w = h[6] * x + h[7] * y + 1
            self.assertAlmostEqual((h[0] * x + h[1] * y + h[2]) / w, u, places=6)
            self.assertAlmostEqual((h[3] * x + h[4] * y + h[5]) / w, v, places=6)

    def test_tint_keeps_alpha(self):
        image = Image.new("RGBA", (4, 4), (255, 255, 255, 128))
        tinted = render.tint(image, "#ff0000")
        self.assertEqual(tinted.getpixel((0, 0)), (255, 0, 0, 128))
        self.assertIs(render.tint(image, ""), image)

    def test_layer_lands_inside_its_corners(self):
        template = Image.new("RGB", (200, 200), "white")
        logo = Image.new("RGBA", (50, 50), (0, 0, 255, 255))
        for effect in Finishing.Effect.values:
            with self.subTest(effect=effect):
                result = render.render(template, [render.LayerSpec(logo, FULL, "", effect)], min_size=0)
                self.assertEqual(result.size, (200, 200))
                r, g, b = result.convert("RGB").getpixel((100, 100))
                self.assertGreater(b, r)
                self.assertEqual(result.convert("RGB").getpixel((10, 10)), (255, 255, 255))

    def test_effects_differ(self):
        template = Image.new("RGB", (200, 200), (200, 200, 200))
        logo = Image.new("RGBA", (80, 80), (200, 30, 30, 255))
        results = {
            effect: render.render(template, [render.LayerSpec(logo, FULL, "", effect)], min_size=0).convert("RGB").tobytes()
            for effect in Finishing.Effect.values
        }
        self.assertEqual(len(set(results.values())), len(results))

    def test_small_photo_is_enlarged(self):
        self.assertEqual(render.output_size((381, 482)), (1265, 1600))
        self.assertEqual(render.output_size((381, 482), 1200, 1200), (949, 1200))
        self.assertEqual(render.output_size((3000, 2000), 1200, 1200), (1200, 800))
        self.assertEqual(render.output_size((1800, 900)), (1800, 900))  # groß genug: bleibt

    def test_max_size_and_transparent_template(self):
        template = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
        result = render.render(template, [], max_size=100, min_size=0)
        self.assertEqual(result.size, (100, 50))
        self.assertEqual(result.convert("RGB").getpixel((50, 25)), (255, 255, 255))

    def test_text_source(self):
        with tempfile.NamedTemporaryFile(suffix=".ttf", delete=False) as handle:
            handle.write(ImageFont.load_default(20).font_bytes)
        try:
            image = render.text_source("Hallo", handle.name)
        finally:
            Path(handle.name).unlink()
        self.assertEqual(image.mode, "RGBA")
        self.assertGreater(image.width, image.height)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class DesignerTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            "admin@example.org", PASSWORD, email_verified_at=timezone.now(), role=User.Role.ADMIN, status=User.Status.ACTIVE
        )
        supplier = Supplier.objects.create(name="Sport GmbH")
        cls.product = Product.objects.create(name="Jacke", supplier=supplier, base_price=Decimal("40"))
        cls.other = Product.objects.create(name="Mütze", supplier=supplier, base_price=Decimal("10"))
        cls.embroidery = Finishing.objects.create(name="Bestickung", effect=Finishing.Effect.EMBROIDERY)
        cls.flock = Finishing.objects.create(name="Flock", effect=Finishing.Effect.FLOCK)
        ProductFinishing.objects.create(product=cls.product, finishing=cls.embroidery)
        cls.font = Font(name="Vereinsschrift")
        cls.font.file.save("schrift.ttf", ContentFile(ImageFont.load_default(20).font_bytes), save=False)
        cls.font.save()
        cls.motif = Motif(name="Vereinslogo")
        cls.motif.source.save("logo.svg", ContentFile(SVG), save=False)
        cls.motif.image.save("logo.png", ContentFile(sources.to_png_bytes(sources.convert(SVG, "logo.svg"))), save=False)
        cls.motif.save()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.admin)
        self.image = ProductImage(product=self.product, alt_text="Vorne")
        self.image.image.save("foto.jpg", ContentFile(image_bytes((300, 200), "#dddddd", "JPEG")), save=False)
        self.image.save()

    def url(self, suffix=""):
        return f"/manage/catalog/products/{self.product.pk}/images/{self.image.pk}/design/{suffix}"

    def post_json(self, path, payload):
        return self.client.post(path, json.dumps(payload), content_type="application/json")

    def center_pixel(self):
        """Rotanteil in der Bildmitte des Artikelbilds (Foto: 221, Logo: rot oder bestickt)."""
        self.image.refresh_from_db()
        with self.image.image.open("rb") as handle, Image.open(handle) as photo:
            return photo.convert("RGB").getpixel((photo.width // 2, photo.height // 2))[1]

    def motif_layer(self, **extra):
        return {"kind": "motif", "motif": self.motif.pk, "corners": FULL, "visible": True, **extra}

    def text_layer(self, **extra):
        return {"kind": "text", "text": "TSV", "font": self.font.pk, "corners": FULL, "visible": True, **extra}


class ParseLayerTests(DesignerTestCase):
    def test_valid_layers(self):
        values = services.parse_layers(
            {"layers": [
                self.motif_layer(color="#FF0000", cmyk="0 100 100 0"),
                self.text_layer(text="  TSV   Muster  "),
            ]},
            self.product,
        )
        self.assertEqual(values[0]["color"], "#ff0000")
        self.assertEqual(values[0]["cmyk"], "0/100/100/0")
        self.assertNotIn("finishing", values[0])  # legt der Artikel fest
        self.assertEqual(values[1]["text"], "TSV Muster")
        self.assertEqual(values[1]["color"], "#000000")  # Text ist immer einfarbig
        self.assertEqual([v["sort_order"] for v in values], [1, 2])

    def test_invalid_layers(self):
        cases = [
            None,
            {"layers": "x"},
            {"layers": [self.motif_layer(corners=[[0, 0], [1, 0], [1, 1]])]},
            {"layers": [self.motif_layer(corners=[[0, 0], [1, 0], [1, 1], [0, 99]])]},
            {"layers": [self.motif_layer(corners=[[0, 0], [1, 0], [1, 1], ["a", 0]])]},
            {"layers": [self.motif_layer(motif=999999)]},
            {"layers": [self.text_layer(text="   ")]},
            {"layers": [self.text_layer(font=999999)]},
            {"layers": [self.motif_layer(kind="video")]},
            {"layers": [self.motif_layer(color="red")]},
            {"layers": [self.motif_layer(color="#ff0000", cmyk="1/2/3")]},
            {"layers": [self.motif_layer()] * (services.MAX_LAYERS + 1)},
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                services.parse_layers(payload, self.product)


class DesignFlowTests(DesignerTestCase):
    def test_start_keeps_photo_as_template(self):
        original = self.image.image.name
        response = self.client.post(self.url("start/"))
        self.assertRedirects(response, self.url(), fetch_redirect_response=False)
        design = Design.objects.get(image=self.image)
        self.assertTrue(design.template)
        self.image.refresh_from_db()
        self.assertEqual(self.image.image.name, original)
        # Ein zweiter Klick legt kein weiteres Design an.
        self.client.post(self.url("start/"))
        self.assertEqual(Design.objects.count(), 1)

    def test_editor_page(self):
        self.client.post(self.url("start/"))
        response = self.client.get(self.url())
        self.assertContains(response, 'id="designer-data"')
        data = response.context["data"]
        self.assertEqual((data["template"]["width"], data["template"]["height"]), (300, 200))
        self.assertEqual([m["name"] for m in data["motifs"]], ["Vereinslogo"])
        self.assertNotIn("finishings", data)
        self.assertEqual(data["palette"], [])

        from catalog.models import Color, ColorShade
        gold = Color.objects.create(name="Gold", hex="#d4a72c")
        ColorShade.objects.create(color=gold, finishing=self.embroidery, cmyk="0/21/79/17", code="Madeira 1024")
        data = self.client.get(self.url()).context["data"]
        self.assertEqual(data["palette"], [
            {"id": gold.pk, "name": "Gold", "hex": "#d4a72c", "cmyk": "0/21/79/17", "code": "Madeira 1024"},
        ])
        # Farben, die eine Veredelung des Artikels nicht hat, bietet der Designer nicht an
        ProductFinishing.objects.create(product=self.product, finishing=self.flock, sort_order=1)
        self.assertEqual(self.client.get(self.url()).context["data"]["palette"], [])
        self.assertContains(response, "Das Bild zeigt die Veredelung des Artikels: <strong>Bestickung</strong>")

    def test_editor_without_design_is_404(self):
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_image_of_other_product_is_404(self):
        url = f"/manage/catalog/products/{self.other.pk}/images/{self.image.pk}/design/start/"
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_save_replaces_product_image(self):
        self.client.post(self.url("start/"))
        response = self.post_json(self.url("save/"), {"layers": [
            self.motif_layer(), self.text_layer(color="#00ff00"),
        ]})
        self.assertEqual(response.status_code, 200)
        self.image.refresh_from_db()
        self.assertNotEqual(self.image.image.name, Design.objects.get(image=self.image).template.name)
        design = Design.objects.get(image=self.image)
        self.assertEqual(design.layers.count(), 2)
        with self.image.image.open("rb") as handle, Image.open(handle) as result:
            self.assertEqual(result.size, (1600, 1067))  # kleines Foto vergrößert
            self.assertNotEqual(result.convert("RGB").getpixel((800, 533)), (221, 221, 221))
        # Erneut speichern ersetzt die Ebenen.
        self.post_json(self.url("save/"), {"layers": [self.text_layer()]})
        self.assertEqual(list(design.layers.values_list("kind", flat=True)), [Layer.Kind.TEXT])

    def test_effect_comes_from_product_finishing(self):
        self.assertEqual(services.effect_for(self.product), Finishing.Effect.EMBROIDERY)
        self.assertEqual(services.effect_for(self.other), Finishing.Effect.PRINT)  # ohne Veredelung: Druck
        ProductFinishing.objects.create(product=self.other, finishing=self.flock, sort_order=1)
        ProductFinishing.objects.create(product=self.other, finishing=self.embroidery, sort_order=0)
        self.assertEqual(services.product_finishing(self.other), self.embroidery)  # die erste zählt

    def test_changing_product_finishing_regenerates_images(self):
        self.client.post(self.url("start/"))
        self.post_json(self.url("save/"), {"layers": [self.motif_layer()]})
        self.image.refresh_from_db()
        embroidered = self.image.image.name
        choice = self.product.finishings.get()
        data = {
            "finishings-TOTAL_FORMS": "1", "finishings-INITIAL_FORMS": "1",
            "finishings-0-id": choice.pk, "finishings-0-finishing": self.flock.pk, "finishings-0-surcharge": "0",
            "finishings-0-personalization_surcharge": "0", "finishings-0-sort_order": "0",
        }
        response = self.client.post(f"/manage/catalog/products/{self.product.pk}/finishings/", data, follow=True)
        self.assertContains(response, "1 Designbild neu erzeugt.")
        self.image.refresh_from_db()
        self.assertNotEqual(self.image.image.name, embroidered)
        # Unverändert gespeichert: nichts neu erzeugen
        data["finishings-0-surcharge"] = "1.00"
        response = self.client.post(f"/manage/catalog/products/{self.product.pk}/finishings/", data, follow=True)
        self.assertNotContains(response, "neu erzeugt")

    def test_changing_finishing_effect_regenerates_images(self):
        self.client.post(self.url("start/"))
        self.post_json(self.url("save/"), {"layers": [self.motif_layer()]})
        data = {"name": "Bestickung", "effect": Finishing.Effect.FLEX, "sort_order": 0}
        response = self.client.post(f"/manage/catalog/finishings/{self.embroidery.pk}/", data, follow=True)
        self.assertContains(response, "1 Designbild neu erzeugt.")
        data["name"] = "Stick"  # nur umbenannt: nichts neu erzeugen
        response = self.client.post(f"/manage/catalog/finishings/{self.embroidery.pk}/", data, follow=True)
        self.assertNotContains(response, "neu erzeugt")

    def test_save_without_visible_layer_shows_photo_again(self):
        self.client.post(self.url("start/"))
        self.post_json(self.url("save/"), {"layers": [self.motif_layer()]})
        self.post_json(self.url("save/"), {"layers": [self.motif_layer(visible=False)]})
        self.assertEqual(self.center_pixel() // 8, 221 // 8)

    def test_save_rejects_invalid_layers(self):
        self.client.post(self.url("start/"))
        response = self.post_json(self.url("save/"), {"layers": [self.motif_layer(motif=999999)]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Ebene 1", response.json()["error"])
        response = self.client.post(self.url("save/"), "kein json", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_preview(self):
        self.client.post(self.url("start/"))
        response = self.post_json(self.url("preview.jpg"), {"layers": [self.motif_layer()]})
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(response.content)).size, (1200, 800))
        self.assertEqual(Design.objects.get(image=self.image).layers.count(), 0)  # nichts gespeichert

    def test_remove_restores_photo(self):
        self.client.post(self.url("start/"))
        self.post_json(self.url("save/"), {"layers": [self.motif_layer()]})
        response = self.client.post(self.url("remove/"))
        self.assertRedirects(
            response, f"/manage/catalog/products/{self.product.pk}/images/", fetch_redirect_response=False
        )
        self.assertFalse(Design.objects.exists())
        self.assertEqual(self.center_pixel() // 8, 221 // 8)

    def test_source_endpoint(self):
        response = self.client.get("/manage/catalog/designer/source.png", {"motif": self.motif.pk, "color": "#00ff00"})
        self.assertEqual(response["Content-Type"], "image/png")
        image = Image.open(io.BytesIO(response.content))
        self.assertEqual(image.getpixel((image.width // 2, image.height // 2))[:3], (0, 255, 0))
        response = self.client.get("/manage/catalog/designer/source.png", {"font": self.font.pk, "text": "TSV"})
        self.assertEqual(response.status_code, 200)
        for params in ({"motif": "x"}, {"motif": self.motif.pk, "color": "grün"}):
            self.assertEqual(self.client.get("/manage/catalog/designer/source.png", params).status_code, 400)

    def test_requires_admin(self):
        self.client.logout()
        response = self.client.get("/manage/catalog/designer/source.png", {"motif": self.motif.pk})
        self.assertEqual(response.status_code, 302)

    def test_product_page_offers_designer(self):
        response = self.client.get(f"/manage/catalog/products/{self.product.pk}/images/")
        self.assertContains(response, "Design gestalten")
        self.client.post(self.url("start/"))
        response = self.client.get(f"/manage/catalog/products/{self.product.pk}/images/")
        self.assertContains(response, "Design bearbeiten")



class StandardizeLegacyDesignTests(DesignerTestCase):
    def test_command_standardizes_template_and_moves_layers(self):
        design = services.start_design(self.image)
        services.save_design(design, services.parse_layers({"layers": [self.motif_layer()]}, self.product))
        photo = design.template.name
        with self.captureOnCommitCallbacks(execute=True):
            call_command("standardize_images", stdout=io.StringIO())
        design.refresh_from_db()
        self.image.refresh_from_db()
        self.assertTrue(self.image.original)
        self.assertNotEqual(design.template.name, photo)
        with design.template.open("rb") as handle, Image.open(handle) as template:
            self.assertEqual(template.size, (1600, 1600))  # einfarbiges Foto 300×200: aufgefüllt auf 330, vergrößert
        # Ecke (0.25, 0.25) auf 300×200 liegt im Quadrat 330×330 bei (75 + 15, 50 + 65)
        self.assertEqual(design.layers.get().corners[0], [round(90 / 330, 5), round(115 / 330, 5)])
        with self.image.image.open("rb") as handle, Image.open(handle) as result:
            self.assertEqual(result.width, result.height)  # gestaltetes Bild neu erzeugt

class MotifAdminTests(DesignerTestCase):
    def test_list(self):
        response = self.client.get("/manage/catalog/motifs/")
        self.assertContains(response, "Vereinslogo")
        # Reiter unter „Katalog“, kein eigener Menüpunkt
        self.assertContains(response, '<a href="/manage/catalog/motifs/" class="active">Motive</a>', html=True)
        self.assertContains(response, ">Veredelungen</a>")
        self.assertNotContains(response, "Motive</a>\n  <a href=\"/manage/catalog/finishings/\"")

    def test_upload_svg(self):
        upload = SimpleUploadedFile("wappen.svg", SVG, content_type="image/svg+xml")
        response = self.client.post("/manage/catalog/motifs/new/", {"name": "Wappen", "source": upload})
        self.assertRedirects(response, "/manage/catalog/motifs/", fetch_redirect_response=False)
        motif = Motif.objects.get(name="Wappen")
        self.assertTrue(motif.source.name.endswith(".svg"))
        with motif.image.open("rb") as handle, Image.open(handle) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.mode, "RGBA")

    def test_jpg_needs_background_removal(self):
        upload = SimpleUploadedFile("logo.jpg", logo_on_white(), content_type="image/jpeg")
        response = self.client.post("/manage/catalog/motifs/new/", {"name": "Foto", "source": upload})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Motif.objects.filter(name="Foto").exists())
        upload = SimpleUploadedFile("logo.jpg", logo_on_white(), content_type="image/jpeg")
        self.client.post("/manage/catalog/motifs/new/", {"name": "Foto", "source": upload, "remove_background": "on"})
        self.assertTrue(Motif.objects.filter(name="Foto").exists())

    def test_toggle_background_removal_converts_again(self):
        upload = SimpleUploadedFile("logo.png", logo_on_white("PNG"), content_type="image/png")
        self.client.post("/manage/catalog/motifs/new/", {"name": "Ring", "source": upload})
        motif = Motif.objects.get(name="Ring")
        before = motif.image.name
        response = self.client.post(f"/manage/catalog/motifs/{motif.pk}/", {"name": "Ring", "remove_background": "on"})
        self.assertRedirects(response, "/manage/catalog/motifs/", fetch_redirect_response=False)
        motif.refresh_from_db()
        self.assertNotEqual(motif.image.name, before)
        with motif.image.open("rb") as handle, Image.open(handle) as image:
            self.assertEqual(image.getpixel((0, 0))[3], 0)

    def test_used_motif_cannot_be_deleted(self):
        self.client.post(self.url("start/"))
        self.post_json(self.url("save/"), {"layers": [self.motif_layer()]})
        self.client.post(f"/manage/catalog/motifs/{self.motif.pk}/delete/")
        self.assertTrue(Motif.objects.filter(pk=self.motif.pk).exists())

    def test_delete_unused_motif(self):
        response = self.client.post(f"/manage/catalog/motifs/{self.motif.pk}/delete/")
        self.assertRedirects(response, "/manage/catalog/motifs/", fetch_redirect_response=False)
        self.assertFalse(Motif.objects.exists())


class MultipleFinishingTests(DesignerTestCase):
    """Artikel mit mehreren Veredelungen: ein Bild je Veredelung, Shop und Name passen sich an."""

    def setUp(self):
        super().setUp()
        self.first = self.product.finishings.get()  # Bestickung
        self.second = ProductFinishing.objects.create(product=self.product, finishing=self.flock, sort_order=1)
        self.client.post(self.url("start/"))
        self.post_json(self.url("save/"), {"layers": [self.motif_layer()]})
        self.image.refresh_from_db()

    def read(self, field_file):
        with field_file.open("rb") as handle:
            return handle.read()

    def test_one_image_per_finishing(self):
        variant = FinishingImage.objects.get(product_image=self.image)
        self.assertEqual(variant.finishing, self.second)
        self.assertNotEqual(self.read(variant.image), self.read(self.image.image))  # Flock sieht anders aus als Stick
        self.assertTrue(variant.small_url.endswith(".w480.webp"))

    def test_same_effect_is_rendered_once_and_stale_variants_go(self):
        self.second.finishing = Finishing.objects.create(name="Stick fein", effect=Finishing.Effect.EMBROIDERY)
        self.second.save()
        services.regenerate_product(self.product)
        variant = FinishingImage.objects.get(product_image=self.image)
        self.assertEqual(self.read(variant.image), self.read(self.image.image))
        self.second.delete()
        self.assertFalse(FinishingImage.objects.exists())

    def test_palette_color_change_regenerates_all_images(self):
        from catalog.models import Color, ColorShade

        red = Color.objects.create(name="Vereinsrot", hex="#cc0000")
        first = ColorShade.objects.create(color=red, finishing=self.embroidery, code="Madeira 1147")
        second = ColorShade.objects.create(color=red, finishing=self.flock)
        self.post_json(self.url("save/"), {"layers": [self.motif_layer(color="#123456", paletteColor=red.pk)]})
        layer = Layer.objects.get()
        self.assertEqual((layer.palette_color, layer.color), (red, "#cc0000"))  # Bildschirmfarbe der Palette

        response = self.client.post(f"/manage/catalog/colors/{red.pk}/", {
            "name": "Vereinsrot", "hex": "#00aa00", "sort_order": "0",
            "rows-TOTAL_FORMS": "2", "rows-INITIAL_FORMS": "2",
            "rows-0-id": first.pk, "rows-0-finishing": self.embroidery.pk, "rows-0-cmyk": "", "rows-0-code": "Madeira 1147",
            "rows-1-id": second.pk, "rows-1-finishing": self.flock.pk, "rows-1-cmyk": "", "rows-1-code": "",
        }, follow=True)
        self.assertContains(response, "1 Designbild neu erzeugt.")
        self.image.refresh_from_db()
        variant = FinishingImage.objects.get(product_image=self.image)
        center = lambda im: im.getpixel((im.width // 2, im.height // 2))  # noqa: E731
        for field_file in (self.image.image, variant.image):
            pixel = center(Image.open(io.BytesIO(self.read(field_file))).convert("RGB"))
            self.assertGreater(pixel[1], pixel[0])  # jetzt grün, bei beiden Veredelungen

    def test_unknown_palette_color_rejected(self):
        response = self.post_json(self.url("save/"), {"layers": [self.motif_layer(color="#cc0000", paletteColor=999)]})
        self.assertContains(response, "Farbe nicht in der Palette", status_code=400)

    def test_removing_second_finishing_in_backoffice(self):
        data = {
            "finishings-TOTAL_FORMS": "2", "finishings-INITIAL_FORMS": "2",
            "finishings-0-id": self.first.pk, "finishings-0-finishing": self.embroidery.pk,
            "finishings-0-surcharge": "0", "finishings-0-personalization_surcharge": "0", "finishings-0-sort_order": "0",
            "finishings-1-id": self.second.pk, "finishings-1-finishing": self.flock.pk,
            "finishings-1-surcharge": "0", "finishings-1-personalization_surcharge": "0", "finishings-1-sort_order": "1",
            "finishings-1-DELETE": "on",
        }
        response = self.client.post(f"/manage/catalog/products/{self.product.pk}/finishings/", data, follow=True)
        self.assertContains(response, "1 Designbild neu erzeugt.")
        self.assertFalse(FinishingImage.objects.exists())

    def test_swapping_order_regenerates(self):
        before = self.read(self.image.image)
        self.first.sort_order, self.second.sort_order = 1, 0
        self.first.save()
        self.second.save()
        services.regenerate_product(self.product)
        self.image.refresh_from_db()
        self.assertNotEqual(self.read(self.image.image), before)  # Artikelbild zeigt jetzt Flock
        self.assertEqual(FinishingImage.objects.get().finishing, self.first)

    def test_remove_design_drops_variants(self):
        self.client.post(self.url("remove/"))
        self.assertFalse(FinishingImage.objects.exists())

    def test_hidden_layers_drop_variants(self):
        self.post_json(self.url("save/"), {"layers": [self.motif_layer(visible=False)]})
        self.assertFalse(FinishingImage.objects.exists())

    def test_shop_data(self):
        data = catalog_data(self.product)
        entry = data["images"][0]
        self.assertEqual(entry["key"], self.image.pk)
        self.assertEqual(list(entry["variants"]), [str(self.second.pk)])
        self.assertEqual([f["effect"] for f in data["finishings"]], ["embroidery", "flock"])
        chosen = with_finishing(data["images"], self.second.pk)[0]
        self.assertEqual(chosen["url"], entry["variants"][str(self.second.pk)]["url"])
        self.assertEqual(with_finishing(data["images"], self.first.pk)[0]["url"], entry["url"])
        self.assertEqual(with_finishing(data["images"], None)[0]["url"], entry["url"])

    def test_product_page(self):
        response = self.client.get(f"/products/{self.product.pk}/")
        self.assertEqual(response.status_code, 200)
        variant = FinishingImage.objects.get()
        self.assertContains(response, variant.large_url)  # in den Daten für den Browser
        self.assertContains(response, f'data-gallery-thumb="{self.image.pk}"', count=0)  # nur ein Bild: keine Leiste
        self.assertContains(response, f'src="{self.image.large_url}"')  # ohne Wahl: erste Veredelung
        self.assertContains(response, f'data-zoom="{self.image.image.url}"')  # Lupe: volle Auflösung
        entry = response.context["data"]["images"][0]
        self.assertEqual(entry["variants"][str(self.second.pk)]["zoom"], variant.image.url)

    def test_personalized_image_follows_finishing(self):
        field = PersonalizationField.objects.create(product=self.product, label="Name")
        services.add_personalization_layer(self.image, field, self.font, (20, 40, 60, 10))
        first = services.personalized_image(self.product, [], {field.pk: "TIM"}, self.first.pk)
        second = services.personalized_image(self.product, [], {field.pk: "TIM"}, self.second.pk)
        self.assertTrue(first.startswith(b"\xff\xd8"))
        self.assertNotEqual(first, second)
        self.assertIsNone(services.personalized_image(self.product, [], {}))

    def test_editor_preview_per_finishing(self):
        response = self.client.get(self.url())
        self.assertContains(response, "data-preview-finishing")
        first = self.post_json(self.url("preview.jpg"), {"layers": [self.motif_layer()]}).content
        second = self.post_json(self.url("preview.jpg"), {"layers": [self.motif_layer()], "finishing": self.second.pk}).content
        self.assertNotEqual(first, second)


class PersonalizationLayerTests(DesignerTestCase):
    """Personalisierbarer Text: Ebene im Designer, mit einem Feld des Artikels verknüpft."""

    def setUp(self):
        super().setUp()
        self.field = PersonalizationField.objects.create(product=self.product, label="Name")

    def test_save_links_layer_and_keeps_it_off_the_product_image(self):
        before = self.center_pixel()
        self.client.post(self.url("start/"))
        response = self.post_json(self.url("save/"), {"layers": [self.text_layer(personalization=self.field.pk)]})
        self.assertEqual(response.status_code, 200)
        layer = Layer.objects.get()
        self.assertEqual(layer.personalization, self.field)
        self.assertEqual(self.center_pixel(), before)  # Artikelbilder zeigen keine Namen

    def test_field_of_other_product_rejected(self):
        other = PersonalizationField.objects.create(product=self.other, label="Name")
        with self.assertRaises(ValidationError):
            services.parse_layers({"layers": [self.text_layer(personalization=other.pk)]}, self.product)

    def test_create_personalization_from_designer(self):
        response = self.post_json(f"/manage/catalog/products/{self.product.pk}/designer/personalization/", {"label": "Nummer"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["label"], "Nummer")
        self.assertTrue(self.product.personalization_fields.filter(label="Nummer").exists())
        response = self.post_json(f"/manage/catalog/products/{self.product.pk}/designer/personalization/", {"label": ""})
        self.assertEqual(response.status_code, 400)

    def test_name_keeps_height_and_grows_in_width(self):
        layer = services.add_personalization_layer(self.image, self.field, self.font, (20, 40, 60, 10))
        values = services.saved_values(layer.design)
        (short,) = services.specs_for(values, personal={self.field.pk: "AB"})
        (long,) = services.specs_for(values, personal={self.field.pk: "ABCDEFGHIJKLMNOP"})
        height = lambda corners: corners[3][1] - corners[0][1]
        width = lambda corners: corners[1][0] - corners[0][0]
        self.assertAlmostEqual(height(short.corners), height(long.corners), places=3)
        self.assertGreater(width(long.corners), width(short.corners))
        self.assertEqual(services.specs_for(values), [])  # ohne Eingabe kein Text

    def test_overview_warns_about_unused_field(self):
        (entry,) = services.personalization_overview(self.product)
        self.assertTrue(entry["warnings"])
        services.add_personalization_layer(self.image, self.field, self.font, (20, 40, 60, 10))
        (entry,) = services.personalization_overview(self.product)
        self.assertEqual(len(entry["images"]), 1)
