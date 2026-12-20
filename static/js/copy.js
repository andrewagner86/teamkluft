// Knopf „Kopieren“ neben Feldern mit data-copy. Ohne JavaScript bleibt das Feld zum Markieren.
document.addEventListener("DOMContentLoaded", () => {
  if (!navigator.clipboard) return;
  document.querySelectorAll("[data-copy]").forEach((button) => {
    const field = document.getElementById(button.dataset.copy);
    if (!field) return;
    button.hidden = false;
    const label = button.querySelector("span");
    const text = label.textContent;
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(field.value);
        label.textContent = "Kopiert";
      } catch {
        field.select();
        label.textContent = "Bitte manuell kopieren";
      }
      setTimeout(() => (label.textContent = text), 2000);
    });
  });
});
