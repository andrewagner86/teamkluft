// Bilderseite: Einstellungen je Bild ohne Neuladen speichern, damit ungespeicherte Änderungen an
// anderen Bildern erhalten bleiben. Geänderte Bilder werden markiert, „Speichern“ oben speichert sie gemeinsam;
// Enter in einem Feld speichert nur dieses Bild.
(function () {
  "use strict";

  const list = document.querySelector("[data-image-list]");
  if (!list) return;
  const saveAll = list.querySelector("[data-save-all]");
  const forms = Array.from(list.querySelectorAll("form[data-image-form]"));
  const itemOf = (form) => form.closest("[data-image-item]");

  function dirtyForms() {
    return forms.filter((form) => itemOf(form).classList.contains("dirty"));
  }

  function setStatus(form, text, kind) {
    const status = itemOf(form).querySelector("[data-save-status]");
    status.textContent = text;
    status.dataset.kind = kind || "";
  }

  function refresh() {
    saveAll.disabled = saving || !dirtyForms().length;
  }

  function clearErrors(form) {
    form.querySelectorAll(".field-error[data-js-error]").forEach((el) => el.remove());
  }

  function showErrors(form, errors) {
    Object.entries(errors).forEach(([name, messages]) => {
      const input = name && form.querySelector(`[name="${name}"]`);
      const field = input ? input.closest(".field") : null;
      messages.forEach((message) => {
        const p = Object.assign(document.createElement("p"), { className: "field-error", textContent: message });
        p.dataset.jsError = "";
        if (field) field.append(p);
        else form.append(p);
      });
    });
  }

  let saving = false;

  async function save(form) {
    setStatus(form, "Wird gespeichert …", "busy");
    clearErrors(form);
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new FormData(form), headers: { Accept: "application/json" }, credentials: "same-origin",
      });
      const result = await response.json().catch(() => ({ ok: false, errors: {} }));
      if (!result.ok) {
        showErrors(form, result.errors || {});
        setStatus(form, "Nicht gespeichert – bitte prüfen.", "error");
        return false;
      }
      itemOf(form).classList.remove("dirty");
      setStatus(form, "Gespeichert", "ok");
      setTimeout(() => { if (!itemOf(form).classList.contains("dirty")) setStatus(form, "", ""); }, 2500);
      return true;
    } catch (error) {
      setStatus(form, "Speichern fehlgeschlagen – Verbindung prüfen.", "error");
      return false;
    } finally {
      refresh();
    }
  }

  forms.forEach((form) => {
    const markDirty = () => {
      itemOf(form).classList.add("dirty");
      setStatus(form, "Nicht gespeichert", "dirty");
      refresh();
    };
    form.addEventListener("input", markDirty);
    form.addEventListener("change", markDirty);
    // Ohne Speichern-Knopf löst Enter bei mehreren Feldern kein Absenden aus: selbst übernehmen
    form.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target.matches("input:not([type=checkbox])")) {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      await save(form);
    });
  });

  saveAll.addEventListener("click", async () => {
    saving = true;
    refresh();
    for (const form of dirtyForms()) await save(form);  // nacheinander: SQLite/Signale
    saving = false;
    refresh();
  });

  // Seite verlassen (auch Hochladen, Löschen, Designer) mit ungespeicherten Änderungen: nachfragen
  window.addEventListener("beforeunload", (event) => {
    if (dirtyForms().length) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
})();
