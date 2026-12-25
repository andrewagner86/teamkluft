// Einstellungen → Erscheinungsbild: Farbwähler und #RRGGBB-Feld abgleichen, Kopfzeile live in der Vorschau.
(function () {
  "use strict";
  const HEX = /^#[0-9a-f]{6}$/i;

  // Schwarz oder Weiß – was auf dem Hintergrund besser lesbar ist (wie ShopSettings.text_color_on)
  function textColorOn(hex) {
    const channel = (i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    };
    const l = 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
    return 1.05 / (l + 0.05) >= (l + 0.05) / 0.05 ? "#ffffff" : "#111111";
  }

  document.querySelectorAll("[data-color-input]").forEach((box) => {
    const picker = box.querySelector("[data-color-picker]");
    const text = box.querySelector("[data-color-text]");
    picker.addEventListener("input", () => { text.value = picker.value; text.dispatchEvent(new Event("input", { bubbles: true })); });
    text.addEventListener("input", () => { if (HEX.test(text.value.trim())) picker.value = text.value.trim().toLowerCase(); });
  });

  const form = document.querySelector("[data-appearance-form]");
  const preview = form && form.querySelector("[data-header-preview]");
  if (!preview) return;
  const field = (name) => form.elements[name];
  const logo = preview.querySelector("[data-preview-logo]");
  const name = preview.querySelector("[data-preview-name]");
  const button = preview.querySelector("[data-preview-button]");
  let hasLogo = !logo.hidden;

  const footer = form.querySelector("[data-footer-preview]");
  const fonts = JSON.parse(document.getElementById("font-stacks").textContent);
  const color = (name) => { const v = field(name).value.trim(); return HEX.test(v) ? v : null; };

  function update() {
    const brand = color("brand_color");
    const header = color("header_color") || brand;
    const accent = color("accent_color");
    const footerColor = color("footer_color");
    if (header) Object.assign(preview.style, { background: header, color: textColorOn(header) });
    preview.style.borderBottom = accent ? `3px solid ${accent}` : "";
    footer.style.borderTop = accent ? `3px solid ${accent}` : "";
    footer.style.background = footerColor || "";
    footer.style.color = footerColor ? textColorOn(footerColor) : "";
    const font = fonts[field("font").value] || fonts.system;
    preview.style.fontFamily = footer.style.fontFamily = font;
    logo.className = `logo-${field("logo_size").value}`;
    if (brand) Object.assign(button.style, { background: brand, color: textColorOn(brand) });
    const clear = field("logo-clear");
    const showLogo = hasLogo && !(clear && clear.checked);
    logo.hidden = !showLogo;
    name.hidden = showLogo && !field("show_name_with_logo").checked;
    name.textContent = field("name").value || name.textContent;
  }

  field("logo").addEventListener("change", (event) => {
    const file = event.target.files[0];
    if (file) { logo.src = URL.createObjectURL(file); hasLogo = true; }
    update();
  });
  form.addEventListener("input", update);
  form.addEventListener("change", update);
})();
