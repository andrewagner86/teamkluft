"""Katalog aus einer Exportdatei importieren (docs/DOKUMENTATION.md, Teil 3, Abschnitte 4 und 5).

Vorschau und Übernehmen laufen durch denselben Code: Der Import läuft vollständig in einer Transaktion.
Für die Vorschau wird sie am Ende zurückgerollt, und Dateien werden nur benannt, nicht geschrieben.
Beim Übernehmen werden Dateien unter neuen, zufälligen Namen geschrieben; schlägt etwas fehl, werden
sie wieder gelöscht. Ersetzte Dateien löschen die Signale erst nach erfolgreichem Abschluss.

Zuordnung: über die uid, ersatzweise über den Namen (Artikel: Lieferant + Artikelnummer).
Gelöscht wird nie etwas, das bestellt wurde.
"""

import hashlib
import io
import json
import logging
import re
import uuid
import zipfile
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Q
from PIL import Image, ImageFont

from catalog import images as image_files
from catalog.models import (
    IMAGE_EXTENSIONS,
    Attribute,
    AttributeTemplate,
    AttributeValue,
    CatalogImport,
    Category,
    Color,
    ColorShade,
    Finishing,
    Font,
    Manufacturer,
    PersonalizationField,
    Product,
    ProductFinishing,
    ProductImage,
    Supplier,
    Variant,
)
from catalog.services import sync_variants
from designer import sources
from designer.models import Design, Layer, Motif

from . import schema

logger = logging.getLogger(__name__)

MAX_TOTAL_BYTES = getattr(settings, "CATALOG_IMPORT_MAX_BYTES", 500 * 1024 * 1024)
MAX_ENTRIES = 20000
MAX_RATIO = 200  # stärker gepackte große Einträge gelten als ZIP-Bombe
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_FILE_BYTES = 50 * 1024 * 1024
FILE_NAME = re.compile(r"^files/([0-9a-f]{2})/(\1[0-9a-f]{62})(\.[a-z0-9]{1,5})?$")

ADD = CatalogImport.Mode.ADD
MERGE = CatalogImport.Mode.MERGE
SYNC = CatalogImport.Mode.SYNC  # wie Zusammenführen; was im Umfang der Datei fehlt, wird inaktiv
DEPENDENCY = "dependency"  # Datensatz aus einem nicht gewählten Bereich, den ein Artikel braucht

# Art -> (Bereich, Bezeichnung einzeln, Bezeichnung Mehrzahl)
KINDS = {
    "finishings": (schema.FINISHING, "Veredelung", "Veredelungen"),
    "colors": (schema.FINISHING, "Farbe", "Farben"),
    "categories": (schema.MASTER, "Kategorie", "Kategorien"),
    "manufacturers": (schema.MASTER, "Hersteller", "Hersteller"),
    "suppliers": (schema.MASTER, "Lieferant", "Lieferanten"),
    "attribute_templates": (schema.MASTER, "Merkmalsvorlage", "Merkmalsvorlagen"),
    "fonts": (schema.FONTS, "Schrift", "Schriften"),
    "motifs": (schema.MOTIFS, "Motiv", "Motive"),
    "products": (schema.PRODUCTS, "Artikel", "Artikel"),
}
MODELS = {
    "finishings": Finishing, "colors": Color, "categories": Category, "manufacturers": Manufacturer,
    "suppliers": Supplier, "attribute_templates": AttributeTemplate, "fonts": Font, "motifs": Motif,
}


class ImportFileError(Exception):
    """Die Datei lässt sich nicht als Katalog lesen (kein ZIP, falsches Format, unzulässiger Inhalt)."""


class _Abort(Exception):
    """Transaktion zurückrollen (Vorschau oder Fehler)."""


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _display(value):
    if value is None or value == "":
        return "leer"
    if isinstance(value, bool):
        return "ja" if value else "nein"
    if isinstance(value, Decimal):
        return f"{value:.2f}".replace(".", ",")
    return f"„{value}“" if isinstance(value, str) else str(value)


# --- Archiv ------------------------------------------------------------------------------------


class Archive:
    """Geöffnete Exportdatei: geprüfter Aufbau, Manifest, Katalogdaten und Dateien mit Prüfsumme."""

    def __init__(self, fileobj, owns_file=False):
        self._handle = fileobj if owns_file else None
        try:
            self.zip = zipfile.ZipFile(fileobj)
        except (zipfile.BadZipFile, OSError, ValueError):
            self.close()
            raise ImportFileError("Die Datei ist kein gültiges ZIP-Archiv.")
        try:
            self._check()
        except Exception:
            self.close()
            raise

    def close(self):
        if getattr(self, "zip", None) is not None:
            self.zip.close()
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _check(self):
        infos = self.zip.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ImportFileError(f"Das Archiv enthält zu viele Einträge ({len(infos)}).")
        total = sum(info.file_size for info in infos)
        if total > MAX_TOTAL_BYTES:
            raise ImportFileError(
                f"Das Archiv ist entpackt zu groß ({total // (1024 * 1024)} MB, höchstens {MAX_TOTAL_BYTES // (1024 * 1024)} MB)."
            )
        for info in infos:
            name = info.filename
            if info.is_dir():
                if name == "files/" or re.fullmatch(r"files/[0-9a-f]{2}/", name):
                    continue
                raise ImportFileError(f"Unerwarteter Ordner im Archiv: {name[:120]}")
            if name not in (schema.MANIFEST, schema.CATALOG) and not FILE_NAME.match(name):
                raise ImportFileError(f"Unerwarteter Eintrag im Archiv: {name[:120]}")
            if info.flag_bits & 0x1:
                raise ImportFileError("Verschlüsselte Archive werden nicht unterstützt.")
            if info.file_size > 1024 * 1024 and info.file_size > MAX_RATIO * max(info.compress_size, 1):
                raise ImportFileError(f"Der Eintrag {name} ist verdächtig stark gepackt.")
        self.names = {info.filename for info in infos}
        for required in (schema.MANIFEST, schema.CATALOG):
            if required not in self.names:
                raise ImportFileError(f"Im Archiv fehlt {required}. Ist das ein Katalog-Export von Teamkluft?")

        self.manifest = self._json(schema.MANIFEST)
        if not isinstance(self.manifest, dict) or self.manifest.get("format") != schema.FORMAT:
            raise ImportFileError("Die Datei ist kein Katalog-Export von Teamkluft.")
        version = self.manifest.get("version")
        if not isinstance(version, int) or version > schema.VERSION:
            raise ImportFileError(
                f"Die Datei hat die Formatversion {version}, dieser Shop kennt bis Version {schema.VERSION}. "
                "Bitte den Shop aktualisieren."
            )
        raw = self.zip.read(schema.CATALOG)
        expected = self.manifest.get("catalog_sha256")
        if expected and hashlib.sha256(raw).hexdigest() != expected:
            raise ImportFileError("catalog.json passt nicht zur Prüfsumme im Manifest. Die Datei ist beschädigt.")
        try:
            self.catalog = json.loads(raw)
        except ValueError:
            raise ImportFileError("catalog.json ist kein gültiges JSON.")
        if not isinstance(self.catalog, dict):
            raise ImportFileError("catalog.json hat einen unerwarteten Aufbau.")
        for kind in KINDS:
            if not isinstance(self.catalog.get(kind, []), list):
                raise ImportFileError(f"catalog.json: „{kind}“ muss eine Liste sein.")
        self._verified = {}

    def _json(self, name):
        try:
            return json.loads(self.zip.read(name))
        except ValueError:
            raise ImportFileError(f"{name} ist kein gültiges JSON.")

    @property
    def options(self):
        return self.manifest.get("options") or {}

    @property
    def sections(self):
        """Bereiche, die der Export gewählt hatte (ohne Angabe: alle mit Inhalt)."""
        chosen = self.options.get("sections")
        if isinstance(chosen, list):
            return [key for key, _ in schema.SECTIONS if key in chosen]
        present = {KINDS[kind][0] for kind in KINDS if self.catalog.get(kind)}
        return [key for key, _ in schema.SECTIONS if key in present]

    @property
    def include_media(self):
        return self.options.get("include_media", True) is not False

    @property
    def has_contacts(self):
        return any(
            isinstance(s, dict) and any(field in s for field in schema.SUPPLIER_CONTACT_FIELDS)
            for s in self.catalog.get("suppliers", [])
        )

    def read(self, arcname):
        """Inhalt einer Datei; ihre Prüfsumme muss zum Namen passen."""
        if not isinstance(arcname, str) or arcname not in self.names or not FILE_NAME.match(arcname):
            raise ValidationError(f"Datei {arcname!s:.80} fehlt im Archiv.")
        data = self.zip.read(arcname)
        if arcname not in self._verified:
            self._verified[arcname] = hashlib.sha256(data).hexdigest() == FILE_NAME.match(arcname).group(2)
        if not self._verified[arcname]:
            raise ValidationError(f"Datei {arcname} ist beschädigt (Prüfsumme stimmt nicht).")
        return data

    @staticmethod
    def sha(arcname):
        match = FILE_NAME.match(arcname or "")
        return match.group(2) if match else None


def open_archive(file):
    """Archiv aus einer FieldFile oder einem Dateiobjekt."""
    if hasattr(file, "open") and hasattr(file, "storage"):
        return Archive(file.storage.open(file.name, "rb"), owns_file=True)
    return Archive(file)


# --- Bericht -----------------------------------------------------------------------------------


class Report:
    """Was der Import tut: Zahlen je Art, Änderungen je Datensatz, Warnungen und Fehler."""

    STATES = ["created", "updated", "unchanged", "skipped"]

    def __init__(self):
        self.counts = {kind: dict.fromkeys(self.STATES, 0) for kind in KINDS}
        self.changes = []  # {"kind", "label", "state", "details": [...]}
        self.warnings = []
        self.errors = []

    def count(self, kind, state, label=None, details=None):
        self.counts[kind][state] += 1
        if state in ("created", "updated") and label:
            self.changes.append({"kind": kind, "label": label, "state": state, "details": details or []})

    def as_dict(self):
        return {
            "counts": self.counts,
            "changes": self.changes,
            "warnings": self.warnings,
            "errors": self.errors,
        }


def warn_open_round(report, product, label):
    """Warnung, wenn sich ein Preis ändert, während eine Sammelbestellung mit dem Artikel offen ist."""
    from orders.models import OrderRound

    for round_ in OrderRound.objects.filter(status=OrderRound.Status.OPEN):
        if not round_.products.exists() and product.is_active or round_.products.filter(pk=product.pk).exists():
            report.warnings.append(
                f"{label}: Der Preis ändert sich, während die Sammelbestellung „{round_}“ offen ist. "
                "Bisherige Vormerkungen behalten ihren Preis."
            )


# --- Import ------------------------------------------------------------------------------------


class Importer:
    def __init__(self, archive, mode=MERGE, sections=None, apply_contacts=True, dry_run=True):
        self.archive = archive
        self.mode = mode
        self.sections = set(archive.sections if sections is None else sections)
        self.apply_contacts = apply_contacts and archive.has_contacts
        self.dry_run = dry_run
        self.report = Report()
        self.maps = defaultdict(dict)  # Art -> {uid oder "name:<name>": Datensatz}
        self.written = []  # beim Übernehmen geschriebene Dateien (zum Aufräumen bei Fehlern)
        self.touched = set()  # Artikel-IDs, deren Designbilder neu erzeugt werden müssen
        self.changed_images = set()  # Artikelbild-IDs mit neuer Datei (Fassungen erzeugen)
        self.changed_motifs = set()
        self.changed_fonts = set()
        self.seen_products = set()  # Artikel-IDs, die in der Datei stehen (Abgleichen)
        self._hashes = {}

    # --- Ablauf --------------------------------------------------------------------------------

    def run(self):
        try:
            with transaction.atomic():
                self._import()
                if self.report.errors or self.dry_run:
                    raise _Abort
        except _Abort:
            self._remove_written()
            return self.report
        except IntegrityError as error:
            self._remove_written()
            logger.warning("Katalog-Import verworfen: %s", error)
            self.report.errors.append(
                "Die Datei enthält doppelte oder widersprüchliche Einträge (z. B. zwei gleichnamige Merkmale "
                "an einem Artikel). Es wurde nichts übernommen."
            )
            return self.report
        except Exception:
            self._remove_written()
            raise
        self._after_commit()
        return self.report

    def _remove_written(self):
        for storage, name in self.written:
            try:
                storage.delete(name)
            except OSError:
                logger.exception("Importierte Datei %s konnte nicht gelöscht werden", name)
        self.written = []

    def _after_commit(self):
        """Designbilder neu erzeugen und WebP-Fassungen anlegen. Fehler hier sind nur Warnungen."""
        from designer import services as design_services

        touched = set(self.touched)
        touched.update(Layer.objects.filter(motif__in=self.changed_motifs).values_list("design__image__product", flat=True))
        touched.update(Layer.objects.filter(font__in=self.changed_fonts).values_list("design__image__product", flat=True))
        for product in Product.objects.filter(pk__in=touched):
            try:
                design_services.regenerate_product(product)
            except Exception:  # noqa: BLE001 – ein kaputtes Design soll den Import nicht verwerfen
                logger.exception("Designbilder für %s konnten nicht erzeugt werden", product)
                self.report.warnings.append(f"Artikel „{product}“: Designbilder konnten nicht erzeugt werden. Bitte im Designer prüfen.")
        for image in ProductImage.objects.filter(pk__in=self.changed_images):
            try:
                image_files.create_renditions(image.image, overwrite=False)
            except (OSError, ValueError):
                logger.exception("Fassungen für %s konnten nicht erzeugt werden", image.image.name)

    def _import(self):
        needed = self._needed()
        handlers = {
            "finishings": self._finishing, "colors": self._color, "categories": self._category,
            "manufacturers": self._manufacturer, "suppliers": self._supplier,
            "attribute_templates": self._template, "fonts": self._font, "motifs": self._motif,
        }
        for kind, handler in handlers.items():
            section = KINDS[kind][0]
            for entry in self.archive.catalog.get(kind, []):
                if not isinstance(entry, dict):
                    self.report.errors.append(f"{KINDS[kind][2]}: Eintrag mit unerwartetem Aufbau.")
                    continue
                if section in self.sections:
                    handler(entry, self.mode)
                elif self._is_needed(entry, needed[kind]):
                    handler(entry, DEPENDENCY)  # nur anlegen, wenn es sie noch nicht gibt
        if schema.PRODUCTS in self.sections:
            for entry in self.archive.catalog.get("products", []):
                if isinstance(entry, dict):
                    self._product(entry)
                else:
                    self.report.errors.append("Artikel: Eintrag mit unerwartetem Aufbau.")
            if self.mode == SYNC:
                self._deactivate_missing()

    def _sync_scope(self):
        """Artikel im Shop, die die Datei abdeckt: alle, die ihrer Kategorien oder die ihres Lieferanten."""
        options = self.archive.options
        products = Product.objects.all()
        supplier = options.get("supplier")
        if isinstance(supplier, str) and supplier.strip():
            return products.filter(supplier__name__iexact=supplier.strip())
        chosen = options.get("categories")
        if not isinstance(chosen, list):
            return products
        chosen = {str(uid).lower() for uid in chosen}
        query = Q(pk__in=[])
        for entry in self.archive.catalog.get("categories", []):
            if isinstance(entry, dict) and str(entry.get("uid", "")).lower() in chosen:
                uid = _uuid(entry.get("uid"))
                if uid:
                    query |= Q(uid=uid)
                if isinstance(entry.get("name"), str) and entry["name"].strip():
                    query |= Q(name__iexact=entry["name"].strip())
        scope = Q(category__in=Category.objects.filter(query))
        if options.get("uncategorized"):
            scope |= Q(category__isnull=True)
        return products.filter(scope)

    def _deactivate_missing(self):
        for product in self._sync_scope().filter(is_active=True).exclude(pk__in=self.seen_products).order_by("name"):
            product.is_active = False
            product.save(update_fields=["is_active", "updated_at"])
            self.report.count("products", "updated", f"Artikel „{product.name}“", ["nicht in der Datei: aktiv: ja → nein"])

    def _needed(self):
        """Verweise der gewählten Artikel (und Farben) auf Datensätze anderer Bereiche."""
        needed = defaultdict(set)

        def add(kind, entry, key):
            for value in (entry.get(key), entry.get(f"{key}_name")):
                if value:
                    needed[kind].add(str(value).lower())

        if schema.PRODUCTS in self.sections:
            for product in self.archive.catalog.get("products", []):
                if not isinstance(product, dict):
                    continue
                add("categories", product, "category")
                add("manufacturers", product, "manufacturer")
                add("suppliers", product, "supplier")
                add("suppliers", product, "shipper")
                for pf in product.get("finishings") or []:
                    if isinstance(pf, dict):
                        add("finishings", pf, "finishing")
                if self.archive.include_media:
                    for image in product.get("images") or []:
                        design = image.get("design") if isinstance(image, dict) else None
                        for layer in (design or {}).get("layers") or []:
                            if isinstance(layer, dict):
                                add("motifs", layer, "motif")
                                add("fonts", layer, "font")
                                add("colors", layer, "palette_color")
        for color in self.archive.catalog.get("colors", []):
            if isinstance(color, dict) and (schema.FINISHING in self.sections or self._is_needed(color, needed["colors"])):
                for shade in color.get("shades") or []:
                    if isinstance(shade, dict):
                        add("finishings", shade, "finishing")
        return needed

    @staticmethod
    def _is_needed(entry, needed):
        return str(entry.get("uid", "")).lower() in needed or str(entry.get("name", "")).lower() in needed

    # --- Hilfen --------------------------------------------------------------------------------

    def _text(self, entry, key, label, default=""):
        value = entry.get(key, default)
        if value is None:
            return default
        if not isinstance(value, (str, int, float)):
            self.report.errors.append(f"{label}: „{key}“ muss ein Text sein.")
            return default
        return str(value)

    def _bool(self, entry, key, label, default=False):
        value = entry.get(key, default)
        if not isinstance(value, bool):
            self.report.errors.append(f"{label}: „{key}“ muss true oder false sein.")
            return default
        return value

    def _int(self, entry, key, label, default=0):
        value = entry.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            self.report.errors.append(f"{label}: „{key}“ muss eine ganze Zahl ab 0 sein.")
            return default
        return value

    def _money(self, entry, key, label, default=Decimal("0"), allow_none=False):
        value = entry.get(key, default)
        if value is None:
            if allow_none:
                return None
            self.report.errors.append(f"{label}: „{key}“ fehlt.")
            return default
        try:
            amount = Decimal(str(value))
        except InvalidOperation:
            self.report.errors.append(f"{label}: „{key}“ ist kein Betrag ({value!s:.20}).")
            return default
        if not amount.is_finite():
            self.report.errors.append(f"{label}: „{key}“ ist kein Betrag.")
            return default
        return amount.quantize(Decimal("0.01"))

    def _clean(self, obj, label, exclude=()):
        """Modellprüfung wie im Formular. Dateifelder prüft der Import selbst."""
        exclude = set(exclude) | {f.name for f in obj._meta.fields if f.get_internal_type() in ("FileField", "ImageField")}
        try:
            obj.full_clean(exclude=exclude)
        except ValidationError as error:
            for field, messages in error.message_dict.items():
                where = "" if field == "__all__" else f" ({obj._meta.get_field(field).verbose_name})" if field in {f.name for f in obj._meta.fields} else ""
                for message in messages:
                    self.report.errors.append(f"{label}{where}: {message}")
            return False
        return True

    def _find(self, kind, entry, name_field="name"):
        """Vorhandener Datensatz über uid, ersatzweise über den Namen. (Datensatz, Weg)"""
        model = MODELS[kind]
        uid = _uuid(entry.get("uid"))
        if uid:
            obj = model.objects.filter(uid=uid).first()
            if obj:
                return obj, "uid"
        name = entry.get(name_field)
        if isinstance(name, str) and name.strip():
            obj = model.objects.filter(**{f"{name_field}__iexact": name.strip()}).first()
            if obj:
                return obj, "name"
        return None, None

    def _remember(self, kind, entry, obj, name_field="name"):
        if entry.get("uid"):
            self.maps[kind][str(entry["uid"]).lower()] = obj
        self.maps[kind][f"name:{getattr(obj, name_field).lower()}"] = obj
        if isinstance(entry.get(name_field), str):
            self.maps[kind][f"name:{entry[name_field].strip().lower()}"] = obj

    def _ref(self, kind, entry, key, label, field_label, required=False):
        """Verweis auf einen Datensatz: erst aus der Datei, dann im Shop, über uid oder Name."""
        value, name = entry.get(key), entry.get(f"{key}_name")
        if not value and not name:
            if required:
                self.report.errors.append(f"{label}: {field_label} fehlt.")
            return None
        model = MODELS[kind]
        for candidate in (value, name):
            if not candidate:
                continue
            candidate = str(candidate)
            obj = self.maps[kind].get(candidate.lower()) or self.maps[kind].get(f"name:{candidate.lower()}")
            if obj:
                return obj
            uid = _uuid(candidate)
            obj = model.objects.filter(uid=uid).first() if uid else model.objects.filter(name__iexact=candidate).first()
            if obj:
                return obj
        self.report.errors.append(f"{label}: {field_label} „{name or value}“ gibt es weder in der Datei noch im Shop.")
        return None

    def _apply(self, obj, values):
        """Werte setzen; gibt die Änderungen als Text zurück."""
        details = []
        for field, new in values.items():
            old = getattr(obj, field)
            if old != new:
                verbose = obj._meta.get_field(field).verbose_name
                details.append(f"{verbose}: {_display(old)} → {_display(new)}")
                setattr(obj, field, new)
        return details

    # --- Dateien -------------------------------------------------------------------------------

    def _data(self, arcname, label, kind):
        """Inhalt einer Datei aus dem Archiv, geprüft nach Art: image, font, motif_source, file."""
        try:
            data = self.archive.read(arcname)
        except ValidationError as error:
            self.report.errors.append(f"{label}: {error.messages[0]}")
            return None
        suffix = PurePosixPath(arcname).suffix.lower().lstrip(".")
        problem = None
        if kind == "image":
            if suffix not in IMAGE_EXTENSIONS:
                problem = f"Bildformat .{suffix} ist nicht erlaubt."
            elif len(data) > MAX_IMAGE_BYTES:
                problem = "Das Bild ist größer als 10 MB."
            else:
                try:
                    with Image.open(io.BytesIO(data)) as image:
                        image.verify()
                except Exception:  # noqa: BLE001 – Pillow meldet kaputte Bilder auf viele Arten
                    problem = "Die Bilddatei ist beschädigt oder kein Bild."
        elif kind == "font":
            if suffix not in ("ttf", "otf"):
                problem = f"Schriftformat .{suffix} ist nicht erlaubt."
            else:
                try:
                    ImageFont.truetype(io.BytesIO(data), 20)
                except OSError:
                    problem = "Die Datei ist keine gültige TTF- oder OTF-Schrift."
        elif kind == "motif_source":
            if suffix not in sources.EXTENSIONS:
                problem = f"Format .{suffix} wird für Motive nicht unterstützt."
            elif len(data) > MAX_FILE_BYTES:
                problem = "Die Originaldatei ist zu groß."
        if problem:
            self.report.errors.append(f"{label}: {problem}")
            return None
        return data

    def _store(self, instance, field_name, arcname, data):
        """Datei in das Feld legen. In der Vorschau nur benennen, nicht schreiben."""
        field = instance._meta.get_field(field_name)
        name = field.generate_filename(instance, "import" + PurePosixPath(arcname).suffix.lower())
        if not self.dry_run:
            name = field.storage.save(name, ContentFile(data))
            self.written.append((field.storage, name))
        setattr(instance, field_name, name)
        self._hashes[name] = Archive.sha(arcname)

    def _hash(self, fieldfile):
        """SHA-256 einer vorhandenen Datei im Speicher (None, wenn sie fehlt)."""
        if not fieldfile:
            return None
        name = fieldfile.name
        if name not in self._hashes:
            try:
                digest = hashlib.sha256()
                with fieldfile.storage.open(name, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                self._hashes[name] = digest.hexdigest()
            except OSError:
                self._hashes[name] = None
        return self._hashes[name]

    def _same_file(self, fieldfile, arcname):
        return bool(fieldfile) and bool(arcname) and self._hash(fieldfile) == Archive.sha(arcname)

    # --- Einfache Datensätze -------------------------------------------------------------------

    def _upsert(self, kind, entry, mode, values, label, after=None, name_field="name"):
        """Anlegen, aktualisieren oder (Ergänzen) unverändert lassen. `after(obj, created)` gibt Details zurück."""
        obj, how = self._find(kind, entry, name_field)
        if how == "name" and _uuid(entry.get("uid")):
            self.report.warnings.append(f"{label}: über den Namen zugeordnet.")
        if obj is None:
            obj = MODELS[kind](**values)
            if _uuid(entry.get("uid")):
                obj.uid = _uuid(entry["uid"])
            if not self._clean(obj, label):
                return None
            details = after(obj, True) if after else []
            if obj.pk is None:
                obj.save()
            self.report.count(kind, "created", label, details)
        elif mode in (ADD, DEPENDENCY):
            self.report.count(kind, "skipped" if mode == ADD else "unchanged")
        else:
            details = self._apply(obj, values)
            if not self._clean(obj, label):
                return None
            details += after(obj, False) if after else []
            obj.save()
            self.report.count(kind, "updated" if details else "unchanged", label, details)
        self._remember(kind, entry, obj, name_field)
        return obj

    def _label(self, kind, entry, name_field="name"):
        return f"{KINDS[kind][1]} „{entry.get(name_field) or '?'}“"

    def _finishing(self, entry, mode):
        label = self._label("finishings", entry)
        values = {
            "name": self._text(entry, "name", label).strip(),
            "effect": self._text(entry, "effect", label, Finishing.Effect.PRINT),
            "sort_order": self._int(entry, "sort_order", label),
        }
        return self._upsert("finishings", entry, mode, values, label)

    def _category(self, entry, mode):
        label = self._label("categories", entry)
        values = {"name": self._text(entry, "name", label).strip(), "sort_order": self._int(entry, "sort_order", label)}
        return self._upsert("categories", entry, mode, values, label)

    def _manufacturer(self, entry, mode):
        label = self._label("manufacturers", entry)
        values = {"name": self._text(entry, "name", label).strip(), "website": self._text(entry, "website", label)}
        return self._upsert("manufacturers", entry, mode, values, label)

    def _supplier(self, entry, mode):
        label = self._label("suppliers", entry)
        values = {
            "name": self._text(entry, "name", label).strip(),
            "external_item_fee": self._money(entry, "external_item_fee", label),
        }
        if self.apply_contacts:
            for field in schema.SUPPLIER_CONTACT_FIELDS:
                if field in entry:
                    values[field] = self._text(entry, field, label)
        return self._upsert("suppliers", entry, mode, values, label)

    def _template(self, entry, mode):
        label = self._label("attribute_templates", entry)
        raw = entry.get("values") or []
        if not isinstance(raw, list):
            self.report.errors.append(f"{label}: „values“ muss eine Liste sein.")
            raw = []
        values = {
            "name": self._text(entry, "name", label).strip(),
            "attribute_name": self._text(entry, "attribute_name", label),
            "values": "\n".join(str(v) for v in raw),
            "sort_order": self._int(entry, "sort_order", label),
        }
        return self._upsert("attribute_templates", entry, mode, values, label)

    def _color(self, entry, mode):
        label = self._label("colors", entry)
        values = {
            "name": self._text(entry, "name", label).strip(),
            "hex": self._text(entry, "hex", label).lower(),
            "sort_order": self._int(entry, "sort_order", label),
        }
        shades = []
        for shade in entry.get("shades") or []:
            if not isinstance(shade, dict):
                continue
            finishing = self._ref("finishings", shade, "finishing", label, "Veredelung", required=True)
            if finishing:
                shades.append((finishing, self._text(shade, "cmyk", label), self._text(shade, "code", label)))

        def after(color, created):
            if color.pk is None:
                color.save()
            details = []
            existing = {s.finishing_id: s for s in color.shades.all()}
            for finishing, cmyk, code in shades:
                shade = existing.pop(finishing.pk, None)
                if shade is None:
                    shade = ColorShade(color=color, finishing=finishing, cmyk=cmyk, code=code)
                    if self._clean(shade, label, exclude=["color"]):
                        shade.save()
                        if not created:
                            details.append(f"{finishing}: neu")
                elif (shade.cmyk, shade.code) != (cmyk, code):
                    details += [f"{finishing}: {d}" for d in self._apply(shade, {"cmyk": cmyk, "code": code})]
                    if self._clean(shade, label, exclude=["color"]):
                        shade.save()
            for shade in existing.values():
                details.append(f"{shade.finishing}: entfällt")
                shade.delete()
            return details

        return self._upsert("colors", entry, mode, values, label, after)

    def _font(self, entry, mode):
        label = self._label("fonts", entry)
        arcname = entry.get("file")

        def after(font, created):
            if self._same_file(font.file, arcname):
                return []
            data = self._data(arcname, label, "font")
            if data is None:
                return []
            self._store(font, "file", arcname, data)
            if not created:
                self.changed_fonts.add(font.pk)
                return ["Schriftdatei ersetzt"]
            return []

        return self._upsert("fonts", entry, mode, {"name": self._text(entry, "name", label).strip()}, label, after)

    def _motif(self, entry, mode):
        label = self._label("motifs", entry)
        values = {
            "name": self._text(entry, "name", label).strip(),
            "remove_background": self._bool(entry, "remove_background", label),
        }

        def after(motif, created):
            details = []
            for field, kind in (("source", "motif_source"), ("image", "image")):
                arcname = entry.get(field)
                if self._same_file(getattr(motif, field), arcname):
                    continue
                data = self._data(arcname, label, kind)
                if data is None:
                    continue
                self._store(motif, field, arcname, data)
                if not created:
                    details.append("Originaldatei ersetzt" if field == "source" else "Bild ersetzt")
                    self.changed_motifs.add(motif.pk)
            return details

        return self._upsert("motifs", entry, mode, values, label, after)

    # --- Artikel -------------------------------------------------------------------------------

    def _find_product(self, entry, supplier):
        uid = _uuid(entry.get("uid"))
        if uid:
            product = Product.objects.filter(uid=uid).first()
            if product:
                return product, "uid"
        sku = entry.get("supplier_sku")
        if supplier and isinstance(sku, str) and sku.strip():
            matches = list(Product.objects.filter(supplier=supplier, supplier_sku__iexact=sku.strip())[:2])
            if len(matches) == 1:
                return matches[0], "sku"
        return None, None

    def _product(self, entry):
        name = self._text(entry, "name", "Artikel").strip()
        label = f"Artikel „{name or '?'}“"
        errors_before = len(self.report.errors)
        values = {
            "name": name,
            "description": self._text(entry, "description", label),
            "category": self._ref("categories", entry, "category", label, "Kategorie"),
            "manufacturer": self._ref("manufacturers", entry, "manufacturer", label, "Hersteller"),
            "supplier": self._ref("suppliers", entry, "supplier", label, "Lieferant", required=True),
            "supplier_sku": self._text(entry, "supplier_sku", label),
            "shipper": self._ref("suppliers", entry, "shipper", label, "Versender"),
            "shipper_sku": self._text(entry, "shipper_sku", label),
            "external_fee": self._money(entry, "external_fee", label, None, allow_none=True),
            "base_price": self._money(entry, "base_price", label),
            "is_active": self._bool(entry, "is_active", label, True),
            "sort_order": self._int(entry, "sort_order", label),
        }
        if len(self.report.errors) > errors_before:
            return
        product, how = self._find_product(entry, values["supplier"])
        if how == "sku" and entry.get("uid"):  # ohne uid (Lieferantenliste) ist das der normale Weg
            self.report.warnings.append(f"{label}: über Lieferant und Artikelnummer zugeordnet.")
        if product is None:
            product = Product(**values)
            if _uuid(entry.get("uid")):
                product.uid = _uuid(entry["uid"])
            if not self._clean(product, label):
                return
            product.save()
            self.seen_products.add(product.pk)
            details = self._product_parts(product, entry, label, created=True)
            self.report.count("products", "created", label, details)
            self.touched.add(product.pk)
            return
        self.seen_products.add(product.pk)
        if self.mode == ADD:
            self.report.count("products", "skipped")
            return
        old_price = product.base_price
        details = self._apply(product, values)
        if not self._clean(product, label):
            return
        product.save()
        if old_price != product.base_price:
            self._warn_open_round(product, label)
        details += self._product_parts(product, entry, label, created=False)
        self.report.count("products", "updated" if details else "unchanged", label, details)

    def _warn_open_round(self, product, label):
        warn_open_round(self.report, product, label)

    def _product_parts(self, product, entry, label, created):
        details = []
        details += self._attributes(product, entry, label, created)
        details += self._variants(product, entry, label, created)
        details += self._product_finishings(product, entry, label, created)
        fields, field_details, obsolete_fields = self._personalization(product, entry, label, created)
        details += field_details
        if self.archive.include_media:
            details += self._size_chart(product, entry, label, created)
            details += self._images(product, entry, label, created, fields)
        details += self._remove_fields(product, obsolete_fields, label)
        return details

    def _list(self, entry, key, label):
        value = entry.get(key) or []
        if not isinstance(value, list):
            self.report.errors.append(f"{label}: „{key}“ muss eine Liste sein.")
            return []
        return [item for item in value if isinstance(item, dict)]

    def _attributes(self, product, entry, label, created):
        details = []
        existing = {a.name.lower(): a for a in product.attributes.prefetch_related("values")}
        kept = set()
        for item in self._list(entry, "attributes", label):
            name = self._text(item, "name", label).strip()
            sort_order = self._int(item, "sort_order", label)
            attribute = existing.get(name.lower())
            if attribute is None:
                attribute = Attribute(product=product, name=name, sort_order=sort_order)
                if not self._clean(attribute, label, exclude=["product"]):
                    continue
                attribute.save()
                if not created:
                    details.append(f"Merkmal „{name}“ neu")
            else:
                changes = self._apply(attribute, {"name": name, "sort_order": sort_order})
                if changes:
                    attribute.save()
                    details += [f"Merkmal „{name}“: {c}" for c in changes if not c.startswith("Reihenfolge")]
            kept.add(attribute.pk)
            values = {v.value.lower(): v for v in attribute.values.all()}
            kept_values = set()
            for value_entry in self._list(item, "values", label):
                text = self._text(value_entry, "value", label).strip()
                data = {
                    "value": text,
                    "surcharge": self._money(value_entry, "surcharge", label),
                    "sort_order": self._int(value_entry, "sort_order", label),
                }
                value = values.get(text.lower())
                if value is None:
                    value = AttributeValue(attribute=attribute, **data)
                    if not self._clean(value, label, exclude=["attribute"]):
                        continue
                    value.save()
                    if not created:
                        details.append(f"{name}: Wert „{text}“ neu")
                else:
                    changes = self._apply(value, data)
                    if changes:
                        value.save()
                        details += [f"{name} „{text}“: {c}" for c in changes if not c.startswith("Reihenfolge")]
                kept_values.add(value.pk)
            for value in attribute.values.exclude(pk__in=kept_values):
                if Variant.objects.filter(values=value, order_items__isnull=False).exists():
                    self.report.warnings.append(f"{label}: „{name}: {value.value}“ wurde schon bestellt und bleibt (nicht lieferbar).")
                    Variant.objects.filter(values=value).update(is_available=False)
                else:
                    details.append(f"{name}: Wert „{value.value}“ entfällt")
                    value.delete()
        for attribute in product.attributes.exclude(pk__in=kept):
            if Variant.objects.filter(values__attribute=attribute, order_items__isnull=False).exists():
                self.report.warnings.append(f"{label}: Merkmal „{attribute.name}“ wurde schon bestellt und bleibt.")
            else:
                details.append(f"Merkmal „{attribute.name}“ entfällt")
                attribute.delete()
        try:
            sync_variants(product)
        except ValidationError as error:
            self.report.errors.append(f"{label}: {error.messages[0]}")
        return details

    def _variants(self, product, entry, label, created):
        details = []
        by_values = {}
        for variant in product.variants.prefetch_related("values__attribute"):
            key = frozenset((v.attribute.name.lower(), v.value.lower()) for v in variant.values.all())
            by_values[key] = variant
        matched = set()
        for item in self._list(entry, "variants", label):
            raw = item.get("values") or {}
            if not isinstance(raw, dict):
                self.report.errors.append(f"{label}: Variante mit unerwartetem Aufbau.")
                continue
            key = frozenset((str(k).lower(), str(v).lower()) for k, v in raw.items())
            variant = by_values.get(key)
            name = " / ".join(str(v) for v in raw.values()) or "Standard"
            if variant is None:
                self.report.warnings.append(f"{label}: Variante „{name}“ passt zu keiner Kombination der Merkmale.")
                continue
            matched.add(variant.pk)
            changes = self._apply(variant, {
                "is_available": self._bool(item, "is_available", label, True),
                "supplier_sku": self._text(item, "supplier_sku", label),
                "price_override": self._money(item, "price_override", label, None, allow_none=True),
            })
            if changes:
                if not self._clean(variant, label, exclude=["product", "key"]):
                    continue
                variant.save()
                if not created:
                    details += [f"Variante {name}: {c}" for c in changes]
        if self.mode == SYNC:  # Varianten, die die Datei nicht nennt, sind nicht lieferbar
            for variant in by_values.values():
                if variant.pk not in matched and variant.is_available:
                    variant.is_available = False
                    variant.save(update_fields=["is_available"])
                    if not created:
                        details.append(f"Variante {variant.label}: nicht in der Datei: lieferbar: ja → nein")
        return details

    def _product_finishings(self, product, entry, label, created):
        details = []
        existing = {pf.finishing_id: pf for pf in product.finishings.select_related("finishing")}
        changed = False
        for item in self._list(entry, "finishings", label):
            finishing = self._ref("finishings", item, "finishing", label, "Veredelung", required=True)
            if finishing is None:
                continue
            data = {
                "surcharge": self._money(item, "surcharge", label),
                "personalization_surcharge": self._money(item, "personalization_surcharge", label),
                "sort_order": self._int(item, "sort_order", label),
            }
            pf = existing.pop(finishing.pk, None)
            if pf is None:
                pf = ProductFinishing(product=product, finishing=finishing, **data)
                if self._clean(pf, label, exclude=["product"]):
                    pf.save()
                    changed = True
                    if not created:
                        details.append(f"Veredelung „{finishing}“ neu")
            else:
                changes = self._apply(pf, data)
                if changes:
                    pf.save()
                    changed = changed or any(c.startswith("Reihenfolge") for c in changes)
                    details += [f"Veredelung „{finishing}“: {c}" for c in changes if not c.startswith("Reihenfolge")]
        for pf in existing.values():
            details.append(f"Veredelung „{pf.finishing}“ entfällt")
            pf.delete()
            changed = True
        if changed and not created:
            self.touched.add(product.pk)  # Effekte und Fassungen je Veredelung neu erzeugen
        return details

    def _personalization(self, product, entry, label, created):
        """Felder anlegen und aktualisieren. Gibt (uid -> Feld, Details, nicht mehr enthaltene Felder) zurück."""
        details, by_uid = [], {}
        existing = list(product.personalization_fields.all())
        kept = set()
        for item in self._list(entry, "personalization_fields", label):
            uid = _uuid(item.get("uid"))
            data = {
                "label": self._text(item, "label", label, "Name").strip(),
                "required": self._bool(item, "required", label),
                "max_length": self._int(item, "max_length", label, 15),
                "allowed_chars": self._text(item, "allowed_chars", label, PersonalizationField.AllowedChars.LETTERS),
                "extra_chars": self._text(item, "extra_chars", label),
                "text_case": self._text(item, "text_case", label, PersonalizationField.TextCase.UPPER),
                "surcharge": self._money(item, "surcharge", label),
                "sort_order": self._int(item, "sort_order", label),
            }
            field = next((f for f in existing if uid and f.uid == uid), None)
            field = field or next((f for f in existing if f.pk not in kept and f.label.lower() == data["label"].lower()), None)
            if field is None:
                field = PersonalizationField(product=product, **data)
                if uid and not PersonalizationField.objects.filter(uid=uid).exists():
                    field.uid = uid
                if not self._clean(field, label, exclude=["product"]):
                    continue
                field.save()
                if not created:
                    details.append(f"Personalisierung „{data['label']}“ neu")
            else:
                changes = self._apply(field, data)
                if changes:
                    if not self._clean(field, label, exclude=["product"]):
                        continue
                    field.save()
                    details += [f"Personalisierung „{field.label}“: {c}" for c in changes if not c.startswith("Reihenfolge")]
            kept.add(field.pk)
            if item.get("uid"):
                by_uid[str(item["uid"]).lower()] = field
        return by_uid, details, [f for f in existing if f.pk not in kept]

    def _remove_fields(self, product, fields, label):
        from orders.models import OrderItemPersonalization

        details = []
        for field in fields:
            if OrderItemPersonalization.objects.filter(field=field).exists():
                self.report.warnings.append(f"{label}: Personalisierung „{field.label}“ wurde schon bestellt und bleibt.")
            elif field.layers.exists():
                self.report.warnings.append(f"{label}: Personalisierung „{field.label}“ wird in einem Design verwendet und bleibt.")
            else:
                details.append(f"Personalisierung „{field.label}“ entfällt")
                field.delete()
        return details

    def _size_chart(self, product, entry, label, created):
        arcname = entry.get("size_chart")
        if not arcname:
            if product.size_chart:
                product.size_chart = ""
                product.save()
                return ["Größentabelle entfällt"]
            return []
        if self._same_file(product.size_chart, arcname):
            return []
        data = self._data(arcname, label, "image")
        if data is None:
            return []
        self._store(product, "size_chart", arcname, data)
        product.save()
        return [] if created else ["Größentabelle ersetzt"]

    def _images(self, product, entry, label, created, fields):
        details = []
        existing = {img.uid: img for img in product.images.all()}
        kept = set()
        for item in self._list(entry, "images", label):
            image_label = f"{label}, Bild {len(kept) + 1}"
            uid = _uuid(item.get("uid"))
            image = existing.get(uid)
            arcname = item.get("file")
            if not arcname:
                self.report.warnings.append(f"{image_label}: Die Datei fehlte schon beim Export und wird übersprungen.")
                if image:
                    kept.add(image.pk)
                continue
            design_entry = item.get("design")
            if design_entry is not None and not isinstance(design_entry, dict):
                self.report.errors.append(f"{image_label}: „design“ hat einen unerwarteten Aufbau.")
                continue
            if image is None:
                image = ProductImage(product=product)
                if uid and not ProductImage.objects.filter(uid=uid).exists():
                    image.uid = uid
                state = "new"
            else:
                state = "existing"
            image._skip_renditions = True
            image_details = self._apply(image, {
                "alt_text": self._text(item, "alt_text", image_label),
                "sort_order": self._int(item, "sort_order", image_label),
            }) if state == "existing" else []
            if state == "new":
                image.alt_text = self._text(item, "alt_text", image_label)
                image.sort_order = self._int(item, "sort_order", image_label)
            image_details = [c for c in image_details if not c.startswith("Reihenfolge")]

            design = getattr(image, "design", None) if state == "existing" else None
            current_photo = (design.template if design else image.image) if state == "existing" else None
            photo_changed = state == "new" or not self._same_file(current_photo, arcname)
            data = None
            if photo_changed or (design_entry and not design) or (not design_entry and design):
                data = self._data(arcname, image_label, "image")
                if data is None:
                    continue
            if photo_changed:
                self._store(image, "image", arcname, data)
                if state == "existing":
                    image_details.append("Foto ersetzt")
            original = item.get("original")
            if original and not self._same_file(image.original, original):
                original_data = self._data(original, image_label, "image")
                if original_data is not None:
                    self._store(image, "original", original, original_data)
            if not self._clean(image, image_label, exclude=["product"]):
                continue
            image.save()
            if photo_changed:
                self.changed_images.add(image.pk)
            kept.add(image.pk)

            restrict = self._restrict(product, item, image_label)
            if restrict is not None and set(image.restrict_to.values_list("pk", flat=True)) != {v.pk for v in restrict}:
                if state == "existing":
                    image_details.append("„gilt nur für“ geändert")
                image.restrict_to.set(restrict)

            image_details += self._design(product, image, design, design_entry, arcname, data, photo_changed, fields, image_label)
            if state == "new" and not created:
                details.append("Bild neu")
            elif image_details:
                details += [f"Bild {len(kept)}: {d}" for d in image_details]
        for image in product.images.exclude(pk__in=kept):
            details.append("Bild entfällt")
            image.delete()
        return details

    def _restrict(self, product, item, label):
        raw = item.get("restrict_to") or []
        if not isinstance(raw, list):
            self.report.errors.append(f"{label}: „restrict_to“ muss eine Liste sein.")
            return None
        values = []
        for pair in raw:
            if not isinstance(pair, dict):
                continue
            value = AttributeValue.objects.filter(
                attribute__product=product, attribute__name__iexact=str(pair.get("attribute", "")),
                value__iexact=str(pair.get("value", "")),
            ).first()
            if value is None:
                self.report.errors.append(f"{label}: „gilt nur für {pair.get('attribute')}: {pair.get('value')}“ gibt es am Artikel nicht.")
                continue
            values.append(value)
        return values

    def _design(self, product, image, design, design_entry, arcname, data, photo_changed, fields, label):
        details = []
        if not design_entry:
            if design:
                image.finishing_images.all().delete()
                if not photo_changed:  # Artikelbild zeigt wieder das Foto
                    self._store(image, "image", arcname, data)
                    image.save()
                    self.changed_images.add(image.pk)
                design.delete()
                details.append("Design entfernt")
            return details
        if design is None:
            design = Design(image=image)
            self._store(design, "template", arcname, data or self.archive.read(arcname))
            design.save()
            details.append("Design neu")
        elif photo_changed:
            self._store(design, "template", arcname, data)
            design.save()
            image.finishing_images.all().delete()
        layers = []
        for index, item in enumerate(self._list(design_entry, "layers", label)):
            layer = self._layer(design, item, fields, label)
            if layer is not None:
                layers.append(layer)
        current = [self._layer_key(layer) for layer in design.layers.all()]
        wanted = [self._layer_key(layer) for layer in layers]
        if current != wanted:
            design.layers.all().delete()
            for layer in layers:
                layer.save()
            if current:
                details.append("Design geändert")
            self.touched.add(product.pk)
        elif photo_changed:
            self.touched.add(product.pk)
        return details

    def _layer(self, design, item, fields, label):
        kind = self._text(item, "kind", label)
        corners = item.get("corners")
        if not (
            isinstance(corners, list) and len(corners) == 4
            and all(isinstance(p, list) and len(p) == 2 and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in p) for p in corners)
        ):
            self.report.errors.append(f"{label}: Ebene ohne gültige Eckpunkte.")
            return None
        personalization = None
        if item.get("personalization"):
            personalization = fields.get(str(item["personalization"]).lower())
            if personalization is None:
                self.report.errors.append(f"{label}: Ebene verweist auf eine unbekannte Personalisierung.")
                return None
        layer = Layer(
            design=design, kind=kind,
            motif=self._ref("motifs", item, "motif", label, "Motiv"),
            text=self._text(item, "text", label),
            font=self._ref("fonts", item, "font", label, "Schrift"),
            color=self._text(item, "color", label),
            cmyk=self._text(item, "cmyk", label),
            palette_color=self._ref("colors", item, "palette_color", label, "Farbe"),
            personalization=personalization,
            corners=corners,
            visible=self._bool(item, "visible", label, True),
            sort_order=self._int(item, "sort_order", label),
        )
        if kind == Layer.Kind.MOTIF and layer.motif is None:
            self.report.errors.append(f"{label}: Motiv-Ebene ohne Motiv.")
            return None
        if kind == Layer.Kind.TEXT and layer.font is None:
            self.report.errors.append(f"{label}: Text-Ebene ohne Schrift.")
            return None
        if not self._clean(layer, label, exclude=["design"]):
            return None
        return layer

    @staticmethod
    def _layer_key(layer):
        return (
            layer.kind, layer.motif_id, layer.text, layer.font_id, layer.color, layer.cmyk, layer.palette_color_id,
            layer.personalization_id, json.dumps(layer.corners), layer.visible, layer.sort_order,
        )


def run_import(archive, mode=MERGE, sections=None, apply_contacts=True, dry_run=True):
    """Import ausführen (dry_run: nur Vorschau). Gibt den Bericht zurück."""
    return Importer(archive, mode, sections, apply_contacts, dry_run).run()
