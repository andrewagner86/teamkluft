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
  const finishingEl = form.querySelector("[data-finishing]");
  const euro = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
  const measureCtx = document.createElement("canvas").getContext("2d");
  const MAIN_SIZES = "(min-width: 48rem) 50vw, 100vw";

  const variantsByKey = new Map(data.variants.map((v) => [v.key, v]));
  const fieldsById = new Map(data.personalization.map((f) => [String(f.id), f]));

  // --- Hilfsfunktionen -----------------------------------------------------------

  function selectedValues() {
    return selects.map((s) => s.value).filter(Boolean).map(Number);
  }

  // Gewählte Veredelung als Liste mit einem Eintrag, sonst alle möglichen (für Preisspannen)
  function finishingChoices() {
    const chosen = data.finishings.filter((f) => finishingEl && String(f.id) === finishingEl.value);
    return chosen.length ? chosen : data.finishings;
  }

  // Gewählte Veredelung; solange keine gewählt ist, zeigen die Bilder die erste
  function currentFinishing() {
    return data.finishings.find((f) => finishingEl && String(f.id) === finishingEl.value) || data.finishings[0] || null;
  }

  // Gleiche Regel wie catalog.services.with_finishing: Fassung des Bilds für die gewählte Veredelung
  function variantOf(image) {
    const finishing = finishingEl && finishingEl.value;
    const variant = finishing && image.variants ? image.variants[finishing] : null;
    return variant ? Object.assign({}, image, variant) : image;
  }

  function finishingRange(key) {
    const amounts = finishingChoices().map((f) => Number(f[key]));
    return amounts.length ? [Math.min(...amounts), Math.max(...amounts)] : [0, 0];
  }

  function keyFor(values) {
    return values.slice().sort((a, b) => a - b).join("-");
  }

  // Merkmalswert → Merkmal, für die Bildauswahl
  const attributeOf = new Map(data.attributes.flatMap((a) => a.values.map((v) => [v.id, a.id])));

  // Gleiche Regel wie catalog.services.select_images: Ein Bild bleibt sichtbar, solange die
  // Auswahl ihm nicht widerspricht (ohne Auswahl alle, nach Wahl einer Farbe deren und die allgemeinen).
  function imagesFor(images, values) {
    const chosen = new Map(values.filter((v) => attributeOf.has(v)).map((v) => [attributeOf.get(v), v]));
    const fits = (img) => {
      const allowed = new Map();
      img.restrict.forEach((v) => {
        const attribute = attributeOf.get(v);
        if (!allowed.has(attribute)) allowed.set(attribute, new Set());
        allowed.get(attribute).add(v);
      });
      return Array.from(allowed).every(([attribute, ids]) => !chosen.has(attribute) || ids.has(chosen.get(attribute)));
    };
    const matching = images.filter(fits);
    return matching.length ? matching : images;
  }

  // --- Personalisierung ---------------------------------------------------------
  // Der eingegebene Name erscheint auf dem großen Bild, wenn dessen Design eine Textebene für das Feld
  // hat (Schrift, Farbe und Lage aus dem Designer). Solange nichts eingegeben ist, steht dort nichts.

  const personalizations = Array.from(form.querySelectorAll("[data-personalization]")).map((el) => ({
    el,
    field: fieldsById.get(el.dataset.personalization),
    input: el.querySelector("[data-pers-input]"),
    error: el.querySelector("[data-pers-error]"),
    surchargeEl: el.querySelector("[data-pers-surcharge]"),
  }));

  // Schriften der Textebenen laden; bis dahin wird mit der Ersatzschrift gemessen und danach neu gezeichnet.
  const fontsReady = Promise.all(
    Object.values(data.fonts || {}).map((font) =>
      new FontFace(font.family, "url(" + font.url + ")")
        .load()
        .then((face) => document.fonts.add(face))
        .catch(() => null)
    )
  );

  // Prüfen und Fehler anzeigen; gibt den normalisierten Text zurück ("" bei Fehler oder leer)
  function checkPersonalization(p) {
    const text = P.normalize(p.input.value, p.field.case);
    const message = p.input.value.trim() ? P.validate(p.field, text) : "";
    p.error.textContent = message;
    p.input.setAttribute("aria-invalid", message ? "true" : "false");
    return message ? "" : text;
  }

  // Sichtbarer Bildinhalt des großen Bilds (object-fit: contain) relativ zur Bühne
  function contentBox(img) {
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    if (!nw || !nh) return null;
    const scale = Math.min(img.clientWidth / nw, img.clientHeight / nh);
    return { x: img.offsetLeft + (img.clientWidth - nw * scale) / 2, y: img.offsetTop + (img.clientHeight - nh * scale) / 2, w: nw * scale, h: nh * scale };
  }

  // Ein Name als Textebene: ganze Zeile (Ober- bis Unterlänge), waagerecht knapp – wie designer.render.text_source(line=True)
  function nameElement(layer, text, effect) {
    const font = (data.fonts || {})[layer.font];
    const family = '"' + (font ? font.family : "sans-serif") + '", sans-serif';
    measureCtx.font = "100px " + family;
    const m = measureCtx.measureText(text);
    const placeholder = measureCtx.measureText(layer.placeholder);
    const width = m.actualBoundingBoxLeft + m.actualBoundingBoxRight;
    const placeholderWidth = placeholder.actualBoundingBoxLeft + placeholder.actualBoundingBoxRight;
    const height = m.fontBoundingBoxAscent + m.fontBoundingBoxDescent;
    const span = document.createElement("span");
    span.className = "pers-name";
    span.dataset.effect = effect;
    span.textContent = text;
    Object.assign(span.style, {
      fontFamily: family, color: layer.hex, width: width + "px", height: height + "px",
      lineHeight: height + "px", textIndent: m.actualBoundingBoxLeft + "px",
    });
    return { span, width, height, ratio: placeholderWidth > 0 ? width / placeholderWidth : 1 };
  }

  function drawNames(texts) {
    const stage = gallery.querySelector("[data-gallery-stage]");
    const overlay = gallery.querySelector("[data-pers-overlay]");
    const img = gallery.querySelector("[data-gallery-main]");
    if (!stage || !overlay || !img) return;
    overlay.replaceChildren();
    const image = shownImages.find((i) => i.key === mainKey);
    const box = contentBox(img);
    if (!image || !box) return;
    const finishing = currentFinishing();
    const effect = finishing ? finishing.effect : "print";
    (image.personal || []).forEach((layer) => {
      const text = texts.get(layer.field);
      if (!text) return;
      const name = nameElement(layer, text, effect);
      const corners = P.stretch(layer.corners.map(([x, y]) => [box.x + x * box.w, box.y + y * box.h]), name.ratio);
      const m = P.homography([[0, 0], [name.width, 0], [name.width, name.height], [0, name.height]], corners);
      if (!m) return;
      name.span.style.transform = P.matrix3d(m);
      overlay.append(name.span);
    });
  }

  // Wer tippt, soll seinen Namen sehen: Zeigt das große Bild das Feld nicht, ein passendes Bild groß zeigen.
  function showImageWith(fieldId) {
    const current = shownImages.find((i) => i.key === mainKey);
    if (current && (current.personal || []).some((l) => l.field === fieldId)) return;
    const other = shownImages.find((i) => (i.personal || []).some((l) => l.field === fieldId));
    if (other) showMain(other);
  }


  // --- Gesamtdarstellung ---------------------------------------------------------

  function priceLabel(variants, extra) {
    const prices = variants.filter((v) => v.available).map((v) => Number(v.price));
    if (!prices.length) return "nicht lieferbar";
    const [low, high] = finishingRange("surcharge");
    const min = Math.min(...prices) + low;
    const max = Math.max(...prices) + high;
    return min === max ? euro.format(min + extra) : "ab " + euro.format(min + extra);
  }

  // --- Galerie: ein großes Bild, darunter alle passenden klein zum Umschalten ------------

  // Der Server liefert die Galerie schon passend zur Auswahl; erst eine Änderung baut sie neu auf.
  let shownImages = imagesFor(data.images, selectedValues()).map(variantOf);
  let mainKey = shownImages.length ? shownImages[0].key : null;

  function showMain(image) {
    const main = gallery.querySelector("[data-gallery-main]");
    if (main.getAttribute("src") !== image.url) {
      endZoom();
      Object.assign(main, { src: image.url, srcset: image.srcset, alt: image.alt, sizes: MAIN_SIZES });
      delete main.dataset.zoomed;
      main.closest("[data-gallery-stage]").dataset.zoom = image.zoom;
    }
    mainKey = image.key;
    gallery.querySelectorAll("[data-gallery-thumb]").forEach((thumb) => {
      if (thumb.dataset.galleryThumb === String(image.key)) thumb.setAttribute("aria-current", "true");
      else thumb.removeAttribute("aria-current");
    });
    drawNames(currentTexts);
  }

  function renderImages(values) {
    const images = imagesFor(data.images, values).map(variantOf);
    if (!images.length || images.map((i) => i.url).join() === shownImages.map((i) => i.url).join()) return;
    // Das gerade große Bild bleibt groß, auch wenn es nach einer anderen Veredelung anders aussieht
    const current = images.find((i) => i.key === mainKey);
    shownImages = images;

    // Bühne: großes Bild, darüber die eingegebenen Namen
    const stage = Object.assign(document.createElement("div"), { className: "gallery-stage" });
    stage.dataset.galleryStage = "";
    stage.dataset.zoom = "";
    const main = Object.assign(document.createElement("img"), { className: "gallery-main", sizes: MAIN_SIZES });
    main.dataset.galleryMain = "";
    const overlay = Object.assign(document.createElement("div"), { className: "pers-overlay" });
    overlay.dataset.persOverlay = "";
    overlay.setAttribute("aria-hidden", "true");
    stage.append(main, overlay);
    const parts = [stage];
    if (images.length > 1) {
      const list = Object.assign(document.createElement("ul"), { className: "gallery-thumbs" });
      images.forEach((image, index) => {
        const link = Object.assign(document.createElement("a"), { href: image.url });
        link.dataset.galleryThumb = image.key;
        link.setAttribute("aria-label", "Bild " + (index + 1) + " anzeigen: " + image.alt);
        link.append(Object.assign(document.createElement("img"), { src: image.thumb, alt: "" }));
        const item = document.createElement("li");
        item.append(link);
        list.append(item);
      });
      parts.push(list);
    }
    gallery.replaceChildren(...parts);
    showMain(current || images[0]);
  }

  gallery.addEventListener("click", (event) => {
    const thumb = event.target.closest("[data-gallery-thumb]");
    if (!thumb) return;
    event.preventDefault();
    const image = shownImages.find((i) => String(i.key) === thumb.dataset.galleryThumb);
    if (image) showMain(image);
  });

  let currentTexts = new Map(); // Feld-ID → gültiger eingegebener Text

  function update(event) {
    const values = selectedValues();
    renderImages(values);

    // Aufpreis je Personalisierung hängt von der Veredelung ab (ohne Wahl: der günstigste)
    const persExtra = finishingRange("personalizationSurcharge")[0];
    let surcharge = 0;
    currentTexts = new Map();
    personalizations.forEach((p) => {
      const text = checkPersonalization(p);
      const fieldSurcharge = Number(p.field.surcharge) + persExtra;
      if (text) {
        surcharge += fieldSurcharge;
        currentTexts.set(p.field.id, text);
        if (event && event.target === p.input) showImageWith(p.field.id);
      }
      if (p.surchargeEl) p.surchargeEl.textContent = fieldSurcharge ? "Aufpreis " + euro.format(fieldSurcharge) + "." : "";
    });

    const finishingDone = finishingChoices().length <= 1;
    if (values.length === selects.length) {
      const variant = variantsByKey.get(keyFor(values));
      if (variant && variant.available) {
        const exact = finishingDone ? euro.format(Number(variant.price) + finishingRange("surcharge")[0] + surcharge) : null;
        priceEl.textContent = exact || priceLabel([variant], surcharge);
        availabilityEl.textContent = "";
      } else {
        priceEl.textContent = priceLabel(data.variants, 0);
        availabilityEl.textContent = "Diese Kombination ist leider nicht lieferbar.";
      }
    } else {
      // Teilauswahl: Preisspanne der noch möglichen Varianten
      const matching = data.variants.filter((v) => values.every((id) => v.values.includes(id)));
      priceEl.textContent = priceLabel(matching, surcharge);
      availabilityEl.textContent = "";
    }
    drawNames(currentTexts);
  }

  // --- Lupe: beim Überfahren des großen Bilds vergrößern ---------------------------

  // Bild und Namen werden gemeinsam um den Mauszeiger skaliert; während des Zooms lädt die volle
  // Auflösung nach, damit Stoff und Druck scharf bleiben. Nur mit Maus (auf Touch kein Hover).
  const ZOOM = 2.5;
  const canHover = window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  function zoomTargets(stage) {
    return [stage.querySelector("[data-gallery-main]"), stage.querySelector("[data-pers-overlay]")].filter(Boolean);
  }

  function endZoom() {
    const stage = gallery.querySelector("[data-gallery-stage].zooming");
    if (!stage) return;
    stage.classList.remove("zooming");
    zoomTargets(stage).forEach((el) => { el.style.transform = ""; });  // Ursprung bleibt: verkleinert sich zum Zeiger hin
  }

  function moveZoom(event) {
    const stage = event.target.closest && event.target.closest("[data-gallery-stage]");
    if (!stage) return endZoom();
    const img = stage.querySelector("[data-gallery-main]");
    const box = contentBox(img);
    const rect = stage.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    // Nur über dem Bild selbst, nicht über dem Rand von object-fit: contain
    if (!box || x < box.x || x > box.x + box.w || y < box.y || y > box.y + box.h) return endZoom();
    if (!stage.classList.contains("zooming")) {
      stage.classList.add("zooming");
      const full = stage.dataset.zoom;
      if (full && img.dataset.zoomed !== full) {
        // Volle Auflösung vorladen und erst tauschen, wenn sie da ist (kein Flackern)
        const loader = new Image();
        loader.onload = () => {
          if (stage.dataset.zoom !== full || !img.isConnected) return;
          img.dataset.zoomed = full;
          img.srcset = `${img.srcset}, ${full} ${loader.naturalWidth}w`;
          img.sizes = `${Math.round(rect.width * ZOOM)}px`;
        };
        loader.src = full;
      }
    }
    const origin = `${x}px ${y}px`;
    zoomTargets(stage).forEach((el) => { el.style.transformOrigin = origin; el.style.transform = `scale(${ZOOM})`; });
  }

  if (canHover) {
    gallery.addEventListener("mousemove", moveZoom);
    gallery.addEventListener("mouseleave", endZoom);
  }

  form.addEventListener("input", update);
  form.addEventListener("change", update);
  // Neues großes Bild geladen (load steigt nicht auf, daher in der Capture-Phase): Namen neu setzen
  gallery.addEventListener("load", (event) => { if (event.target.matches("[data-gallery-main]")) drawNames(currentTexts); }, true);
  if (window.ResizeObserver) new ResizeObserver(() => drawNames(currentTexts)).observe(gallery);
  fontsReady.then(() => update());
  update();
})();
