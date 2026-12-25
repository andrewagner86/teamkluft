// Regeln für die Personalisierung im Browser und die Geometrie der Textebenen.
// Gleichlautend zu catalog/personalization.py bzw. designer/render.py (stretch_corners) –
// Änderungen immer an beiden Stellen vornehmen.
(function () {
  "use strict";

  const LETTER = /^\p{L}$/u;
  const DIGIT = /^[0-9]$/;


  function normalize(text, textCase) {
    text = (text || "").trim().split(/\s+/).filter(Boolean).join(" ");
    if (textCase === "upper") return text.toUpperCase();
    if (textCase === "lower") return text.toLowerCase();
    if (textCase === "title") {
      // Großbuchstabe am Wortanfang, auch nach Bindestrich oder Klammer; nicht nach Apostroph (O'neil)
      return text.toLowerCase().replace(/(^|[^\p{L}\p{N}_'])(\p{L})/gu, (match, before, char) => before + char.toUpperCase());
    }
    return text;
  }

  function charAllowed(char, allowed, extra) {
    if ((extra || "").includes(char) || (allowed !== "letters" && DIGIT.test(char))) return true;
    return allowed !== "digits" && (LETTER.test(char) || char === " ");
  }

  // Gibt eine Fehlermeldung zurück oder "" (wie clean_text in Python).
  function validate(field, text) {
    if (!text) return field.required ? "Bitte „" + field.label + "“ ausfüllen." : "";
    const invalid = [...new Set(Array.from(text).filter((c) => !charAllowed(c, field.allowed, field.extra)))].sort();
    if (invalid.length) return "Nicht erlaubte Zeichen: " + invalid.join(" ") + ". " + (field.allowedHint || "");
    const length = Array.from(text).length;
    if (length > field.maxLength) return "Höchstens " + field.maxLength + " Zeichen (aktuell " + length + ").";
    return "";
  }

  // Homographie: Abbildung der Punkte src auf dst (je vier), als 3×3-Matrix (zeilenweise), oder null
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

  // Ecken einer Textebene für einen Text, der `ratio`-mal so breit ist wie der Platzhalter:
  // gleiche Höhe, um die Mitte verbreitert, auch perspektivisch (wie designer.render.stretch_corners)
  function stretch(corners, ratio) {
    const m = homography([[0, 0], [1, 0], [1, 1], [0, 1]], corners);
    if (!m) return corners;
    const l = 0.5 - ratio / 2;
    const r = 0.5 + ratio / 2;
    return [[l, 0], [r, 0], [r, 1], [l, 1]].map((p) => project(m, p));
  }

  // CSS matrix3d ist spaltenweise: projektive 2D-Abbildung in 4×4 eingebettet (transform-origin 0 0)
  function matrix3d(m) {
    return "matrix3d(" + [m[0], m[3], 0, m[6], m[1], m[4], 0, m[7], 0, 0, 1, 0, m[2], m[5], 0, m[8]].join(",") + ")";
  }

  window.Personalization = { normalize, validate, homography, stretch, matrix3d };
})();
