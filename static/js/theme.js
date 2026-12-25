// Darstellung umschalten (Fuß jeder Seite): Automatisch → Hell → Dunkel. Die Wahl merkt sich der Browser;
// ohne eigene Wahl gilt die Voreinstellung aus den Shop-Einstellungen (data-theme vom Server).
document.addEventListener("DOMContentLoaded", () => {
  const button = document.querySelector("[data-theme-switch]");
  if (!button) return;
  const root = document.documentElement;
  const order = ["auto", "light", "dark"];
  const labels = { auto: "Automatisch", light: "Hell", dark: "Dunkel" };
  const show = () => {
    const theme = order.includes(root.dataset.theme) ? root.dataset.theme : "auto";
    button.querySelector("[data-theme-label]").textContent = `Darstellung: ${labels[theme]}`;
    button.title = "Darstellung wechseln (Automatisch richtet sich nach dem Gerät)";
  };
  button.hidden = false;
  show();
  button.addEventListener("click", () => {
    const next = order[(order.indexOf(root.dataset.theme) + 1) % order.length];
    root.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (e) { /* privater Modus: nur für diese Seite */ }
    show();
  });
});
