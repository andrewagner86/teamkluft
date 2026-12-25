"""Katalog als ZIP-Datei exportieren.

Das Archiv enthält `manifest.json`, `catalog.json` und die Dateien unter `files/`, benannt nach der
SHA-256-Prüfsumme ihres Inhalts. Gleiche Dateien liegen so nur einmal darin. Verweise laufen über die
`uid` der Datensätze, der Name steht zum Lesen daneben (`…_name`), der Import beachtet ihn nicht.

Abgeleitete Daten fehlen bewusst, das Ziel erzeugt sie neu: WebP-Fassungen, die gerenderten
Designbilder, die Bilder je weiterer Veredelung und die Schlüssel der Varianten.
"""

import hashlib
import json
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import F, Prefetch, Q
from django.utils import timezone
from django.utils.text import slugify

from catalog.models import (
    Attribute,
    AttributeTemplate,
    Category,
    Color,
    ColorShade,
    Finishing,
    Font,
    Manufacturer,
    Product,
    ProductImage,
    Supplier,
    split_values,
)
from designer.models import Layer, Motif

from . import schema

CHUNK = 1024 * 1024
FIXED_DATE = (1980, 1, 1, 0, 0, 0)  # gleiche Zeitstempel im Archiv, gleicher Stand ergibt gleiche Einträge


@dataclass
class ExportOptions:
    """Was in die Datei kommt. Entspricht den Optionen der Oberfläche."""

    sections: set = field(default_factory=lambda: {key for key, _ in schema.SECTIONS})
    categories: list | None = None  # None: alle Artikel; sonst Kategorie-IDs
    uncategorized: bool = False  # mit Kategorienauswahl: auch Artikel ohne Kategorie
    include_inactive: bool = True
    include_media: bool = True  # Bilder, Designs und Größentabellen der Artikel
    include_contacts: bool = False  # Kontaktdaten der Lieferanten


def _money(value):
    return None if value is None else f"{value:.2f}"


def _ref(entry, key, obj):
    """Verweis über die uid, mit dem Namen daneben zum Lesen."""
    entry[key] = str(obj.uid) if obj else None
    entry[f"{key}_name"] = str(obj) if obj else None


def _design(image):
    try:
        return image.design
    except ObjectDoesNotExist:
        return None


class Collector:
    """Sammelt die Datensätze einer Auswahl samt Abhängigkeiten und die Dateien, die dazugehören.

    Mit `hash_files=False` werden Dateien nur gezählt und ihre Größe ermittelt, für die Vorschau
    des Umfangs in der Oberfläche. Mit `hash_files=True` bekommen sie ihren Namen im Archiv.
    """

    def __init__(self, options, hash_files=True):
        self.options = options
        self.hash_files = hash_files
        self.files = {}  # Pfad im Archiv -> Speicherdatei (FieldFile) und Größe
        self.by_storage = {}  # Name im Speicher -> Pfad im Archiv
        self.missing = []  # Namen im Speicher, die es nicht gibt

    # --- Dateien -----------------------------------------------------------------------------

    def file(self, fieldfile):
        if not fieldfile:
            return None
        name = fieldfile.name
        if name in self.by_storage:
            return self.by_storage[name]
        storage = fieldfile.storage
        if not storage.exists(name):
            self.missing.append(name)
            self.by_storage[name] = None
            return None
        suffix = PurePosixPath(name).suffix.lower()
        if self.hash_files:
            digest = hashlib.sha256()
            with storage.open(name, "rb") as handle:
                for chunk in iter(lambda: handle.read(CHUNK), b""):
                    digest.update(chunk)
            hexdigest = digest.hexdigest()
            arcname = f"{schema.FILES_DIR}/{hexdigest[:2]}/{hexdigest}{suffix}"
        else:
            arcname = f"{schema.FILES_DIR}/{name}"
        self.by_storage[name] = arcname
        if arcname not in self.files:
            self.files[arcname] = (name, storage, storage.size(name))
        return arcname

    @property
    def total_size(self):
        return sum(size for _, _, size in self.files.values())

    # --- Auswahl -----------------------------------------------------------------------------

    def products(self):
        if schema.PRODUCTS not in self.options.sections:
            return Product.objects.none()
        products = Product.objects.select_related("category", "manufacturer", "supplier", "shipper")
        if not self.options.include_inactive:
            products = products.filter(is_active=True)
        if self.options.categories is not None:
            scope = Q(category__in=self.options.categories)
            if self.options.uncategorized:
                scope |= Q(category__isnull=True)
            products = products.filter(scope)
        images = ProductImage.objects.select_related("design").prefetch_related(
            "restrict_to__attribute",
            Prefetch("design__layers", queryset=Layer.objects.select_related("motif", "font", "palette_color", "personalization")),
        )
        return products.prefetch_related(
            Prefetch("attributes", queryset=Attribute.objects.prefetch_related("values")),
            "variants__values__attribute",
            "finishings__finishing",
            "personalization_fields",
            Prefetch("images", queryset=images),
        ).order_by(  # wie die Artikelliste: nach Kategorie, Artikel ohne Kategorie zuletzt (in jeder Datenbank)
            F("category__sort_order").asc(nulls_last=True), F("category__name").asc(nulls_last=True), "sort_order", "name", "id"
        )

    def collect(self):
        """Alle Datensätze der Auswahl als Python-Struktur für catalog.json."""
        options = self.options
        products = list(self.products())

        # Bereiche, die gewählt sind, kommen vollständig mit …
        categories = set(Category.objects.all()) if schema.MASTER in options.sections else set()
        manufacturers = set(Manufacturer.objects.all()) if schema.MASTER in options.sections else set()
        suppliers = set(Supplier.objects.all()) if schema.MASTER in options.sections else set()
        templates = list(AttributeTemplate.objects.order_by("sort_order", "name", "id")) if schema.MASTER in options.sections else []
        finishings = set(Finishing.objects.all()) if schema.FINISHING in options.sections else set()
        colors = set(Color.objects.all()) if schema.FINISHING in options.sections else set()
        fonts = set(Font.objects.all()) if schema.FONTS in options.sections else set()
        motifs = set(Motif.objects.all()) if schema.MOTIFS in options.sections else set()

        # … und dazu alles, worauf die Artikel verweisen.
        for product in products:
            categories.update(filter(None, [product.category]))
            manufacturers.update(filter(None, [product.manufacturer]))
            suppliers.update(filter(None, [product.supplier, product.shipper]))
            finishings.update(pf.finishing for pf in product.finishings.all())
            if options.include_media:
                for image in product.images.all():
                    design = _design(image)
                    for layer in design.layers.all() if design else []:
                        motifs.update(filter(None, [layer.motif]))
                        fonts.update(filter(None, [layer.font]))
                        colors.update(filter(None, [layer.palette_color]))
        colors = sorted(colors, key=lambda c: (c.sort_order, c.name.lower(), c.pk))
        shades = ColorShade.objects.filter(color__in=colors).select_related("finishing")
        finishings.update(shade.finishing for shade in shades)

        def ordered(items, *keys):
            return sorted(items, key=lambda obj: tuple(getattr(obj, k) for k in keys) + (obj.pk,))

        return {
            "categories": [self.category(c) for c in ordered(categories, "sort_order", "name")],
            "manufacturers": [self.manufacturer(m) for m in ordered(manufacturers, "name")],
            "suppliers": [self.supplier(s) for s in ordered(suppliers, "name")],
            "attribute_templates": [self.template(t) for t in templates],
            "finishings": [self.finishing(f) for f in ordered(finishings, "sort_order", "name")],
            "colors": [self.color(c) for c in colors],
            "fonts": [self.font(f) for f in ordered(fonts, "name")],
            "motifs": [self.motif(m) for m in ordered(motifs, "name")],
            "products": [self.product(p) for p in products],
        }

    # --- Datensätze --------------------------------------------------------------------------

    def category(self, obj):
        return {"uid": str(obj.uid), "name": obj.name, "sort_order": obj.sort_order}

    def manufacturer(self, obj):
        return {"uid": str(obj.uid), "name": obj.name, "website": obj.website}

    def supplier(self, obj):
        entry = {"uid": str(obj.uid), "name": obj.name, "external_item_fee": _money(obj.external_item_fee)}
        if self.options.include_contacts:
            entry.update({name: getattr(obj, name) for name in schema.SUPPLIER_CONTACT_FIELDS})
        return entry

    def template(self, obj):
        return {
            "uid": str(obj.uid), "name": obj.name, "attribute_name": obj.attribute_name,
            "values": split_values(obj.values), "sort_order": obj.sort_order,
        }

    def finishing(self, obj):
        return {"uid": str(obj.uid), "name": obj.name, "effect": obj.effect, "sort_order": obj.sort_order}

    def color(self, obj):
        shades = []
        for shade in sorted(obj.shades.select_related("finishing"), key=lambda s: (s.finishing.sort_order, s.finishing.name.lower())):
            entry = {}
            _ref(entry, "finishing", shade.finishing)
            entry.update({"cmyk": shade.cmyk, "code": shade.code})
            shades.append(entry)
        return {"uid": str(obj.uid), "name": obj.name, "hex": obj.hex, "sort_order": obj.sort_order, "shades": shades}

    def font(self, obj):
        return {"uid": str(obj.uid), "name": obj.name, "file": self.file(obj.file)}

    def motif(self, obj):
        return {
            "uid": str(obj.uid), "name": obj.name, "remove_background": obj.remove_background,
            "source": self.file(obj.source), "image": self.file(obj.image),
        }

    def product(self, obj):
        entry = {"uid": str(obj.uid), "name": obj.name, "description": obj.description}
        _ref(entry, "category", obj.category)
        _ref(entry, "manufacturer", obj.manufacturer)
        _ref(entry, "supplier", obj.supplier)
        entry["supplier_sku"] = obj.supplier_sku
        _ref(entry, "shipper", obj.shipper)
        entry.update({
            "shipper_sku": obj.shipper_sku,
            "external_fee": _money(obj.external_fee),
            "base_price": _money(obj.base_price),
            "is_active": obj.is_active,
            "sort_order": obj.sort_order,
            "size_chart": self.file(obj.size_chart) if self.options.include_media else None,
            "attributes": [
                {
                    "name": attribute.name,
                    "sort_order": attribute.sort_order,
                    "values": [
                        {"value": v.value, "surcharge": _money(v.surcharge), "sort_order": v.sort_order}
                        for v in attribute.values.all()
                    ],
                }
                for attribute in obj.attributes.all()
            ],
            "variants": sorted((self.variant(v) for v in obj.variants.all()), key=self.variant_order(obj)),
            "finishings": [self.product_finishing(pf) for pf in obj.finishings.all()],
            "personalization_fields": [self.personalization(f) for f in obj.personalization_fields.all()],
            "images": [self.image(i) for i in obj.images.all()] if self.options.include_media else [],
        })
        return entry

    @staticmethod
    def variant_order(product):
        """Varianten in der Reihenfolge der Merkmale und Werte, unabhängig von den IDs der Installation."""
        rank = {}
        for a_index, attribute in enumerate(product.attributes.all()):
            for v_index, value in enumerate(attribute.values.all()):
                rank[(attribute.name, value.value)] = (a_index, v_index)
        return lambda entry: [rank.get(item, (99, 99)) for item in entry["values"].items()]

    def variant(self, obj):
        values = sorted(obj.values.all(), key=lambda v: (v.attribute.sort_order, v.attribute.pk))
        return {
            "values": {v.attribute.name: v.value for v in values},
            "is_available": obj.is_available,
            "supplier_sku": obj.supplier_sku,
            "price_override": _money(obj.price_override),
        }

    def product_finishing(self, obj):
        entry = {}
        _ref(entry, "finishing", obj.finishing)
        entry.update({
            "surcharge": _money(obj.surcharge),
            "personalization_surcharge": _money(obj.personalization_surcharge),
            "sort_order": obj.sort_order,
        })
        return entry

    def personalization(self, obj):
        return {
            "uid": str(obj.uid), "label": obj.label, "required": obj.required, "max_length": obj.max_length,
            "allowed_chars": obj.allowed_chars, "extra_chars": obj.extra_chars, "text_case": obj.text_case,
            "surcharge": _money(obj.surcharge), "sort_order": obj.sort_order,
        }

    def image(self, obj):
        design = _design(obj)
        # Mit Design ist das Artikelbild gerendert; das Foto ist die Vorlage des Designs.
        photo = design.template if design else obj.image
        restrict = sorted(obj.restrict_to.all(), key=lambda v: (v.attribute.sort_order, v.attribute.pk, v.sort_order, v.pk))
        return {
            "uid": str(obj.uid),
            "file": self.file(photo),
            "original": self.file(obj.original),
            "alt_text": obj.alt_text,
            "sort_order": obj.sort_order,
            "restrict_to": [{"attribute": v.attribute.name, "value": v.value} for v in restrict],
            "design": {"layers": [self.layer(layer) for layer in design.layers.all()]} if design else None,
        }

    def layer(self, obj):
        entry = {"kind": obj.kind}
        _ref(entry, "motif", obj.motif)
        entry["text"] = obj.text
        _ref(entry, "font", obj.font)
        entry.update({"color": obj.color, "cmyk": obj.cmyk})
        _ref(entry, "palette_color", obj.palette_color)
        entry["personalization"] = str(obj.personalization.uid) if obj.personalization else None
        entry.update({"corners": obj.corners, "visible": obj.visible, "sort_order": obj.sort_order})
        return entry


def summary(options):
    """Umfang einer Auswahl für die Oberfläche, ohne Dateien zu lesen."""
    collector = Collector(options, hash_files=False)
    data = collector.collect()
    return {
        "counts": {key: len(value) for key, value in data.items()},
        "files": len(collector.files),
        "bytes": collector.total_size,
        "missing": len(collector.missing),
        "has_fonts": bool(data["fonts"]),
        "has_motifs": bool(data["motifs"]),
    }


def _dumps(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def _info(name, compress):
    info = zipfile.ZipInfo(name, date_time=FIXED_DATE)
    info.compress_type = compress
    info.external_attr = 0o644 << 16
    return info


def write_archive(options, target, shop_name=""):
    """Schreibt das Archiv in die geöffnete Datei `target`. Gibt das Manifest zurück."""
    collector = Collector(options)
    catalog = collector.collect()
    catalog_bytes = _dumps(catalog)

    with zipfile.ZipFile(target, "w") as archive:
        files = {}
        for arcname in sorted(collector.files):
            name, storage, size = collector.files[arcname]
            suffix = PurePosixPath(arcname).suffix
            compress = zipfile.ZIP_STORED if suffix in schema.STORED_EXTENSIONS else zipfile.ZIP_DEFLATED
            with storage.open(name, "rb") as source, archive.open(_info(arcname, compress), "w") as sink:
                for chunk in iter(lambda: source.read(CHUNK), b""):
                    sink.write(chunk)
            files[arcname] = {"sha256": PurePosixPath(arcname).stem, "size": size}

        manifest = {
            "format": schema.FORMAT,
            "version": schema.VERSION,
            "created_at": timezone.now().isoformat(timespec="seconds"),
            "shop": shop_name,
            "options": {
                "sections": [key for key, _ in schema.SECTIONS if key in options.sections],
                "categories": [
                    str(uid) for uid in Category.objects.filter(pk__in=options.categories).order_by("sort_order", "name").values_list("uid", flat=True)
                ] if options.categories is not None else None,
                "uncategorized": options.uncategorized,
                "include_inactive": options.include_inactive,
                "include_media": options.include_media,
                "include_contacts": options.include_contacts,
            },
            "counts": {key: len(value) for key, value in catalog.items()},
            "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
            "files": files,
            "missing_files": sorted(collector.missing),
        }
        archive.writestr(_info(schema.MANIFEST, zipfile.ZIP_DEFLATED), _dumps(manifest))
        archive.writestr(_info(schema.CATALOG, zipfile.ZIP_DEFLATED), catalog_bytes)
    return manifest


def build_archive(options, shop_name=""):
    """Archiv in einer temporären Datei, am Anfang positioniert. Der Aufrufer schließt sie."""
    target = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    write_archive(options, target, shop_name)
    target.seek(0)
    return target


def filename(shop_name, today=None):
    today = today or timezone.localdate()
    slug = slugify(shop_name)[:40].strip("-")
    return f"teamkluft-katalog-{slug + '-' if slug else ''}{today:%Y-%m-%d}.zip"
