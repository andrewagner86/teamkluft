from django.template import Context, Template, TemplateSyntaxError
from django.test import SimpleTestCase

from ui.icons import ICONS


class IconTagTests(SimpleTestCase):
    def render(self, source):
        return Template(source).render(Context())

    def test_decorative_icon_is_hidden_from_screen_readers(self):
        html = self.render('{% icon "cart-outline" %}')
        self.assertIn('class="icon"', html)
        self.assertIn('aria-hidden="true"', html)
        self.assertIn(ICONS["cart-outline"], html)

    def test_icon_with_label(self):
        html = self.render('{% icon "menu" label="Menü" css="big" %}')
        self.assertIn('role="img" aria-label="Menü"', html)
        self.assertIn('class="icon big"', html)
        self.assertNotIn("aria-hidden", html)

    def test_unknown_icon_fails_loudly(self):
        with self.assertRaisesMessage(TemplateSyntaxError, "Unbekanntes Icon „gibtsnicht“"):
            self.render('{% icon "gibtsnicht" %}')

    def test_all_icons_are_paths(self):
        for name, path in ICONS.items():
            self.assertRegex(path, r"^M[0-9.,\sA-Za-z-]+$", name)
