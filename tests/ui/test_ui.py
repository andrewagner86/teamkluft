from django import forms
from django.template import Context, Template, TemplateSyntaxError
from django.template.loader import render_to_string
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


class FormFieldsTests(SimpleTestCase):
    class ExampleForm(forms.Form):
        name = forms.CharField(label="Name")
        phone = forms.CharField(label="Telefon", required=False)
        privacy = forms.BooleanField(label="Gelesen")

    def test_required_fields_are_marked(self):
        html = render_to_string("includes/form_fields.html", {"form": self.ExampleForm()})
        mark = '&nbsp;<span class="required-mark" title="Pflichtfeld">*</span>'
        self.assertIn(f"Name{mark}</label>", html)
        self.assertIn(f"Gelesen{mark}</span></label>", html)
        self.assertIn(">Telefon</label>", html)
        self.assertEqual(html.count("field-optional"), 1)
        self.assertNotIn("(optional)", html)
        self.assertIn("* Pflichtfeld", html)

    def test_yes_no_field_is_a_switch(self):
        class SwitchForm(forms.Form):
            active = forms.BooleanField(label="aktiv", required=False, initial=True)

        html = render_to_string("includes/form_fields.html", {"form": SwitchForm()})
        self.assertIn('<label for="id_active">Aktiv</label>', html)
        self.assertIn('class="switch"', html)
        self.assertIn('role="switch"', html)
        self.assertIn(" checked", html)
        # Zustimmungen (Pflicht) bleiben Checkboxen
        html = render_to_string("includes/form_fields.html", {"form": self.ExampleForm()})
        self.assertNotIn("switch", html)
