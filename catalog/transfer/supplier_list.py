"""Lieferantenliste: Artikel eines Lieferanten aus einer einfachen JSON-Datei, z. B. aus seinem Katalog.

Die Datei wird beim Hochladen in ein Katalog-Archiv umgewandelt und läuft dann durch denselben Import
mit Vorschau wie ein Export. Hochgeladen wird die JSON-Datei allein oder, mit Bildern, als ZIP-Datei,
die die JSON-Datei und die Bilder enthält (Bildpfade relativ zur JSON-Datei).

Aufbau:

    {
      "supplier": "Textildruck Beispiel",
      "font": "Vereinsschrift",                 # optional, Schrift der Namen (bei „name_area“)
      "name_color": "Weiß",                     # optional, Palettenfarbe der Namen (sonst Schwarz)
      "name_field": {                           # optional, Einstellungen aller Namensfelder
        "allowed_chars": "letters_digits", "extra_chars": "-.'|#()", "max_length": 15, "text_case": "upper"
      },
      "categories": ["Hoodies", "T-Shirts"],    # Reihenfolge neuer Kategorien
      "colors": ["Lime Green", "Purple"],       # Reihenfolge der Farbwerte
      "sizes": ["XS", "S", "M", "L"],           # Reihenfolge der Größenwerte
      "products": [
        {
          "name": "College Hoodie",
          "sku": "HO-100",
          "category": "Hoodies",
          "manufacturer": "Beispielmarke",
          "shipper": "Textilgroßhandel",         # optional: Versender, wenn der Lieferant den Artikel
          "shipper_sku": "HO-100-B",             # nicht selbst besorgt, mit Artikelnummer und
          "external_fee": "1.50",                # Gebühr je Stück (leer: die des Lieferanten)
          "price": "36.00",
          "description": "Inklusive Aufdruck.",
          "finishing": "Siebdruck",              # optional: Veredelung, oder eine Liste von
                                                 # {"name", "surcharge", "personalization_surcharge"}
          "name_surcharge": "5.00",              # optional: Name als Personalisierung mit Aufpreis
          "name_area": [55, 27, 24, 7],          # optional: Bereich für den Namen auf den Bildern,
                                                 # in Prozent (links, oben, Breite, Höhe)
          "colors": [
            {"name": "Lime Green", "sizes": ["XS", "S"], "image": "bilder/ho-100-lime-green.jpg"}
          ]
        }
      ]
    }

Jeder Artikel bekommt die Merkmale Farbe und Größe. Größen, die es nur in einer anderen Farbe gibt,
sind nicht lieferbare Varianten. Lieferant, Versender, Hersteller, Kategorien und Veredelungen werden
angelegt, wenn es sie noch nicht gibt; vorhandene bleiben unverändert. Artikel werden über Lieferant und
Artikelnummer wiedererkannt. Mit „name_area“ bekommt jedes Bild ein Design mit einer Textebene für den
Namen. Schrift und Farbe der Namen müssen im Shop schon vorhanden sein.
"""

import hashlib
import io
import json
import posixpath
import tempfile
import uuid
import zipfile
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils import timezone
from PIL import Image, ImageOps

from catalog import images
from catalog.models import IMAGE_EXTENSIONS, Color, Finishing, Font, PersonalizationField
from catalog.personalization import clean_extra_chars
from designer import render
from designer.models import Layer

from . import schema
from .importer import MAX_ENTRIES, MAX_IMAGE_BYTES, MAX_RATIO, MAX_TOTAL_BYTES, ImportFileError

COLOR = "Farbe"
SIZE = "Größe"
MAX_JSON_BYTES = 20 * 1024 * 1024
# Feste Kennungen für Bilder und Namensfelder: Dieselbe Liste erneut eingespielt trifft dieselben Datensätze.
NAMESPACE = uuid.UUID("5b0c7c52-3f0e-4b7a-9d55-6c1f3e2a8a10")
NAME_FIELD_KEYS = {"label", "required", "max_length", "allowed_chars", "extra_chars", "text_case"}


def _price(value, where, allow_negative=False):
    try:
        price = Decimal(str(value))
    except InvalidOperation:
        raise ImportFileError(f"{where}: „{value}“ ist kein Preis.") from None
    if not price.is_finite():
        raise ImportFileError(f"{where}: „{value}“ ist kein Preis.")
    if price < 0 and not allow_negative:
        raise ImportFileError(f"{where}: Der Preis darf nicht negativ sein.")
    return price.quantize(Decimal("0.01"))


def _money(value):
    return f"{value:.2f}"


def _uid(*parts):
    return str(uuid.uuid5(NAMESPACE, "|".join(p.strip().lower() for p in parts)))


# --- Datei lesen -------------------------------------------------------------------------------


class Source:
    """JSON-Daten und Zugriff auf die Bilder daneben (nur bei einer ZIP-Datei)."""

    def __init__(self, fileobj):
        fileobj.seek(0)
        if zipfile.is_zipfile(fileobj):
            fileobj.seek(0)
            self._open_zip(fileobj)
        else:
            fileobj.seek(0)
            raw = fileobj.read(MAX_JSON_BYTES + 1)
            if len(raw) > MAX_JSON_BYTES:
                raise ImportFileError("Die JSON-Datei ist zu groß.")
            self.zip, self.base = None, ""
            self.data = self._parse(raw)

    def _open_zip(self, fileobj):
        try:
            self.zip = zipfile.ZipFile(fileobj)
        except (zipfile.BadZipFile, OSError, ValueError):
            raise ImportFileError("Die Datei ist kein gültiges ZIP-Archiv.") from None
        infos = self.zip.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise ImportFileError("Das Archiv ist zu groß.")
        for info in infos:
            if info.flag_bits & 0x1:
                raise ImportFileError("Verschlüsselte Archive werden nicht unterstützt.")
            if info.file_size > 1024 * 1024 and info.file_size > MAX_RATIO * max(info.compress_size, 1):
                raise ImportFileError(f"Der Eintrag {info.filename[:120]} ist verdächtig stark gepackt.")
        self.names = {i.filename for i in infos if not i.is_dir()}
        candidates = sorted(
            (n for n in self.names if n.lower().endswith(".json") and not posixpath.basename(n).startswith(".")),
            key=lambda n: (n.count("/"), n),
        )
        if not candidates:
            raise ImportFileError(
                "Das Archiv ist weder ein Katalog-Export (manifest.json fehlt) noch eine Lieferantenliste (keine JSON-Datei)."
            )
        top = [n for n in candidates if n.count("/") == candidates[0].count("/")]
        if len(top) > 1:
            raise ImportFileError(f"Das Archiv enthält mehrere JSON-Dateien ({', '.join(top[:3])}). Bitte nur eine.")
        name = top[0]
        if self.zip.getinfo(name).file_size > MAX_JSON_BYTES:
            raise ImportFileError("Die JSON-Datei ist zu groß.")
        self.base = posixpath.dirname(name)
        self.data = self._parse(self.zip.read(name))

    @staticmethod
    def _parse(raw):
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as error:
            raise ImportFileError(f"Die Datei ist kein gültiges JSON: {error}") from None
        if not isinstance(data, dict) or "products" not in data:
            raise ImportFileError("Die JSON-Datei ist keine Lieferantenliste (es fehlt „products“).")
        return data

    def image(self, path, where):
        """Bilddaten zu einem Pfad aus der Liste, geprüft."""
        if self.zip is None:
            raise ImportFileError(
                f"{where}: Die Liste verweist auf Bilder ({path}). Bitte die JSON-Datei zusammen mit den Bildern als ZIP-Datei hochladen."
            )
        name = posixpath.normpath(posixpath.join(self.base, str(path)))
        if name.startswith("../") or name.startswith("/") or name not in self.names:
            raise ImportFileError(f"{where}: Bild nicht gefunden: {path}")
        if posixpath.splitext(name)[1].lower().lstrip(".") not in IMAGE_EXTENSIONS:
            raise ImportFileError(f"{where}: Bildformat nicht erlaubt: {posixpath.basename(name)}")
        if self.zip.getinfo(name).file_size > MAX_IMAGE_BYTES:
            raise ImportFileError(f"{where}: Das Bild {posixpath.basename(name)} ist größer als 10 MB.")
        return self.zip.read(name)

    def close(self):
        if self.zip is not None:
            self.zip.close()


def is_catalog_archive(fileobj):
    """ZIP-Datei mit manifest.json (Katalog-Export) – im Gegensatz zu einer Lieferantenliste."""
    position = fileobj.tell()
    try:
        with zipfile.ZipFile(fileobj) as archive:
            return schema.MANIFEST in archive.namelist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
    finally:
        fileobj.seek(position)


# --- Prüfen ------------------------------------------------------------------------------------


class Converter:
    def __init__(self, source):
        self.source = source
        self.data = source.data
        self.files = {}  # Pfad im Archiv -> Inhalt

    def validate(self):
        data = self.data
        if not isinstance(data.get("supplier"), str) or not data["supplier"].strip():
            raise ImportFileError("Es fehlt der Lieferant („supplier“).")
        self.supplier = data["supplier"].strip()
        for key in ("categories", "colors", "sizes"):
            if not isinstance(data.get(key, []), list):
                raise ImportFileError(f"„{key}“ muss eine Liste sein.")
        self.name_field = self.validate_name_field(data.get("name_field") or {})
        products = data.get("products")
        if not isinstance(products, list) or not products:
            raise ImportFileError("Die Datei enthält keine Artikel („products“).")
        for number, product in enumerate(products, 1):
            if not isinstance(product, dict):
                raise ImportFileError(f"Artikel {number}: unerwarteter Aufbau.")
            where = f"Artikel {number} ({product.get('name', 'ohne Namen')})"
            for key in ("name", "sku", "price", "colors"):
                if not product.get(key):
                    raise ImportFileError(f"{where}: Es fehlt „{key}“.")
            _price(product["price"], where)
            if product.get("external_fee") not in (None, ""):
                if not product.get("shipper"):
                    raise ImportFileError(f"{where}: „external_fee“ gibt es nur mit „shipper“.")
                _price(product["external_fee"], where)
            if str(product.get("shipper") or "").strip().lower() == self.supplier.lower():
                raise ImportFileError(f"{where}: Der Versender ist der Lieferant selbst – „shipper“ bitte weglassen.")
            if product.get("name_surcharge") is not None:
                _price(product["name_surcharge"], where)
            if product.get("name_area") is not None:
                self.validate_area(product, where)
            product["finishing"] = self.validate_finishing(product.get("finishing"), where)
            if not isinstance(product["colors"], list):
                raise ImportFileError(f"{where}: „colors“ muss eine Liste sein.")
            for color in product["colors"]:
                if not isinstance(color, dict) or not color.get("name") or not color.get("sizes"):
                    raise ImportFileError(f"{where}: Jede Farbe braucht „name“ und „sizes“.")
                if not isinstance(color["sizes"], list):
                    raise ImportFileError(f"{where}: „sizes“ muss eine Liste sein.")
        self.font = self.find_font() if any(p.get("name_area") is not None for p in products) else None
        self.name_color = None
        if data.get("name_color"):
            self.name_color = Color.objects.filter(name__iexact=data["name_color"]).first()
            if self.name_color is None:
                raise ImportFileError(f"Farbe „{data['name_color']}“ gibt es nicht in der Farbpalette.")

    def validate_name_field(self, settings):
        """Einstellungen für alle Namensfelder, geprüft wie im Formular der Verwaltung."""
        if not isinstance(settings, dict):
            raise ImportFileError("„name_field“ hat einen unerwarteten Aufbau.")
        unknown = set(settings) - NAME_FIELD_KEYS
        if unknown:
            raise ImportFileError(f"name_field: unbekannte Angaben {', '.join(sorted(unknown))}.")
        field = PersonalizationField(**{"label": "Name", **settings})
        try:
            field.extra_chars = clean_extra_chars(field.extra_chars)
            field.full_clean(exclude=["product"])
        except (ValidationError, TypeError, ValueError) as error:
            messages = error.messages if isinstance(error, ValidationError) else [str(error)]
            raise ImportFileError(f"name_field: {' '.join(messages)}") from None
        return field

    def validate_finishing(self, value, where):
        """Einheitlich als Liste von {name, surcharge, personalization_surcharge}."""
        if not value:
            return []
        entries = value if isinstance(value, list) else [value]
        result = []
        for entry in entries:
            entry = {"name": entry} if isinstance(entry, str) else entry
            if not isinstance(entry, dict) or not entry.get("name"):
                raise ImportFileError(f"{where}: Jede Veredelung braucht einen Namen („finishing“).")
            unknown = set(entry) - {"name", "surcharge", "personalization_surcharge"}
            if unknown:
                raise ImportFileError(f"{where}: Veredelung mit unbekannten Angaben {', '.join(sorted(unknown))}.")
            result.append({
                "name": str(entry["name"]).strip(),
                "surcharge": _price(entry.get("surcharge", "0"), where, allow_negative=True),  # negativ = Abschlag
                "personalization_surcharge": _price(entry.get("personalization_surcharge", "0"), where),
            })
        if len({e["name"].lower() for e in result}) != len(result):
            raise ImportFileError(f"{where}: Eine Veredelung ist doppelt angegeben.")
        return result

    @staticmethod
    def validate_area(product, where):
        if product.get("name_surcharge") is None:
            raise ImportFileError(f"{where}: „name_area“ braucht auch „name_surcharge“.")
        area = product["name_area"]
        if not (
            isinstance(area, list)
            and len(area) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in area)
            and area[2] > 0
            and area[3] > 0
            and area[0] + area[2] <= 100
            and area[1] + area[3] <= 100
        ):
            raise ImportFileError(f"{where}: „name_area“ muss [links, oben, Breite, Höhe] in Prozent sein und ins Bild passen.")

    def find_font(self):
        name = self.data.get("font")
        if name:
            font = Font.objects.filter(name__iexact=name).first()
            if not font:
                raise ImportFileError(f"Die Schrift „{name}“ gibt es nicht. Bitte zuerst unter Katalog › Schriften anlegen.")
            return font
        fonts = list(Font.objects.all()[:2])
        if len(fonts) == 1:
            return fonts[0]
        if not fonts:
            raise ImportFileError(
                "Für den Namen auf den Artikeln wird eine Schrift gebraucht. Bitte zuerst unter Katalog › Schriften eine anlegen."
            )
        raise ImportFileError("Es gibt mehrere Schriften. Bitte in der Datei mit „font“ angeben, welche gilt.")

    # --- Umwandeln -----------------------------------------------------------------------------

    def add_file(self, data, suffix):
        digest = hashlib.sha256(data).hexdigest()
        arcname = f"{schema.FILES_DIR}/{digest[:2]}/{digest}{suffix}"
        self.files[arcname] = data
        return arcname

    def photo(self, path, where):
        """Foto wie beim Hochladen im Backoffice: verkleinertes Original und standardisiertes Artikelbild."""
        raw = self.source.image(path, where)
        try:
            with Image.open(io.BytesIO(raw)) as source:
                image = ImageOps.exif_transpose(source)
                image.thumbnail((images.MAX_SIZE, images.MAX_SIZE), Image.Resampling.LANCZOS)
                image.load()
        except Exception:  # noqa: BLE001 – Pillow meldet kaputte Bilder auf viele Arten
            raise ImportFileError(f"{where}: Die Bilddatei {path} ist beschädigt oder kein Bild.") from None
        original = self.add_file(*images.encode(image))
        standardized, frame = images.standardize(image)
        return self.add_file(*images.encode(standardized)), original, frame, standardized.size

    @staticmethod
    def ordered(names, order):
        unique = list(dict.fromkeys(names))
        return sorted(unique, key=lambda name: (order.get(name.lower(), len(order)), unique.index(name)))

    def convert(self):
        data = self.data
        category_order = {str(n).lower(): i for i, n in enumerate(data.get("categories", []))}
        self.color_order = {str(n).lower(): i for i, n in enumerate(data.get("colors", []))}
        self.size_order = {str(n).lower(): i for i, n in enumerate(data.get("sizes", []))}
        categories, manufacturers, suppliers, finishings = {}, {}, {self.supplier.lower(): self.supplier}, {}
        products = []
        for order, entry in enumerate(data["products"]):
            products.append(self.product(entry, order))
            if entry.get("category"):
                categories.setdefault(entry["category"].strip().lower(), entry["category"].strip())
            if entry.get("manufacturer"):
                manufacturers.setdefault(entry["manufacturer"].strip().lower(), entry["manufacturer"].strip())
            if entry.get("shipper"):
                suppliers.setdefault(entry["shipper"].strip().lower(), entry["shipper"].strip())
            for finishing in entry["finishing"]:
                finishings.setdefault(finishing["name"].lower(), finishing["name"])
        return {
            "finishings": [{"name": n, "sort_order": i} for i, n in enumerate(finishings.values())],
            "colors": [],
            "categories": [
                {"name": n, "sort_order": category_order.get(k, len(category_order) + i)}
                for i, (k, n) in enumerate(categories.items())
            ],
            "manufacturers": [{"name": n, "website": ""} for n in manufacturers.values()],
            "suppliers": [{"name": n} for n in suppliers.values()],
            "attribute_templates": [],
            "fonts": [],
            "motifs": [],
            "products": products,
        }

    def product(self, entry, order):
        name = str(entry["name"]).strip()
        sku = str(entry["sku"]).strip()
        where = f"Artikel {order + 1} ({name})"
        shipper = str(entry.get("shipper") or "").strip()
        fee = entry.get("external_fee")
        colors = entry["colors"]
        color_names = self.ordered([str(c["name"]).strip() for c in colors], self.color_order)
        size_names = self.ordered([str(s).strip() for c in colors for s in c["sizes"]], self.size_order)
        sizes_by_color = {}
        for c in colors:
            sizes_by_color.setdefault(str(c["name"]).strip().lower(), set()).update(str(s).strip().lower() for s in c["sizes"])

        field = None
        fields = []
        if entry.get("name_surcharge") is not None:
            field = {key: getattr(self.name_field, key) for key in NAME_FIELD_KEYS}
            field.update(uid=_uid(self.supplier, sku, "name"), surcharge=_money(_price(entry["name_surcharge"], where)), sort_order=0)
            fields.append(field)

        first_finishing = entry["finishing"][0]["name"] if entry["finishing"] else None
        photos = []
        for index, c in enumerate(colors):
            if not c.get("image"):
                continue
            color_name = str(c["name"]).strip()
            file, original, frame, size = self.photo(c["image"], where)
            design = None
            if entry.get("name_area") and field:
                design = {"layers": [self.name_layer(entry["name_area"], frame, size, field, first_finishing)]}
            photos.append({
                "uid": _uid(self.supplier, sku, "image", color_name),
                "file": file,
                "original": original,
                "alt_text": f"{name} in {color_name}",
                "sort_order": index,
                "restrict_to": [{"attribute": COLOR, "value": color_name}] if len(colors) > 1 else [],
                "design": design,
            })

        return {
            "name": name,
            "description": str(entry.get("description") or ""),
            "category_name": str(entry.get("category") or "").strip() or None,
            "manufacturer_name": str(entry.get("manufacturer") or "").strip() or None,
            "supplier_name": self.supplier,
            "supplier_sku": sku,
            "shipper_name": shipper or None,
            "shipper_sku": str(entry.get("shipper_sku") or "") if shipper else "",
            "external_fee": _money(_price(fee, where)) if shipper and fee not in (None, "") else None,
            "base_price": _money(_price(entry["price"], where)),
            "is_active": True,
            "sort_order": order,
            "size_chart": None,
            "attributes": [
                {"name": COLOR, "sort_order": 0, "values": [{"value": v, "surcharge": "0.00", "sort_order": i} for i, v in enumerate(color_names)]},
                {"name": SIZE, "sort_order": 1, "values": [{"value": v, "surcharge": "0.00", "sort_order": i} for i, v in enumerate(size_names)]},
            ],
            "variants": [
                {
                    "values": {COLOR: color, SIZE: size},
                    "is_available": size.lower() in sizes_by_color.get(color.lower(), set()),
                    "supplier_sku": "",
                    "price_override": None,
                }
                for color in color_names for size in size_names
            ],
            "finishings": [
                {
                    "finishing_name": f["name"], "surcharge": _money(f["surcharge"]),
                    "personalization_surcharge": _money(f["personalization_surcharge"]), "sort_order": i,
                }
                for i, f in enumerate(entry["finishing"])
            ],
            "personalization_fields": fields,
            "images": photos,
        }

    def name_layer(self, name_area, frame, size, field, finishing_name):
        """Textebene für den Namen; der Bereich bezieht sich auf das hochgeladene Foto."""
        text = PersonalizationField(**{k: field[k] for k in ("allowed_chars", "text_case")}).placeholder
        area = frame.area(*name_area)
        color, cmyk = "#000000", ""
        if self.name_color is not None:
            finishing = Finishing.objects.filter(name__iexact=finishing_name).first() if finishing_name else None
            resolved = self.name_color.resolve(finishing.pk if finishing else None)
            color, cmyk = resolved.hex, resolved.cmyk
        return {
            "kind": Layer.Kind.TEXT.value,
            "motif": None, "motif_name": None,
            "text": text,
            "font": str(self.font.uid), "font_name": self.font.name,
            "color": color, "cmyk": cmyk,
            "palette_color": str(self.name_color.uid) if self.name_color else None,
            "palette_color_name": self.name_color.name if self.name_color else None,
            "personalization": field["uid"],
            "corners": render.area_corners(area, size, self.font.file.path, text),
            "visible": True,
            "sort_order": 1,
        }


def convert(fileobj, filename=""):
    """Lieferantenliste -> Katalog-Archiv (temporäre Datei, am Anfang positioniert). ImportFileError bei Fehlern."""
    source = Source(fileobj)
    try:
        converter = Converter(source)
        converter.validate()
        catalog = converter.convert()
    finally:
        source.close()
    catalog_bytes = (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").encode()
    manifest = {
        "format": schema.FORMAT,
        "version": schema.VERSION,
        "created_at": timezone.now().isoformat(timespec="seconds"),
        "shop": "",
        "source": "supplier_list",
        "supplier": converter.supplier,
        "options": {
            "sections": [schema.PRODUCTS],
            "categories": None,
            "uncategorized": False,
            "include_inactive": True,
            "include_media": True,
            "include_contacts": False,
            "supplier": converter.supplier,  # Umfang beim Abgleichen: die Artikel dieses Lieferanten
        },
        "counts": {key: len(value) for key, value in catalog.items()},
        "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
        "files": {name: {"sha256": name.rsplit("/", 1)[1].split(".")[0], "size": len(data)} for name, data in converter.files.items()},
        "missing_files": [],
    }
    target = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(schema.MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        archive.writestr(schema.CATALOG, catalog_bytes)
        for name in sorted(converter.files):
            archive.writestr(name, converter.files[name], compress_type=zipfile.ZIP_STORED)
    target.seek(0)
    return target
