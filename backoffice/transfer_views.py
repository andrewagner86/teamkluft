"""Import und Export des Katalogs im Backoffice. Die Logik liegt in catalog.transfer."""

from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from catalog.models import CatalogImport
from catalog.transfer import export, jobs, spreadsheet
from catalog.transfer.forms import MODE_HELP, ExportForm, ImportOptionsForm, ImportUploadForm
from catalog.transfer.importer import KINDS, ImportFileError
from shop.models import ShopSettings

from .decorators import admin_required

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


HISTORY_SIZE = 20


def _summary(result):
    """Kurzfassung eines Ergebnisses, z. B. „3 Artikel neu, 5 Artikel geändert, 2 weitere Änderungen“."""
    counts = result.get("counts", {})
    products = counts.get("products", {})
    parts = [
        f"{products[state]} Artikel {text}"
        for state, text in (("created", "neu"), ("updated", "geändert"), ("skipped", "übersprungen"))
        if products.get(state)
    ]
    others = sum(c.get("created", 0) + c.get("updated", 0) for kind, c in counts.items() if kind != "products")
    if others:
        parts.append(f"{others} weitere Änderung{'en' if others != 1 else ''}")
    return ", ".join(parts) or "keine Änderungen"


def _history():
    rows = []
    done = CatalogImport.objects.filter(status=CatalogImport.Status.DONE).select_related("user")
    for imp in done.order_by("-finished_at", "-id")[:HISTORY_SIZE]:
        price_list = imp.kind == CatalogImport.Kind.PRICES
        rows.append({
            "imp": imp,
            "mode": "–" if price_list else imp.get_mode_display(),
            "sections": "Preise" if price_list else ", ".join(jobs.SECTION_LABELS.get(s, s) for s in imp.sections),
            "summary": _summary(imp.result),
            "warnings": len(imp.result.get("warnings", [])),
        })
    return rows


def _transfer_page(request, export_form=None, upload_form=None, status=200):
    return render(request, "backoffice/catalog/transfer.html", {
        "form": export_form or ExportForm(),
        "upload_form": upload_form or ImportUploadForm(),
        "mode_help": MODE_HELP,
        "pending": CatalogImport.objects.filter(status=CatalogImport.Status.PENDING).select_related("user")[:5],
        "history": _history(),
    }, status=status)


@admin_required
@require_GET
def transfer(request):
    return _transfer_page(request)


@admin_required
@require_POST
def catalog_export(request):
    form = ExportForm(request.POST)
    if not form.is_valid():
        return _transfer_page(request, export_form=form, status=400)
    shop_name = ShopSettings.load().name
    if form.is_price_list:
        return FileResponse(
            spreadsheet.build(form.options(), shop_name), as_attachment=True,
            filename=spreadsheet.filename(shop_name), content_type=XLSX,
        )
    archive = export.build_archive(form.options(), shop_name)
    return FileResponse(
        archive, as_attachment=True, filename=export.filename(shop_name), content_type="application/zip"
    )


@admin_required
@require_GET
def catalog_export_summary(request):
    """Umfang der Auswahl für die Anzeige neben dem Knopf."""
    form = ExportForm(request.GET)
    if not form.is_valid():
        errors = [e for errors in form.errors.values() for e in errors]
        return JsonResponse({"errors": errors}, status=400)
    if form.is_price_list:
        return JsonResponse({"price_list": True, **spreadsheet.summary(form.options())})
    return JsonResponse(export.summary(form.options()))


# --- Import ------------------------------------------------------------------------------------


@admin_required
@require_POST
def catalog_import_upload(request):
    form = ImportUploadForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            catalog_import = jobs.create(form.cleaned_data["file"], request.user)
        except ImportFileError as error:
            form.add_error("file", str(error))
        else:
            catalog_import.mode = form.cleaned_data["mode"]
            catalog_import.save(update_fields=["mode"])
            return redirect("backoffice:catalog_import", catalog_import.pk)
    return _transfer_page(request, upload_form=form, status=400)


def _counts(result):
    """Zeilen der Übersicht: nur Arten, bei denen etwas zu zählen ist."""
    rows = []
    for kind, (_, _, plural) in KINDS.items():
        counts = result["counts"].get(kind, {})
        if any(counts.values()):
            rows.append({"label": plural, **counts})
    return rows


def _changes(result):
    """Änderungen gruppiert nach Art, in der Reihenfolge der Arten."""
    groups = []
    for kind, (_, _, plural) in KINDS.items():
        items = [c for c in result["changes"] if c["kind"] == kind]
        if items:
            groups.append({"label": plural, "items": items})
    return groups


def _form_kwargs(info):
    return {
        "available_sections": info["sections"], "has_contacts": info["has_contacts"],
        "price_list": info.get("price_list", False),
    }


@admin_required
@require_http_methods(["GET", "POST"])
def catalog_import(request, pk):
    catalog_import = get_object_or_404(CatalogImport.objects.select_related("user"), pk=pk)
    if catalog_import.status == CatalogImport.Status.DONE:
        if request.method == "POST":
            return redirect("backoffice:catalog_import", pk)
        result = catalog_import.result
        return render(request, "backoffice/catalog/import.html", {
            "imp": catalog_import, "done": True, "rows": _counts(result), "groups": _changes(result),
            "warnings": result.get("warnings", []), "errors": [], "price_list": jobs.is_price_list(catalog_import),
        })

    try:
        with jobs.source_of(catalog_import) as source:
            info = jobs.file_info(source)
    except ImportFileError as error:
        messages.error(request, str(error))
        jobs.discard(catalog_import)
        return redirect("backoffice:catalog_transfer")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "discard":
            jobs.discard(catalog_import)
            messages.success(request, "Der Import wurde verworfen.")
            return redirect("backoffice:catalog_transfer")
        form = ImportOptionsForm(request.POST, instance=catalog_import, **_form_kwargs(info))
        if form.is_valid():
            form.save()
            if action == "apply":
                report = jobs.apply(catalog_import)
                if report.errors:
                    messages.error(request, "Der Import wurde nicht übernommen. Bitte die Fehler unten beheben.")
                elif info.get("price_list"):
                    messages.success(request, "Die Preisliste wurde übernommen.")
                else:
                    messages.success(request, "Der Katalog wurde übernommen.")
            return redirect("backoffice:catalog_import", pk)
    else:
        form = ImportOptionsForm(instance=catalog_import, **_form_kwargs(info))

    # Bei ungültiger Auswahl zeigt die Vorschau weiter die zuletzt gespeicherten Optionen.
    report = jobs.preview(CatalogImport.objects.get(pk=pk))
    result = report.as_dict()
    return render(request, "backoffice/catalog/import.html", {
        "imp": catalog_import, "done": False, "form": form, "info": info,
        "rows": _counts(result), "groups": _changes(result),
        "warnings": result["warnings"], "errors": result["errors"],
        "section_labels": jobs.SECTION_LABELS, "price_list": info.get("price_list", False),
    }, status=200 if not form.errors else 400)


@admin_required
@require_GET
def catalog_import_backup(request, pk):
    catalog_import = get_object_or_404(CatalogImport, pk=pk)
    if not catalog_import.backup:
        raise Http404
    stamp = timezone.localtime(catalog_import.finished_at or catalog_import.created_at)
    return FileResponse(
        catalog_import.backup.open("rb"), as_attachment=True, content_type="application/zip",
        filename=f"teamkluft-sicherung-{stamp:%Y-%m-%d-%H%M}.zip",
    )


@admin_required
@require_GET
def catalog_import_protocol(request, pk):
    catalog_import = get_object_or_404(CatalogImport, pk=pk, status=CatalogImport.Status.DONE)
    result = catalog_import.result
    stamp = timezone.localtime(catalog_import.finished_at)
    lines = [
        f"Katalog-Import {catalog_import.filename}",
        f"übernommen am {stamp:%d.%m.%Y %H:%M} von {catalog_import.user or 'unbekannt'}",
        "Preisliste (Excel): nur vorhandene Artikel geändert" if jobs.is_price_list(catalog_import)
        else f"{catalog_import.get_kind_display()}, Betriebsart: {catalog_import.get_mode_display()}",
        "",
    ]
    for row in _counts(result):
        lines.append(f"{row['label']}: {row['created']} neu, {row['updated']} geändert, "
                     f"{row['unchanged']} unverändert, {row['skipped']} übersprungen")
    for group in _changes(result):
        lines += ["", group["label"]]
        for item in group["items"]:
            lines.append(f"  {item['label']} ({'neu' if item['state'] == 'created' else 'geändert'})")
            lines += [f"    - {detail}" for detail in item["details"]]
    if result.get("warnings"):
        lines += ["", "Hinweise"] + [f"  - {w}" for w in result["warnings"]]
    response = HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="teamkluft-import-{stamp:%Y-%m-%d-%H%M}.txt"'
    return response
