// Vorschau-Bereich für die Personalisierung per Maus oder Finger auf dem Bild aufziehen.
// Ohne JavaScript bleiben die vier Zahlenfelder im Formular benutzbar.
(function () {
  "use strict";

  const editor = document.querySelector("[data-area-editor]");
  if (!editor) return;
  const box = editor.querySelector("[data-area-box]");
  const inputs = ["x", "y", "width", "height"].map((k) => document.getElementById("id_area_" + k));
  if (inputs.some((i) => !i)) return;

  const clamp = (v) => Math.min(100, Math.max(0, v));
  const round = (v) => Math.round(v * 100) / 100;

  function showBox() {
    const [x, y, w, h] = inputs.map((i) => parseFloat(i.value));
    if ([x, y, w, h].some(Number.isNaN) || w <= 0 || h <= 0) {
      box.hidden = true;
      return;
    }
    Object.assign(box.style, { left: x + "%", top: y + "%", width: w + "%", height: h + "%" });
    box.hidden = false;
  }

  function percentAt(event) {
    const rect = editor.getBoundingClientRect();
    return [clamp(((event.clientX - rect.left) / rect.width) * 100), clamp(((event.clientY - rect.top) / rect.height) * 100)];
  }

  let start = null;

  editor.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    editor.setPointerCapture(event.pointerId);
    start = percentAt(event);
  });

  editor.addEventListener("pointermove", (event) => {
    if (!start) return;
    const [px, py] = percentAt(event);
    const values = [Math.min(start[0], px), Math.min(start[1], py), Math.abs(px - start[0]), Math.abs(py - start[1])];
    inputs.forEach((input, i) => (input.value = round(values[i])));
    showBox();
  });

  editor.addEventListener("pointerup", () => {
    start = null;
  });

  inputs.forEach((input) => input.addEventListener("input", showBox));
  showBox();
})();
