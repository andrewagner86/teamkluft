// Reihenfolge per Drag & Drop, sofort gespeichert (Verwaltung).
//
// Markup: Container mit data-sortable="<URL>", darin Einträge mit data-sort-id und je einem Griff
// [data-sort-handle] (Knopf). Gezogen wird am Griff – mit Maus, Finger oder Stift (Pointer Events);
// per Tastatur verschieben Pfeiltasten auf dem Griff den Eintrag. Danach geht die neue Reihenfolge als
// {"ids": [...]} an die URL; schlägt das fehl, springt die Liste zurück.
(function () {
  "use strict";

  function csrfToken() {
    const cookie = document.cookie.split("; ").find((c) => c.startsWith("csrftoken="));
    if (cookie) return decodeURIComponent(cookie.split("=")[1]);
    const input = document.querySelector("input[name=csrfmiddlewaretoken]");
    return input ? input.value : "";
  }

  // Kurze Rückmeldung unten rechts, die niemandem Platz wegnimmt
  let toast = null;
  let toastTimer = null;
  function notify(text, kind) {
    if (!toast) {
      toast = Object.assign(document.createElement("div"), { className: "sort-toast" });
      toast.setAttribute("role", "status");
      document.body.append(toast);
    }
    toast.textContent = text;
    toast.dataset.kind = kind || "";
    toast.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), kind === "error" ? 5000 : 2000);
  }

  function setup(container) {
    const items = () => Array.from(container.children).filter((el) => el.matches("[data-sort-id]"));
    const ids = () => items().map((el) => el.dataset.sortId);

    async function save(previous) {
      const current = ids();
      if (current.join() === previous.join()) return;
      container.classList.add("sort-saving");
      try {
        const response = await fetch(container.dataset.sortable, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRFToken": csrfToken() },
          body: JSON.stringify({ ids: current }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok || !result.ok) throw new Error(result.error || "Die Reihenfolge konnte nicht gespeichert werden.");
        notify(result.message || "Reihenfolge gespeichert.", "ok");
        container.dispatchEvent(new CustomEvent("sortable:saved", { bubbles: true, detail: { ids: current } }));
      } catch (error) {
        // Zurück auf den gespeicherten Stand
        const byId = new Map(items().map((el) => [el.dataset.sortId, el]));
        const anchor = items()[items().length - 1].nextSibling;
        previous.forEach((id) => container.insertBefore(byId.get(id), anchor));
        notify(error.message || "Die Reihenfolge konnte nicht gespeichert werden.", "error");
      } finally {
        container.classList.remove("sort-saving");
      }
    }

    // --- Ziehen -----------------------------------------------------------------------
    let drag = null;

    function onPointerDown(event) {
      const handle = event.target.closest("[data-sort-handle]");
      if (!handle || !container.contains(handle) || event.button > 0) return;
      const item = handle.closest("[data-sort-id]");
      if (!item || item.parentElement !== container) return;
      event.preventDefault();
      try { handle.setPointerCapture(event.pointerId); } catch (error) { /* Zeiger schon weg */ }
      drag = { item, handle, before: ids(), pointerId: event.pointerId };
      item.classList.add("sort-dragging");
      container.classList.add("sort-active");
    }

    function onPointerMove(event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const under = document.elementFromPoint(event.clientX, event.clientY);
      const target = under && under.closest("[data-sort-id]");
      if (!target || target === drag.item || target.parentElement !== container) return;
      const list = items();
      const from = list.indexOf(drag.item);
      const to = list.indexOf(target);
      // Nach unten/rechts gezogen: hinter das Ziel, sonst davor
      container.insertBefore(drag.item, to > from ? target.nextSibling : target);
    }

    function onPointerUp(event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const { item, before } = drag;
      drag = null;
      item.classList.remove("sort-dragging");
      container.classList.remove("sort-active");
      save(before);
    }

    container.addEventListener("pointerdown", onPointerDown);
    container.addEventListener("pointermove", onPointerMove);
    container.addEventListener("pointerup", onPointerUp);
    container.addEventListener("pointercancel", onPointerUp);

    // --- Tastatur ---------------------------------------------------------------------
    container.addEventListener("keydown", (event) => {
      const handle = event.target.closest("[data-sort-handle]");
      if (!handle) return;
      const step = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[event.key];
      if (!step) return;
      event.preventDefault();
      const item = handle.closest("[data-sort-id]");
      const list = items();
      const index = list.indexOf(item);
      const neighbour = list[index + step];
      if (!neighbour) return;
      const before = ids();
      container.insertBefore(item, step > 0 ? neighbour.nextSibling : neighbour);
      handle.focus();
      save(before);
    });

    // Klick auf den Griff soll nichts absenden oder öffnen
    container.addEventListener("click", (event) => {
      if (event.target.closest("[data-sort-handle]")) event.preventDefault();
    });
  }

  document.querySelectorAll("[data-sortable]").forEach(setup);
})();
