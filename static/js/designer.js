// Textildesigner: Motive und Texte auf eine Vorlage setzen, verschieben, drehen, skalieren und perspektivisch verzerren.
// Jede Ebene ist durch vier Eckpunkte beschrieben (oben links, oben rechts, unten rechts, unten links) in
// Bruchteilen der Vorlage. Gerechnet wird in Pixeln der Vorlage; die Effekte der Veredelung zeichnet der Server.
// Ein Text kann mit einer Personalisierung des Artikels verknüpft sein: Dann ist er nur Platzhalter, der
// Besteller gibt ihn ein; die Ebene umfasst die ganze Zeile, ein anderer Name wird um die Mitte breiter.
(function () {
  "use strict";

  const root = document.querySelector("[data-designer]");
  if (!root) return;
  const data = JSON.parse(document.getElementById("designer-data").textContent);
  const csrf = root.querySelector("[name=csrfmiddlewaretoken]").value;
  const stage = root.querySelector("[data-stage]");
  const layerBox = root.querySelector("[data-layers]");
  const overlay = root.querySelector("[data-overlay]");
  const preview = root.querySelector("[data-preview]");
  const list = root.querySelector("[data-layer-list]");
  const props = root.querySelector("[data-props]");
  const statusEl = root.querySelector("[data-status]");
  const W = data.template.width;
  const H = data.template.height;
  const SVG = "http://www.w3.org/2000/svg";

  const motifsById = new Map(data.motifs.map((m) => [m.id, m]));
  const fontsById = new Map(data.fonts.map((f) => [f.id, f]));
  const personalizationOf = (layer) => data.personalizations.find((p) => p.id === layer.personalization) || null;
  let layers = data.layers.map((l) => Object.assign({}, l));
  let selected = layers.length ? layers.length - 1 : -1;
  let mode = "scale";
  let dirty = false;

  // --- Geometrie (in Pixeln der Vorlage) ----------------------------------------------

  const toPx = (corners) => corners.map(([x, y]) => [x * W, y * H]);
  const toFraction = (points) => points.map(([x, y]) => [x / W, y / H]);
  const center = (p) => [(p[0][0] + p[1][0] + p[2][0] + p[3][0]) / 4, (p[0][1] + p[1][1] + p[2][1] + p[3][1]) / 4];
  const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
  const topWidth = (p) => (dist(p[0], p[1]) + dist(p[3], p[2])) / 2;
  const sideHeight = (p) => (dist(p[0], p[3]) + dist(p[1], p[2])) / 2;
  const angleOf = (p) => (Math.atan2(p[1][1] - p[0][1], p[1][0] - p[0][0]) * 180) / Math.PI;

  function rotate(points, c, radians) {
    const cos = Math.cos(radians);
    const sin = Math.sin(radians);
    return points.map(([x, y]) => [c[0] + (x - c[0]) * cos - (y - c[1]) * sin, c[1] + (x - c[0]) * sin + (y - c[1]) * cos]);
  }

  const scaleAround = (points, c, f) => points.map(([x, y]) => [c[0] + (x - c[0]) * f, c[1] + (y - c[1]) * f]);
  const translate = (points, dx, dy) => points.map(([x, y]) => [x + dx, y + dy]);

  // Rechteck mit Mittelpunkt, Breite, Höhe und Drehung
  function rectangle(c, width, height, degrees) {
    const w = width / 2;
    const h = height / 2;
    const points = [[c[0] - w, c[1] - h], [c[0] + w, c[1] - h], [c[0] + w, c[1] + h], [c[0] - w, c[1] + h]];
    return rotate(points, c, (degrees * Math.PI) / 180);
  }

  // Homographie: Abbildung der Punkte src auf dst (je vier), Ergebnis als 3×3-Matrix (zeilenweise)
  function homography(src, dst) {
    const a = [];
    const b = [];
    for (let i = 0; i < 4; i++) {
      const [x, y] = src[i];
      const [u, v] = dst[i];
      a.push([x, y, 1, 0, 0, 0, -u * x, -u * y]);
      b.push(u);
      a.push([0, 0, 0, x, y, 1, -v * x, -v * y]);
      b.push(v);
    }
    for (let col = 0; col < 8; col++) {
      let pivot = col;
      for (let r = col + 1; r < 8; r++) if (Math.abs(a[r][col]) > Math.abs(a[pivot][col])) pivot = r;
      if (Math.abs(a[pivot][col]) < 1e-12) return null;
      [a[col], a[pivot]] = [a[pivot], a[col]];
      [b[col], b[pivot]] = [b[pivot], b[col]];
      for (let r = 0; r < 8; r++) {
        if (r === col) continue;
        const f = a[r][col] / a[col][col];
        for (let k = col; k < 8; k++) a[r][k] -= f * a[col][k];
        b[r] -= f * b[col];
      }
    }
    const h = b.map((value, i) => value / a[i][i]);
    return [h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7], 1];
  }

  function project(m, [x, y]) {
    const w = m[6] * x + m[7] * y + m[8];
    return [(m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w];
  }

  // Wie designer.render.stretch_corners: gleiche Höhe, um die Mitte `ratio`-mal so breit (auch perspektivisch)
  function stretch(points, ratio) {
    const m = homography([[0, 0], [1, 0], [1, 1], [0, 1]], points);
    if (!m) return points;
    const l = 0.5 - ratio / 2;
    const r = 0.5 + ratio / 2;
    return [[l, 0], [r, 0], [r, 1], [l, 1]].map((p) => project(m, p));
  }

  // --- Darstellung ----------------------------------------------------------------------

  function sourceUrl(layer) {
    const params = new URLSearchParams();
    if (layer.kind === "text") {
      params.set("font", layer.font);
      params.set("text", layer.text);
      params.set("color", layer.color || "#000000");
      if (layer.personalization) params.set("line", "1");
    } else {
      if (!layer.color) return motifsById.get(layer.motif) ? motifsById.get(layer.motif).url : "";
      params.set("motif", layer.motif);
      params.set("color", layer.color);
    }
    return data.urls.source + "?" + params.toString();
  }

  function loadSource(layer) {
    const url = sourceUrl(layer);
    if (!layer.el) {
      layer.el = document.createElement("img");
      layer.el.className = "design-layer";
      layer.el.draggable = false;
      layer.el.alt = "";
      layer.el.addEventListener("load", () => {
        const previous = layer.natural;
        layer.natural = [layer.el.naturalWidth, layer.el.naturalHeight];
        if (!layer.corners) {
          // Neue Ebene: mittig, 30 % der Breite, Seitenverhältnis des Quellbilds
          const width = W * 0.3;
          layer.corners = toFraction(rectangle([W / 2, H * 0.4], width, (width * layer.natural[1]) / layer.natural[0], 0));
        } else if (previous && layer.kind === "text") {
          // Text geändert: Breite an das neue Seitenverhältnis anpassen, Höhe und Lage bleiben
          const ratio = layer.natural[0] / layer.natural[1] / (previous[0] / previous[1]);
          if (Math.abs(ratio - 1) > 0.001 && layer.personalization) {
            // personalisierbar: um die Mitte, so wie später jeder eingegebene Name
            layer.corners = toFraction(stretch(toPx(layer.corners), ratio));
          } else if (Math.abs(ratio - 1) > 0.001) {
            const p = toPx(layer.corners);
            const p1 = [p[0][0] + (p[1][0] - p[0][0]) * ratio, p[0][1] + (p[1][1] - p[0][1]) * ratio];
            const p2 = [p[3][0] + (p[2][0] - p[3][0]) * ratio, p[3][1] + (p[2][1] - p[3][1]) * ratio];
            layer.corners = toFraction([p[0], p1, p2, p[3]]);
          }
        }
        render();
        renderNumbers();
      });
    }
    if (url && layer.el.getAttribute("src") !== url) layer.el.src = url;
  }

  function place(layer) {
    if (!layer.el || !layer.natural || !layer.corners) return;
    const k = stage.clientWidth / W;
    const [w, h] = layer.natural;
    const target = toPx(layer.corners).map(([x, y]) => [x * k, y * k]);
    const m = homography([[0, 0], [w, 0], [w, h], [0, h]], target);
    layer.el.hidden = !layer.visible || !m;
    if (!m) return;
    layer.el.style.width = w + "px";
    layer.el.style.height = h + "px";
    // CSS matrix3d ist spaltenweise: projektive 2D-Abbildung in 4×4 eingebettet
    layer.el.style.transform = "matrix3d(" + [m[0], m[3], 0, m[6], m[1], m[4], 0, m[7], 0, 0, 1, 0, m[2], m[5], 0, m[8]].join(",") + ")";
  }

  function svg(tag, attrs) {
    const el = document.createElementNS(SVG, tag);
    Object.entries(attrs).forEach(([key, value]) => el.setAttribute(key, value));
    return el;
  }

  function drawOverlay() {
    overlay.replaceChildren();
    const layer = layers[selected];
    if (!layer || !layer.corners || !preview.hidden) return;
    const p = toPx(layer.corners);
    const unit = W / Math.max(stage.clientWidth, 1); // ein Bildschirmpixel in Vorlagenpixeln
    overlay.append(svg("polygon", { points: p.map((q) => q.join(",")).join(" "), class: "design-outline", "stroke-width": 1.5 * unit }));
    // Drehgriff über der Mitte der Oberkante
    const top = [(p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2];
    const angle = Math.atan2(p[1][1] - p[0][1], p[1][0] - p[0][0]) - Math.PI / 2;
    const knob = [top[0] + Math.cos(angle) * 28 * unit, top[1] + Math.sin(angle) * 28 * unit];
    overlay.append(svg("line", { x1: top[0], y1: top[1], x2: knob[0], y2: knob[1], class: "design-outline", "stroke-width": 1.5 * unit }));
    overlay.append(svg("circle", { cx: knob[0], cy: knob[1], r: 7 * unit, class: "design-handle design-rotate", "data-handle": "rotate", "stroke-width": 1.5 * unit }));
    p.forEach((q, i) => {
      overlay.append(svg("rect", {
        x: q[0] - 6 * unit, y: q[1] - 6 * unit, width: 12 * unit, height: 12 * unit,
        class: "design-handle", "data-handle": i, "stroke-width": 1.5 * unit,
      }));
    });
  }

  function render() {
    layerBox.replaceChildren(...layers.filter((l) => l.el).map((l) => l.el));
    layers.forEach((layer, index) => {
      if (layer.el) layer.el.dataset.index = index;
      place(layer);
    });
    drawOverlay();
  }

  // --- Ebenenliste und Eigenschaften -------------------------------------------------------

  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (value === true) el.setAttribute(key, "");
      else if (value !== false && value != null) el.setAttribute(key, value);
    });
    children.flat().forEach((child) => el.append(child));
    return el;
  }

  function layerName(layer) {
    const field = personalizationOf(layer);
    if (layer.kind === "text" && field) return "Personalisierung „" + field.label + "“";
    if (layer.kind === "text") return "Text: " + (layer.text || "–");
    const motif = motifsById.get(layer.motif);
    return "Motiv: " + (motif ? motif.name : "–");
  }

  function renderList() {
    // Oben in der Liste = vorne im Bild
    const items = layers
      .map((layer, index) => {
        const visible = h("input", {
          type: "checkbox", class: "switch", role: "switch", checked: layer.visible, "aria-label": "sichtbar",
          onchange: (e) => { layer.visible = e.target.checked; changed(); },
        });
        const name = h("button", {
          type: "button", class: "link layer-name" + (index === selected ? " active" : ""),
          onclick: () => select(index),
        }, layerName(layer));
        const up = h("button", { type: "button", class: "link", title: "nach vorne", disabled: index === layers.length - 1, onclick: () => move(index, 1) }, "▲");
        const down = h("button", { type: "button", class: "link", title: "nach hinten", disabled: index === 0, onclick: () => move(index, -1) }, "▼");
        return h("li", { class: index === selected ? "selected" : "" }, visible, name, up, down);
      })
      .reverse();
    list.replaceChildren(...items);
    if (!layers.length) list.replaceChildren(h("li", { class: "muted" }, "Noch keine Ebene. Füge unten ein Motiv oder einen Text hinzu."));
  }

  const numbers = {};

  function renderNumbers() {
    const layer = layers[selected];
    if (!layer || !layer.corners || !numbers.x) return;
    const p = toPx(layer.corners);
    const c = center(p);
    numbers.x.value = ((c[0] / W) * 100).toFixed(1);
    numbers.y.value = ((c[1] / H) * 100).toFixed(1);
    numbers.width.value = ((topWidth(p) / W) * 100).toFixed(1);
    numbers.angle.value = angleOf(p).toFixed(1);
  }

  function numberField(key, label, unit, onchange) {
    numbers[key] = h("input", { type: "number", step: "0.1", id: "num-" + key, onchange: (e) => onchange(Number(e.target.value)) });
    return h("div", { class: "field" }, h("label", { for: "num-" + key }, label + " (" + unit + ")"), numbers[key]);
  }

  function renderProps() {
    const layer = layers[selected];
    props.hidden = !layer;
    if (!layer) return props.replaceChildren();
    const parts = [h("h2", {}, layer.kind === "text" ? "Text" : "Motiv")];

    if (layer.kind === "text") {
      let timer;
      const field = personalizationOf(layer);
      parts.push(h("div", { class: "field" },
        h("label", { for: "layer-personalization" }, "Personalisierung"),
        h("select", { id: "layer-personalization", onchange: (e) => choosePersonalization(layer, e.target) },
          h("option", { value: "" }, "– keine (fester Text) –"),
          data.personalizations.map((p) => h("option", { value: p.id, selected: p.id === layer.personalization }, p.label)),
          h("option", { value: "new" }, "+ Neue Personalisierung …"))));
      if (field) {
        parts.push(h("p", { class: "help" },
          "Der Besteller gibt diesen Text ein (" + field.rules + "). Ein anderer Name wird gleich hoch und um die Mitte " +
          "breiter oder schmaler. Im Shop erscheint der Text erst, wenn etwas eingegeben ist. Regeln und Aufpreis: ",
          h("a", { href: data.urls.personalizationList }, "Personalisierung"), "."));
      }
      parts.push(h("div", { class: "field" },
        h("label", { for: "layer-text" }, field ? "Platzhalter" : "Text"),
        h("input", {
          type: "text", id: "layer-text", value: layer.text, maxlength: 200,
          oninput: (e) => {
            layer.text = e.target.value;
            renderList();
            clearTimeout(timer);
            timer = setTimeout(() => { if (layer.text.trim()) { loadSource(layer); changed(); } }, 300);
          },
        })));
      parts.push(h("div", { class: "field" },
        h("label", { for: "layer-font" }, "Schrift"),
        h("select", { id: "layer-font", onchange: (e) => { layer.font = Number(e.target.value); loadSource(layer); changed(); } },
          data.fonts.map((f) => h("option", { value: f.id, selected: f.id === layer.font }, f.name)))));
    } else {
      parts.push(h("div", { class: "field" },
        h("label", { for: "layer-motif" }, "Motiv"),
        h("select", { id: "layer-motif", onchange: (e) => { layer.motif = Number(e.target.value); loadSource(layer); renderList(); changed(); } },
          data.motifs.map((m) => h("option", { value: m.id, selected: m.id === layer.motif }, m.name)))));
    }

    // Farbe: Texte immer einfarbig, Motive optional
    const colorInput = h("input", {
      type: "color", value: layer.color || "#000000", "aria-label": "Farbe",
      oninput: (e) => { layer.color = e.target.value; freeColor(); loadSource(layer); changed(); },
    });
    const cmykInput = h("input", {
      type: "text", value: layer.cmyk || "", placeholder: "CMYK, z. B. 0/0/0/100", size: 14, "aria-label": "CMYK",
      oninput: (e) => {
        const values = parseCmyk(e.target.value);
        e.target.setAttribute("aria-invalid", e.target.value.trim() && !values ? "true" : "false");
        layer.cmyk = values ? values.join("/") : "";
        if (values) { layer.color = cmykToHex(values); colorInput.value = layer.color; loadSource(layer); }
        freeColor();
        changed();
      },
    });
    // Farbpalette (Veredelung → Farben): nur Farben aller Veredelungen des Artikels.
    // Freie Farben bleiben möglich.
    const swatches = (data.palette || []).map((c) => h("button", {
      type: "button", class: "palette-swatch", style: "background: " + c.hex,
      title: c.name + (c.code ? " (" + c.code + ")" : ""),
      "aria-label": "Farbe " + c.name, "aria-pressed": layer.paletteColor === c.id ? "true" : "false",
      "data-palette-color": c.id,
      onclick: () => {
        layer.paletteColor = c.id;
        markSwatches();
        layer.color = c.hex;
        layer.cmyk = c.cmyk || "";
        colorInput.value = c.hex;
        cmykInput.value = layer.cmyk;
        cmykInput.setAttribute("aria-invalid", "false");
        loadSource(layer);
        changed();
      },
    }));
    const paletteNote = h("p", { class: "help" });
    function markSwatches() {
      swatches.forEach((s) => s.setAttribute("aria-pressed", String(Number(s.dataset.paletteColor) === layer.paletteColor)));
      const chosen = (data.palette || []).find((c) => c.id === layer.paletteColor);
      paletteNote.textContent = chosen
        ? "Palettenfarbe „" + chosen.name + "“: Änderungen in der Palette übernimmt das Design."
        : "Freie Farbe, nicht aus der Palette.";
    }
    function freeColor() {
      layer.paletteColor = null;
      markSwatches();
    }
    markSwatches();
    const colorRow = h("div", { class: "color-box" },
      h("div", { class: "color-row" }, colorInput, cmykInput),
      swatches.length ? h("div", { class: "palette-swatches" }, swatches) : [],
      swatches.length ? paletteNote : []);
    if (layer.kind === "motif") {
      colorRow.hidden = !layer.color;
      parts.push(h("label", { class: "checkbox" },
        h("input", {
          type: "checkbox", class: "switch", role: "switch", checked: Boolean(layer.color),
          onchange: (e) => {
            layer.color = e.target.checked ? colorInput.value : "";
            if (!e.target.checked) { layer.cmyk = ""; layer.paletteColor = null; }
            colorRow.hidden = !e.target.checked;
            loadSource(layer);
            changed();
          },
        }), " einfärben"));
    } else {
      parts.push(h("p", { class: "field-label" }, "Farbe"));
    }
    parts.push(colorRow);

    parts.push(h("div", { class: "number-grid" },
      numberField("x", "Mitte links", "%", (v) => transform((p) => translate(p, (v / 100) * W - center(p)[0], 0))),
      numberField("y", "Mitte oben", "%", (v) => transform((p) => translate(p, 0, (v / 100) * H - center(p)[1]))),
      numberField("width", "Breite", "%", (v) => transform((p) => (v > 0 ? scaleAround(p, center(p), ((v / 100) * W) / topWidth(p)) : p))),
      numberField("angle", "Drehung", "°", (v) => transform((p) => rotate(p, center(p), ((v - angleOf(p)) * Math.PI) / 180)))));

    parts.push(h("div", { class: "form-actions" },
      h("button", {
        type: "button", class: "button button-secondary", onclick: () => transform((p) => {
          const ratio = layer.natural ? layer.natural[1] / layer.natural[0] : sideHeight(p) / topWidth(p);
          return rectangle(center(p), topWidth(p), topWidth(p) * ratio, angleOf(p));
        }),
      }, "Verzerrung zurücksetzen"),
      h("button", { type: "button", class: "link danger", onclick: removeSelected }, "Ebene löschen")));
    props.replaceChildren(...parts);
    renderNumbers();
  }

  // --- Bearbeiten -------------------------------------------------------------------------

  function changed() {
    dirty = true;
    preview.hidden = true;
    layerBox.hidden = false;
    statusEl.textContent = "Nicht gespeichert";
    render();
  }

  function transform(fn) {
    const layer = layers[selected];
    if (!layer || !layer.corners) return;
    layer.corners = toFraction(fn(toPx(layer.corners)));
    renderNumbers();
    changed();
  }

  function select(index) {
    selected = index;
    renderList();
    renderProps();
    drawOverlay();
  }

  function move(index, step) {
    const target = index + step;
    [layers[index], layers[target]] = [layers[target], layers[index]];
    selected = target;
    renderList();
    changed();
  }

  function removeSelected() {
    if (selected < 0) return;
    layers.splice(selected, 1);
    selected = layers.length - 1;
    renderList();
    renderProps();
    changed();
  }

  async function choosePersonalization(layer, select) {
    let id = select.value === "" ? null : Number(select.value);
    if (select.value === "new") {
      const label = window.prompt("Bezeichnung der neuen Personalisierung, z. B. „Name Rücken“:");
      if (!label || !label.trim()) { select.value = layer.personalization || ""; return; }
      try {
        const response = await fetch(data.urls.personalization, {
          method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
          body: JSON.stringify({ label: label }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "Fehler beim Anlegen");
        data.personalizations.push(result);
        id = result.id;
      } catch (error) {
        statusEl.textContent = error.message;
        select.value = layer.personalization || "";
        return;
      }
    }
    const field = data.personalizations.find((p) => p.id === id);
    layer.personalization = id;
    if (field) {
      // Schrift wie auf den anderen Bildern dieser Personalisierung; ein Standardtext wird zum Platzhalter
      if (field.font && fontsById.has(field.font)) layer.font = field.font;
      if (!layer.text || layer.text === "Text") layer.text = field.placeholder;
    }
    loadSource(layer);
    renderList();
    renderProps();
    changed();
  }

  function addLayer(kind) {
    let layer;
    if (kind === "text") {
      if (!data.fonts.length) return;
      layer = { kind: "text", text: "Text", font: data.fonts[0].id, color: "#000000", cmyk: "", corners: null, visible: true };
    } else {
      const motif = Number(root.querySelector("[data-add-motif]").value || (data.motifs[0] && data.motifs[0].id));
      if (!motif) return;
      layer = { kind: "motif", motif: motif, color: "", cmyk: "", corners: null, visible: true };
    }
    layers.push(layer);
    selected = layers.length - 1;
    loadSource(layer);
    renderList();
    renderProps();
    changed();
  }

  // CMYK wie in catalog/colors.py
  function parseCmyk(value) {
    value = (value || "").trim();
    const found = value.match(/\d+(?:\.\d+)?/g) || [];
    const rest = value.replace(/\d+(?:\.\d+)?|[cmykCMYK%/;,|\s:=]/g, "");
    if (found.length !== 4 || rest) return null;
    const result = found.map((n) => Math.round(Number(n)));
    return result.every((n) => n <= 100) ? result : null;
  }

  function cmykToHex([c, m, y, k]) {
    return "#" + [c, m, y].map((v) => Math.round(255 * (1 - v / 100) * (1 - k / 100)).toString(16).padStart(2, "0")).join("");
  }

  // --- Maus, Finger und Tastatur ------------------------------------------------------------

  function pointerPx(event) {
    const rect = stage.getBoundingClientRect();
    return [((event.clientX - rect.left) / rect.width) * W, ((event.clientY - rect.top) / rect.height) * H];
  }

  let drag = null;

  stage.addEventListener("pointerdown", (event) => {
    if (!preview.hidden) return;
    const handle = event.target.closest("[data-handle]");
    const layerEl = event.target.closest(".design-layer");
    if (layerEl && !handle) {
      const index = Number(layerEl.dataset.index);
      if (index !== selected) select(index);
    }
    const layer = layers[selected];
    if (!layer || !layer.corners || (!handle && !layerEl)) return;
    event.preventDefault();
    stage.setPointerCapture(event.pointerId);
    drag = {
      kind: handle ? handle.dataset.handle : "move",
      start: pointerPx(event),
      corners: toPx(layer.corners),
    };
  });

  stage.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const layer = layers[selected];
    const p = pointerPx(event);
    const start = drag.corners;
    const c = center(start);
    let next;
    if (drag.kind === "move") {
      next = translate(start, p[0] - drag.start[0], p[1] - drag.start[1]);
    } else if (drag.kind === "rotate") {
      const delta = Math.atan2(p[1] - c[1], p[0] - c[0]) - Math.atan2(drag.start[1] - c[1], drag.start[0] - c[0]);
      next = rotate(start, c, event.shiftKey ? Math.round(delta / (Math.PI / 12)) * (Math.PI / 12) : delta);
    } else {
      const corner = Number(drag.kind);
      const perspective = (mode === "perspective") !== event.shiftKey;
      if (perspective) {
        next = start.map((q, i) => (i === corner ? [q[0] + p[0] - drag.start[0], q[1] + p[1] - drag.start[1]] : q));
      } else {
        const factor = dist(p, c) / Math.max(dist(drag.start, c), 1);
        next = scaleAround(start, c, Math.max(factor, 0.02));
      }
    }
    drag.moved = true;
    layer.corners = toFraction(next);
    place(layer);
    drawOverlay();
    renderNumbers();
  });

  function endDrag() {
    if (!drag) return;
    const moved = drag.moved;
    drag = null;
    if (moved) changed();
  }

  stage.addEventListener("pointerup", endDrag);
  stage.addEventListener("pointercancel", endDrag);

  stage.addEventListener("keydown", (event) => {
    const steps = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    if (!steps[event.key] || selected < 0) return;
    event.preventDefault();
    const step = (event.shiftKey ? 10 : 1) * (W / Math.max(stage.clientWidth, 1));
    transform((p) => translate(p, steps[event.key][0] * step, steps[event.key][1] * step));
  });

  root.querySelectorAll("[data-mode]").forEach((radio) => radio.addEventListener("change", (e) => { mode = e.target.value; }));
  root.querySelectorAll("[data-add]").forEach((button) => button.addEventListener("click", () => addLayer(button.dataset.add)));

  // --- Speichern und Vorschau ---------------------------------------------------------------

  const previewFinishing = root.querySelector("[data-preview-finishing]");

  function payload() {
    return JSON.stringify({
      finishing: previewFinishing ? Number(previewFinishing.value) : null, // nur für die Vorschau
      layers: layers.filter((l) => l.corners).map((l) => ({
        kind: l.kind, motif: l.motif, text: l.text, font: l.font, color: l.color, cmyk: l.cmyk,
        paletteColor: l.color ? l.paletteColor || null : null, corners: l.corners, visible: l.visible,
        personalization: l.kind === "text" ? l.personalization || null : null,
      })),
    });
  }

  function post(url) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf }, body: payload() });
  }

  root.querySelector("[data-save]").addEventListener("click", async () => {
    statusEl.textContent = "Wird gespeichert und erzeugt …";
    try {
      const response = await post(data.urls.save);
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Fehler beim Speichern");
      dirty = false;
      statusEl.textContent = "Gespeichert, das Artikelbild ist erzeugt.";
    } catch (error) {
      statusEl.textContent = error.message;
    }
  });

  root.querySelector("[data-preview-toggle]").addEventListener("click", async () => {
    if (!preview.hidden) {
      preview.hidden = true;
      layerBox.hidden = false;
      drawOverlay();
      return;
    }
    statusEl.textContent = "Vorschau wird berechnet …";
    try {
      const response = await post(data.urls.preview);
      if (!response.ok) throw new Error(await response.text());
      if (preview.src) URL.revokeObjectURL(preview.src);
      preview.src = URL.createObjectURL(await response.blob());
      preview.hidden = false;
      layerBox.hidden = true;
      overlay.replaceChildren();
      statusEl.textContent = "Vorschau mit Veredelung. Erneut klicken zum Bearbeiten.";
    } catch (error) {
      statusEl.textContent = error.message;
    }
  });

  if (previewFinishing) {
    // Andere Veredelung gewählt: offene Vorschau neu berechnen
    previewFinishing.addEventListener("change", () => {
      if (preview.hidden) return;
      preview.hidden = true;
      root.querySelector("[data-preview-toggle]").click();
    });
  }

  window.addEventListener("beforeunload", (event) => {
    if (dirty) event.preventDefault();
  });
  new ResizeObserver(render).observe(stage);

  layers.forEach(loadSource);
  renderList();
  renderProps();
  render();
})();
