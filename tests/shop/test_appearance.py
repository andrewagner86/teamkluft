import shutil
import tempfile
from io import BytesIO, StringIO
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from PIL import Image

from shop.models import ShopSettings, text_color_on
from tests.backoffice.base import BackofficeTestCase

MEDIA_ROOT = tempfile.mkdtemp(prefix="teamkluft-test-media-")


def png(size=(1200, 600), box=(300, 200, 900, 400), name="logo.png"):
    """Transparentes Bild mit rotem Rechteck in der Mitte."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste((200, 0, 0, 255), box)
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


class TextColorTests(SimpleTestCase):
    def test_readable_text_color(self):
        self.assertEqual(text_color_on("#1f4e8c"), "#ffffff")  # dunkelblau
        self.assertEqual(text_color_on("#ffd400"), "#111111")  # gelb
        self.assertEqual(text_color_on("#ffffff"), "#111111")
        self.assertEqual(text_color_on("#000000"), "#ffffff")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class AppearanceTestCase(BackofficeTestCase):
    """Angemeldet als Admin, Uploads in einem temporären Ordner."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.client.force_login(self.admin)

    def save(self, **data):
        payload = {"name": "Verein A", "brand_color": "#1f4e8c", "header_color": "", "theme": "auto",
                   "show_name_with_logo": "on", "font": "system", "logo_size": "medium", **data}
        return self.post("/manage/settings/", payload)


class AppearanceSettingsTests(AppearanceTestCase):
    def test_colors_end_up_in_every_page(self):
        response = self.save(brand_color="#FFD400", header_color="#222222", theme="dark")
        self.assertRedirects(response, "/manage/settings/", fetch_redirect_response=False)
        shop = ShopSettings.load()
        self.assertEqual((shop.brand_color, shop.header_color, shop.theme), ("#ffd400", "#222222", "dark"))
        home = self.get("/")
        self.assertContains(home, '<html lang="de" data-theme="dark" class="">', html=False)
        self.assertContains(home, "--brand: #ffd400; --on-brand: #111111; --header-bg: #222222; --on-header: #ffffff;")
        self.assertContains(home, "js/theme.js")

    def test_header_uses_brand_color_when_empty(self):
        self.save(brand_color="#0a7d32")
        self.assertContains(self.get("/"), "--header-bg: #0a7d32;")

    def test_invalid_color_is_rejected(self):
        response = self.save(brand_color="rot")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "#RRGGBB")
        self.assertEqual(ShopSettings.load().brand_color, "#1f4e8c")

    def test_settings_page_is_grouped_with_preview(self):
        response = self.get("/manage/settings/")
        for text in ("Allgemein", "Erscheinungsbild", "Rechtliches", "data-header-preview", 'type="color"', "js/appearance.js"):
            self.assertContains(response, text)
        self.assertContains(response, 'enctype="multipart/form-data"')

    def test_logo_is_trimmed_scaled_and_shown(self):
        self.save(logo=png())
        shop = ShopSettings.load()
        self.assertTrue(shop.logo.name.startswith("branding/") and shop.logo.name.endswith(".png"))
        with Image.open(shop.logo.path) as image:
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.size, (600, 200))  # durchsichtiger Rand abgeschnitten, passt schon in 960×240
        home = self.get("/")
        self.assertContains(home, f'class="brand-logo logo-medium" src="{shop.logo.url}" alt=""')
        self.assertContains(home, '<span class="brand-name">Verein A</span>', html=False)

    def test_logo_without_name(self):
        self.save(logo=png(), show_name_with_logo="")
        home = self.get("/")
        self.assertContains(home, 'alt="Verein A"')
        self.assertNotContains(home, 'class="brand-name"')

    def test_large_logo_is_scaled_down(self):
        self.save(logo=png(size=(4000, 2000), box=(0, 0, 4000, 2000)))
        with Image.open(ShopSettings.load().logo.path) as image:
            self.assertEqual(image.size, (480, 240))

    def test_replaced_and_removed_logos_are_deleted(self):
        self.save(logo=png())
        first = Path(ShopSettings.load().logo.path)
        self.save(logo=png(name="neu.png"))
        second = Path(ShopSettings.load().logo.path)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.save(**{"logo-clear": "on"})
        self.assertFalse(ShopSettings.load().logo)
        self.assertFalse(second.exists())

    def test_non_image_is_rejected(self):
        fake = SimpleUploadedFile("logo.png", b"kein Bild", content_type="image/png")
        response = self.save(logo=fake)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ShopSettings.load().logo)

    def test_logo_visible_when_logged_out(self):
        self.save(logo=png())
        self.client.logout()
        login = self.client.get("/account/login/")
        self.assertContains(login, "brand-logo")
        self.assertEqual(self.client.get(ShopSettings.load().logo.url).status_code, 200)


class FaviconTests(AppearanceTestCase):
    """Favicon und Home-Bildschirm-Icon aus dem Logo."""

    def test_icons_are_created_from_the_logo(self):
        self.save(logo=png(), header_color="#0b3d2e")  # breites Logo 600×200
        shop = ShopSettings.load()
        with Image.open(shop.favicon.path) as icon:
            self.assertEqual((icon.size, icon.mode), ((192, 192), "RGBA"))
            self.assertEqual(icon.getpixel((0, 0))[3], 0)        # oben transparent: Logo mittig, nicht beschnitten
            self.assertEqual(icon.getpixel((96, 96))[:3], (200, 0, 0))
        with Image.open(shop.touch_icon.path) as icon:
            self.assertEqual((icon.size, icon.mode), ((180, 180), "RGB"))
            self.assertEqual(icon.getpixel((2, 2)), (0x0b, 0x3d, 0x2e))  # Kopfzeilenfarbe statt Transparenz
        home = self.get("/")
        self.assertContains(home, f'<link rel="icon" type="image/png" sizes="192x192" href="{shop.favicon.url}">', html=False)
        self.assertContains(home, f'<link rel="apple-touch-icon" href="{shop.touch_icon.url}">', html=False)
        self.assertRedirects(self.client.get("/favicon.ico"), shop.favicon.url, fetch_redirect_response=False)

    def test_without_logo_there_is_no_favicon(self):
        self.assertNotContains(self.get("/"), 'rel="icon"')
        self.assertEqual(self.client.get("/favicon.ico").status_code, 404)

    def test_icons_follow_logo_and_header_color(self):
        self.save(logo=png())
        first = ShopSettings.load()
        self.save()  # nichts geändert: Icons bleiben
        self.assertEqual(ShopSettings.load().favicon.name, first.favicon.name)
        self.save(header_color="#222222")  # Hintergrund des Home-Bildschirm-Icons ändert sich
        second = ShopSettings.load()
        self.assertNotEqual(second.touch_icon.name, first.touch_icon.name)
        self.assertFalse(Path(first.touch_icon.path).exists())
        self.save(**{"logo-clear": "on"})
        third = ShopSettings.load()
        self.assertFalse(third.favicon or third.touch_icon)
        self.assertFalse(Path(second.favicon.path).exists() or Path(second.touch_icon.path).exists())

    def test_command_fills_in_missing_icons(self):
        shop = ShopSettings.load()
        shop.logo.save("logo.png", png(), save=True)  # z. B. aus einer Version vor den Icons
        self.assertFalse(shop.favicon)
        out = StringIO()
        call_command("refresh_icons", stdout=out)
        self.assertIn("erzeugt", out.getvalue())
        self.assertTrue(ShopSettings.load().favicon)
        call_command("refresh_icons", stdout=(out := StringIO()))
        self.assertEqual(out.getvalue(), "")  # schon aktuell

    def test_command_survives_a_missing_logo_file(self):
        shop = ShopSettings.load()
        shop.logo.save("logo.png", png(), save=True)
        Path(shop.logo.path).unlink()
        err = StringIO()
        call_command("refresh_icons", stdout=StringIO(), stderr=err)
        self.assertIn("nicht erzeugt", err.getvalue())


class AccentFontFooterTests(AppearanceTestCase):
    """Akzentfarbe, Fußzeilenfarbe, Schrift, Logogröße und Fußzeileninhalt."""

    def test_club_look(self):
        # Werte der Vereinswebseite (Kirmesverein): Grau, Neongrün, Dunkelgrau, Nunito
        response = self.save(brand_color="#707070", header_color="#707070", accent_color="#A7FD1D",
                             footer_color="#404040", font="nunito")
        self.assertRedirects(response, "/manage/settings/", fetch_redirect_response=False)
        home = self.get("/")
        self.assertContains(home, 'class="has-accent has-footer-color"')
        self.assertContains(home, "--accent: #a7fd1d; --on-accent: #111111; --footer-bg: #404040; --on-footer: #ffffff;")
        self.assertContains(home, '--font: "Nunito", system-ui')
        self.assertContains(home, "css/fonts.css")

    def test_plain_defaults(self):
        home = self.get("/")
        self.assertContains(home, '<html lang="de" data-theme="auto" class="">', html=False)
        self.assertNotContains(home, "--accent:")
        self.assertNotContains(home, "--footer-bg:")
        self.assertNotContains(home, "css/fonts.css")  # Systemschrift: keine Schriftdateien laden
        self.assertNotContains(home, 'class="footer-main"')

    def test_invalid_values_are_rejected(self):
        response = self.save(accent_color="grün", font="comic-sans", website_url="keine-url")
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertEqual(set(form.errors), {"accent_color", "font", "website_url"})

    def test_footer_content(self):
        ShopSettings.objects.filter(pk=1).update(contact_email="vorstand@verein.example")
        self.save(address="Kirmesverein e. V.\nHauptstraße 1\n07950 Wallrabs",
                  website_url="https://verein.example/", instagram_url="https://www.instagram.com/verein/")
        home = self.get("/")
        self.assertContains(home, 'class="footer-main"')
        self.assertContains(home, "Kirmesverein e. V.<br>Hauptstraße 1<br>07950 Wallrabs")
        self.assertContains(home, '<a href="https://verein.example/" target="_blank" rel="noopener" title="Webseite">', html=False)
        self.assertContains(home, 'aria-label="Instagram"')
        self.assertNotContains(home, 'title="Facebook"')
        self.assertNotContains(home, "mailto:")  # E-Mail nur, wenn ausdrücklich gewünscht
        self.save(show_email_in_footer="on", contact_email="vorstand@verein.example")
        self.assertContains(self.get("/"), 'href="mailto:vorstand@verein.example"')

    def test_footer_without_content_keeps_legal_links(self):
        home = self.get("/")
        self.assertContains(home, 'class="footer-bottom"')
        self.assertContains(home, "/imprint/")

    def test_logo_size(self):
        self.save(logo=png(), logo_size="large")
        self.assertContains(self.get("/"), 'class="brand-logo logo-large"')

    def test_settings_page_has_footer_section_and_preview(self):
        response = self.get("/manage/settings/")
        for text in ("Fußzeile", "Akzentfarbe", "Schrift", "Größe des Logos", "data-footer-preview", 'id="font-stacks"'):
            self.assertContains(response, text)
        # Schriftnamen im style-Attribut escaped, damit das Attribut nicht vorzeitig endet
        self.save(font="open-sans")
        self.assertContains(self.get("/manage/settings/"), "font-family: &quot;Open Sans&quot;")
