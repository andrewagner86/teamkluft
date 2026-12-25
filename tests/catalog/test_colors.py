from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from catalog.colors import cmyk_label, cmyk_to_hex, format_cmyk, parse_cmyk


class CmykTests(SimpleTestCase):
    def test_parse_common_notations(self):
        for value in ("0/40/100/0", "0 40 100 0", "0,40,100,0", "C0 M40 Y100 K0", "c:0 m:40 y:100 k:0", "0% 40% 100% 0%",
                      "0/40.4/100/0"):
            with self.subTest(value=value):
                self.assertEqual(parse_cmyk(value), (0, 40, 100, 0))

    def test_empty(self):
        self.assertIsNone(parse_cmyk("  "))
        self.assertEqual(format_cmyk(None), "")
        self.assertEqual(cmyk_label(""), "")

    def test_invalid(self):
        for value in ("0/40/100", "0/40/100/0/5", "0/40/101/0", "0/-40/100/0", "Pantone 362 C", "#ff0000"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_cmyk(value)

    def test_format_and_label(self):
        self.assertEqual(format_cmyk((0, 40, 100, 0)), "0/40/100/0")
        self.assertEqual(cmyk_label("0/40/100/0"), "C0 M40 Y100 K0")

    def test_to_hex(self):
        self.assertEqual(cmyk_to_hex((0, 0, 0, 0)), "#ffffff")
        self.assertEqual(cmyk_to_hex((0, 0, 0, 100)), "#000000")
        self.assertEqual(cmyk_to_hex((0, 40, 100, 0)), "#ff9900")
