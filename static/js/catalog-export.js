// Exportformular des Katalogs: Artikeloptionen nur mit dem Bereich „Artikel“, Kategorien nur bei
// „nur aus bestimmten Kategorien“, und neben dem Knopf der Umfang der aktuellen Auswahl.
// Für die Preisliste gilt nur die Auswahl der Artikel; Bereiche, Bilder und Kontakte sind dann aus.
(function () {
  const form = document.querySelector("[data-export-form]");
  if (!form) return;

  const summary = form.querySelector("[data-export-summary]");
  const productOptions = form.querySelector("[data-product-options]");
  const categoryList = form.querySelector("[data-category-list]");
  const rightsHint = form.querySelector("[data-rights-hint]");
  const missingHint = form.querySelector("[data-missing-hint]");
  const missingText = form.querySelector("[data-missing-text]");
  const button = form.querySelector('button[type="submit"]');
  const label = form.querySelector("[data-export-label]");
  const priceHelp = form.querySelector("[data-price-help]");
  const catalogOnly = form.querySelectorAll("[data-catalog-only]");
  let timer = null;
  let request = 0;

  function plural(count, one, many) {
    return `${count.toLocaleString("de-DE")} ${count === 1 ? one : many}`;
  }

  function size(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / 1024 / 1024).toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB`;
  }

  function updateVisibility() {
    const prices = form.querySelector('input[name="format"][value="prices"]').checked;
    catalogOnly.forEach((element) => { element.disabled = prices; });
    priceHelp.hidden = !prices;
    label.textContent = prices ? label.dataset.prices : label.dataset.catalog;
    const withProducts = prices || form.querySelector('input[name="sections"][value="products"]').checked;
    productOptions.disabled = !withProducts;
    const byCategory = form.querySelector('input[name="scope"][value="categories"]').checked;
    categoryList.hidden = !byCategory;
  }

  async function updateSummary() {
    const current = ++request;
    const params = new URLSearchParams(new FormData(form));
    params.delete("csrfmiddlewaretoken");
    summary.textContent = "wird berechnet …";
    try {
      const response = await fetch(`${form.dataset.summaryUrl}?${params}`, { headers: { Accept: "application/json" } });
      const data = await response.json();
      if (current !== request) return;  // inzwischen neu gewählt
      if (!response.ok) {
        summary.textContent = (data.errors || ["Bitte die Auswahl prüfen."]).join(" ");
        button.disabled = true;
        rightsHint.hidden = missingHint.hidden = true;
        return;
      }
      button.disabled = false;
      if (data.price_list) {
        summary.textContent = `${plural(data.products, "Artikel", "Artikel")} mit ${plural(data.variants, "Variante", "Varianten")}`;
        rightsHint.hidden = missingHint.hidden = true;
        return;
      }
      const parts = [plural(data.counts.products, "Artikel", "Artikel")];
      if (data.files) parts.push(plural(data.files, "Datei", "Dateien"), `ca. ${size(data.bytes)}`);
      summary.textContent = parts.join(", ");
      rightsHint.hidden = !(data.has_fonts || data.has_motifs);
      missingHint.hidden = !data.missing;
      if (data.missing) {
        missingText.textContent = `${plural(data.missing, "Datei fehlt", "Dateien fehlen")} im Medienordner und ${data.missing === 1 ? "wird" : "werden"} übersprungen.`;
      }
    } catch (error) {
      if (current === request) summary.textContent = "";
    }
  }

  form.addEventListener("change", () => {
    updateVisibility();
    clearTimeout(timer);
    timer = setTimeout(updateSummary, 250);
  });

  updateVisibility();
  updateSummary();
})();
