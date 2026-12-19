// Regeln für die Personalisierung im Browser.
// Gleichlautend zu catalog/personalization.py – Änderungen immer an beiden Stellen vornehmen.
(function () {
  "use strict";

  const SPECIAL_CHARS = new Set([" ", "-", ".", "'"]);
  const LETTER = /^\p{L}$/u;
  const DIGIT = /^[0-9]$/;

  const HEIGHT_RATIO = 0.8;
  const WIDTH_RATIO = 0.95;
  const MIN_READABLE_SCALE = 0.5;
  const NEUTRAL_AREA = [5, 10, 90, 80];

  function normalize(text, textCase) {
    text = (text || "").trim().split(/\s+/).filter(Boolean).join(" ");
    if (textCase === "upper") return text.toUpperCase();
    if (textCase === "lower") return text.toLowerCase();
    if (textCase === "title") {
      return text.toLowerCase().replace(/(^|[\s-])(\S)/gu, (match, before, char) => before + char.toUpperCase());
    }
    return text;
  }

  function charAllowed(char, allowed) {
    if (allowed === "digits") return DIGIT.test(char);
    if (LETTER.test(char) || SPECIAL_CHARS.has(char)) return true;
    return allowed === "letters_digits" && DIGIT.test(char);
  }

  // Gibt eine Fehlermeldung zurück oder "" (wie clean_text in Python).
  function validate(field, text) {
    if (!text) return field.required ? "Bitte „" + field.label + "“ ausfüllen." : "";
    const invalid = [...new Set(Array.from(text).filter((c) => !charAllowed(c, field.allowed)))].sort();
    if (invalid.length) return "Nicht erlaubte Zeichen: " + invalid.join(" ");
    const length = Array.from(text).length;
    if (length > field.maxLength) return "Höchstens " + field.maxLength + " Zeichen (aktuell " + length + ").";
    return "";
  }

  // widthPerPx: Breite des Texts bei Schriftgröße 1 px
  function fitFontSize(widthPerPx, areaWidth, areaHeight) {
    let size = areaHeight * HEIGHT_RATIO;
    if (widthPerPx > 0) size = Math.min(size, (areaWidth * WIDTH_RATIO) / widthPerPx);
    return { size: size, readable: size >= areaHeight * HEIGHT_RATIO * MIN_READABLE_SCALE };
  }

  window.Personalization = { normalize, validate, fitFontSize, NEUTRAL_AREA };
})();
