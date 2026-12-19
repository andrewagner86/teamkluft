// Variantenauswahl auf der Artikelseite: Preis, Verfügbarkeit und Bilder folgen der Auswahl.
(function () {
  "use strict";

  const data = JSON.parse(document.getElementById("product-data").textContent);
  const form = document.querySelector("[data-variant-form]");
  const priceEl = document.querySelector("[data-price]");
  const availabilityEl = document.querySelector("[data-availability]");
  const gallery = document.querySelector("[data-gallery]");
  const selects = Array.from(form.querySelectorAll("select[data-attribute]"));
  const euro = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });

  const variantsByKey = new Map(data.variants.map((v) => [v.key, v]));

  function selectedValues() {
    return selects.map((s) => s.value).filter(Boolean).map(Number);
  }

  function keyFor(values) {
    return values.slice().sort((a, b) => a - b).join("-");
  }

  function priceLabel(variants) {
    const prices = variants.filter((v) => v.available).map((v) => Number(v.price));
    if (!prices.length) return "nicht lieferbar";
    const min = Math.min(...prices);
    return min === Math.max(...prices) ? euro.format(min) : "ab " + euro.format(min);
  }

  // Gleiche Regel wie catalog.services.select_images
  function imagesFor(values) {
    const selected = new Set(values);
    const specific = data.images.filter((img) => img.restrict.length && img.restrict.every((id) => selected.has(id)));
    return specific.length ? specific : data.images.filter((img) => !img.restrict.length);
  }

  function renderImages(values) {
    const images = imagesFor(values);
    const current = Array.from(gallery.querySelectorAll("img")).map((img) => img.getAttribute("src"));
    if (images.length && images.map((i) => i.url).join() === current.join()) return;
    gallery.replaceChildren(
      ...(images.length
        ? images.map((img) => Object.assign(document.createElement("img"), { src: img.url, alt: img.alt }))
        : [Object.assign(document.createElement("div"), { className: "no-image", textContent: "Kein Bild" })])
    );
  }

  function update() {
    const values = selectedValues();
    renderImages(values);

    if (values.length === selects.length) {
      const variant = variantsByKey.get(keyFor(values));
      if (variant && variant.available) {
        priceEl.textContent = euro.format(Number(variant.price));
        availabilityEl.textContent = "";
      } else {
        priceEl.textContent = priceLabel(data.variants);
        availabilityEl.textContent = "Diese Kombination ist leider nicht lieferbar.";
      }
    } else {
      // Teilauswahl: Preisspanne der noch möglichen Varianten
      const matching = data.variants.filter((v) => values.every((id) => v.values.includes(id)));
      priceEl.textContent = priceLabel(matching);
      availabilityEl.textContent = "";
    }
  }

  selects.forEach((s) => s.addEventListener("change", update));
  update();
})();
