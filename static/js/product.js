// Artikelseite: Preis, Verfügbarkeit, Bilder und Personalisierungs-Vorschau folgen der Auswahl.
(function () {
  "use strict";

  const P = window.Personalization;
  const data = JSON.parse(document.getElementById("product-data").textContent);
  const form = document.querySelector("[data-variant-form]");
  const priceEl = document.querySelector("[data-price]");
  const availabilityEl = document.querySelector("[data-availability]");
  const gallery = document.querySelector("[data-gallery]");
  const selects = Array.from(form.querySelectorAll("select[data-attribute]"));
  const euro = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
  const measureCtx = document.createElement("canvas").getContext("2d");

  const variantsByKey = new Map(data.variants.map((v) => [v.key, v]));
  const fieldsById = new Map(data.personalization.map((f) => [String(f.id), f]));

  // --- Hilfsfunktionen -----------------------------------------------------------

  function selectedValues() {
    return selects.map((s) => s.value).filter(Boolean).map(Number);
  }

  function keyFor(values) {
    return values.slice().sort((a, b) => a - b).join("-");
  }

  // Gleiche Regel wie catalog.services.select_images
  function imagesFor(images, values) {
    const selected = new Set(values);
    const specific = images.filter((img) => img.restrict.length && img.restrict.every((id) => selected.has(id)));
    return specific.length ? specific : images.filter((img) => !img.restrict.length);
  }

  // Gleiche Regel wie catalog.services.preview_image_for
  function previewImageFor(values) {
    const candidates = data.images.filter((img) => img.preview);
    return (imagesFor(candidates, values)[0] || candidates[0]) || null;
  }

  // --- Personalisierung ---------------------------------------------------------

  const personalizations = Array.from(form.querySelectorAll("[data-personalization]")).map((el) => ({
    el,
    field: fieldsById.get(el.dataset.personalization),
    input: el.querySelector("[data-pers-input]"),
    error: el.querySelector("[data-pers-error]"),
    warning: el.querySelector("[data-pers-warning]"),
    preview: el.querySelector("[data-pers-preview]"),
    image: el.querySelector("[data-pers-image]"),
    text: el.querySelector("[data-pers-text]"),
  }));

  // Schriften laden; bis dahin wird mit der Ersatzschrift gemessen und danach neu gezeichnet.
  const fontsReady = Promise.all(
    data.personalization.map((field) =>
      new FontFace(field.fontFamily, "url(" + field.fontUrl + ")")
        .load()
        .then((face) => document.fonts.add(face))
        .catch(() => null)
    )
  );

  function colorOf(p) {
    const checked = p.el.querySelector("[data-pers-color]:checked");
    return checked ? checked.value : (p.field.colors[0] || { hex: "#000000" }).hex;
  }

  function renderPersonalization(p, values) {
    const text = P.normalize(p.input.value, p.field.case);
    const message = p.input.value.trim() ? P.validate(p.field, text) : "";
    p.error.textContent = message;
    p.input.setAttribute("aria-invalid", message ? "true" : "false");

    const image = p.field.area ? previewImageFor(values) : null;
    const area = image ? p.field.area : P.NEUTRAL_AREA;
    p.preview.classList.toggle("neutral", !image);
    if (image) {
      if (p.image.getAttribute("src") !== image.url) p.image.src = image.url;
      p.image.hidden = false;
    } else {
      p.image.hidden = true;
    }

    Object.assign(p.text.style, {
      left: area[0] + "%",
      top: area[1] + "%",
      width: area[2] + "%",
      height: area[3] + "%",
      fontFamily: '"' + p.field.fontFamily + '", sans-serif',
      color: colorOf(p),
    });
    p.text.textContent = text;

    const box = p.preview.getBoundingClientRect();
    const areaWidth = (box.width * area[2]) / 100;
    const areaHeight = (box.height * area[3]) / 100;
    let readable = true;
    if (text && areaWidth > 0) {
      measureCtx.font = '100px "' + p.field.fontFamily + '", sans-serif';
      const fit = P.fitFontSize(measureCtx.measureText(text).width / 100, areaWidth, areaHeight);
      p.text.style.fontSize = fit.size + "px";
      readable = fit.readable;
    }
    p.warning.textContent = readable ? "" : "Der Name ist sehr lang und wird klein gedruckt – möglicherweise schlecht lesbar.";
    return { text, valid: !message };
  }

  // --- Gesamtdarstellung ---------------------------------------------------------

  function priceLabel(variants) {
    const prices = variants.filter((v) => v.available).map((v) => Number(v.price));
    if (!prices.length) return "nicht lieferbar";
    const min = Math.min(...prices);
    return min === Math.max(...prices) ? euro.format(min) : "ab " + euro.format(min);
  }

  function renderImages(values) {
    const images = imagesFor(data.images, values);
    const current = Array.from(gallery.querySelectorAll("img")).map((img) => img.getAttribute("src"));
    if (images.length && images.map((i) => i.url).join() === current.join()) return;
    gallery.replaceChildren(
      ...(images.length
        ? images.map((img) =>
            Object.assign(document.createElement("img"), {
              src: img.url,
              srcset: img.srcset,
              sizes: "(min-width: 48rem) 50vw, 100vw",
              alt: img.alt,
            })
          )
        : [Object.assign(document.createElement("div"), { className: "no-image", textContent: "Kein Bild" })])
    );
  }

  function update() {
    const values = selectedValues();
    renderImages(values);

    let surcharge = 0;
    personalizations.forEach((p) => {
      const result = renderPersonalization(p, values);
      if (result.text && result.valid) surcharge += Number(p.field.surcharge);
    });

    if (values.length === selects.length) {
      const variant = variantsByKey.get(keyFor(values));
      if (variant && variant.available) {
        priceEl.textContent = euro.format(Number(variant.price) + surcharge);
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

  form.addEventListener("input", update);
  form.addEventListener("change", update);
  personalizations.forEach((p) => p.image.addEventListener("load", update));
  if (window.ResizeObserver) {
    const observer = new ResizeObserver(() => update());
    personalizations.forEach((p) => observer.observe(p.preview));
  }
  fontsReady.then(update);
  update();
})();
