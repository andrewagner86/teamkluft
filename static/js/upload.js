// Bild-Upload: Ablage für Drag & Drop (lädt sofort hoch) und Anzeige der gewählten Dateien.
(function () {
  "use strict";

  const form = document.querySelector("[data-upload-form]");
  if (!form) return;
  const zone = form.querySelector("[data-dropzone]");
  const input = zone.querySelector("input[type=file]");
  const info = zone.querySelector("[data-dropzone-files]");
  const button = form.querySelector("[data-upload-submit]");
  const hint = info.textContent;

  function showFiles() {
    const files = Array.from(input.files);
    if (!files.length) {
      info.textContent = hint;
      return;
    }
    const names = files.map((f) => f.name).join(", ");
    info.textContent = (files.length === 1 ? "1 Bild ausgewählt: " : files.length + " Bilder ausgewählt: ") + names;
  }

  function hasFiles(event) {
    return Array.from(event.dataTransfer ? event.dataTransfer.types : []).includes("Files");
  }

  // Daneben fallen gelassene Dateien nicht im Browser öffnen
  ["dragover", "drop"].forEach((type) => window.addEventListener(type, (event) => {
    if (hasFiles(event)) event.preventDefault();
  }));

  let depth = 0;  // dragenter/-leave feuern auch für Kindelemente
  zone.addEventListener("dragenter", (event) => {
    if (!hasFiles(event)) return;
    depth += 1;
    zone.classList.add("dragover");
  });
  zone.addEventListener("dragleave", () => {
    depth = Math.max(0, depth - 1);
    if (!depth) zone.classList.remove("dragover");
  });
  zone.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  });
  zone.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth = 0;
    zone.classList.remove("dragover");
    const images = Array.from(event.dataTransfer.files).filter((f) => f.type.startsWith("image/"));
    if (!images.length) {
      info.textContent = "Keine Bilddateien dabei – bitte JPG, PNG oder WebP ablegen.";
      return;
    }
    const transfer = new DataTransfer();
    images.forEach((f) => transfer.items.add(f));
    input.files = transfer.files;
    showFiles();
    form.requestSubmit(button);
  });

  input.addEventListener("change", showFiles);
  form.addEventListener("submit", () => {
    const count = input.files.length;
    zone.classList.add("uploading");
    button.disabled = true;
    info.textContent = count > 1 ? count + " Bilder werden hochgeladen …" : "Bild wird hochgeladen …";
  });
})();
