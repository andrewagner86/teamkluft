"""Ablauf eines Imports im Backoffice: hochladen, prüfen (Vorschau), übernehmen oder verwerfen.

Hochgeladene Dateien und Sicherungen liegen unter private/ (catalog.models.PRIVATE_FOLDER).
Ungenutzte Uploads werden nach einem Tag gelöscht, von den Sicherungen bleiben die letzten zehn.
"""

from datetime import datetime, timedelta

from django.core.files.base import File
from django.utils import timezone

from catalog.models import CatalogImport
from shop.models import ShopSettings

import zipfile
from contextlib import contextmanager

from . import export, schema, spreadsheet, supplier_list
from .importer import KINDS, ImportFileError, open_archive, run_import

Kind = CatalogImport.Kind

PENDING_DAYS = 1
KEEP_BACKUPS = 10


def _delete_files(catalog_import, *fields):
    for name in fields:
        fieldfile = getattr(catalog_import, name)
        if fieldfile:
            fieldfile.storage.delete(fieldfile.name)
            setattr(catalog_import, name, "")


def cleanup():
    """Alte, nicht übernommene Uploads löschen; nur die letzten Sicherungen behalten."""
    for old in CatalogImport.objects.filter(
        status=CatalogImport.Status.PENDING, created_at__lt=timezone.now() - timedelta(days=PENDING_DAYS)
    ):
        _delete_files(old, "file", "backup")
        old.delete()
    with_backup = CatalogImport.objects.exclude(backup="").order_by("-finished_at", "-id")
    for old in with_backup[KEEP_BACKUPS:]:
        _delete_files(old, "backup")
        old.save(update_fields=["backup"])


def create(upload, user):
    """Upload prüfen und als geprüften Import ablegen. ImportFileError bei unbrauchbarer Datei."""
    cleanup()
    upload.seek(0)
    content = upload
    suffix = upload.name.lower().rsplit(".", 1)[-1]
    if suffix == "xlsx" or spreadsheet.is_price_list(upload):
        spreadsheet.PriceList(upload)
        kind, sections, name = Kind.PRICES, [], "import.xlsx"
    elif supplier_list.is_catalog_archive(upload) or (suffix == "zip" and not zipfile.is_zipfile(upload)):
        upload.seek(0)
        with open_archive(upload) as archive:  # meldet auch kaputte ZIP-Dateien
            kind, sections, name = Kind.CATALOG, archive.sections, "import.zip"
    else:  # JSON-Datei oder ZIP-Datei ohne manifest.json: Lieferantenliste, gespeichert als Katalog-Archiv
        content = supplier_list.convert(upload, upload.name)
        kind, sections, name = Kind.SUPPLIER_LIST, [schema.PRODUCTS], "import.zip"
    content.seek(0)
    catalog_import = CatalogImport(user=user, filename=upload.name[:255], kind=kind, sections=sections)
    try:
        catalog_import.file.save(name, File(content), save=False)
    finally:
        if content is not upload:
            content.close()
    catalog_import.save()
    return catalog_import


def is_price_list(catalog_import):
    return catalog_import.kind == Kind.PRICES


def _check_file(catalog_import):
    if not catalog_import.file:
        raise ImportFileError("Die hochgeladene Datei ist nicht mehr vorhanden. Bitte erneut hochladen.")


def archive_of(catalog_import):
    """Geöffnetes Archiv des Imports; mit `with` verwenden, damit die Datei wieder geschlossen wird."""
    _check_file(catalog_import)
    return open_archive(catalog_import.file)


def price_list_of(catalog_import):
    _check_file(catalog_import)
    with catalog_import.file.storage.open(catalog_import.file.name, "rb") as handle:
        return spreadsheet.PriceList(handle)


@contextmanager
def source_of(catalog_import):
    """Archiv oder Preisliste des Imports, je nach Datei."""
    if is_price_list(catalog_import):
        yield price_list_of(catalog_import)
    else:
        with archive_of(catalog_import) as archive:
            yield archive


def _parse_time(value):
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def file_info(archive):
    """Was die Datei mitbringt, für die Anzeige über der Vorschau."""
    if isinstance(archive, spreadsheet.PriceList):
        return {
            "shop": archive.shop, "created_at": archive.created_at, "price_list": True,
            "sections": [], "include_media": True, "has_contacts": False,
            "counts": {"rows": len(archive.rows)},
        }
    manifest = archive.manifest
    return {
        "supplier_list": manifest.get("source") == "supplier_list",
        "supplier": manifest.get("supplier") or "",
        "shop": manifest.get("shop") or "",
        "created_at": _parse_time(manifest.get("created_at")),
        "sections": archive.sections,
        "include_media": archive.include_media,
        "has_contacts": archive.has_contacts,
        "counts": {kind: len(archive.catalog.get(kind, [])) for kind in KINDS},
    }


def _run(catalog_import, dry_run):
    if is_price_list(catalog_import):
        return spreadsheet.run(price_list_of(catalog_import), dry_run=dry_run)
    with archive_of(catalog_import) as archive:
        return run_import(
            archive, catalog_import.mode, catalog_import.sections, catalog_import.apply_contacts, dry_run=dry_run
        )


def preview(catalog_import):
    return _run(catalog_import, dry_run=True)


def apply(catalog_import):
    """Übernehmen, vorher auf Wunsch den aktuellen Katalog sichern. Gibt den Bericht zurück."""
    if catalog_import.make_backup:
        # privat abgelegt, also vollständig; für eine Preisliste genügen die Daten ohne Bilder
        options = export.ExportOptions(include_contacts=True, include_media=not is_price_list(catalog_import))
        with export.build_archive(options, ShopSettings.load().name) as backup:
            catalog_import.backup.save("backup.zip", File(backup), save=False)
    report = _run(catalog_import, dry_run=False)
    if report.errors:
        _delete_files(catalog_import, "backup")
        catalog_import.result = report.as_dict()
        catalog_import.save()
        return report
    catalog_import.status = CatalogImport.Status.DONE
    catalog_import.finished_at = timezone.now()
    catalog_import.result = report.as_dict()
    _delete_files(catalog_import, "file")
    catalog_import.save()
    cleanup()
    return report


def discard(catalog_import):
    _delete_files(catalog_import, "file", "backup")
    catalog_import.delete()


SECTION_LABELS = dict(schema.SECTIONS)
