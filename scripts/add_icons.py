"""Übernimmt Icons aus Material Design Icons (https://pictogrammers.com/library/mdi/) nach ui/icons.py.

Aufruf mit dem svg-Ordner des npm-Pakets @mdi/svg:

    python scripts/add_icons.py PFAD/zu/@mdi/svg/svg cart-outline pencil-outline ...

Bereits vorhandene Icons bleiben erhalten. Ohne Namen werden alle vorhandenen
aus dem angegebenen Paket neu eingelesen (z. B. nach einem Update).
"""

import re
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "ui" / "icons.py"
HEADER = '''"""SVG-Pfade aus Material Design Icons von Pictogrammers.

Quelle: https://pictogrammers.com/library/mdi/ (npm-Paket @mdi/svg {version})
Lizenz: Apache License 2.0, siehe ui/LICENSE-MDI.txt.
Diese Datei wird von scripts/add_icons.py erzeugt.
"""

ICONS = {{
'''


def read_existing():
    if not TARGET.exists():
        return {}
    namespace = {}
    exec(TARGET.read_text(encoding="utf-8"), namespace)
    return dict(namespace["ICONS"])


def main(svg_dir, names):
    svg_dir = Path(svg_dir)
    icons = read_existing()
    package = svg_dir.parent / "package.json"
    version = re.search(r'"version":\s*"([^"]+)"', package.read_text(encoding="utf-8")).group(1) if package.exists() else "?"
    for name in names or list(icons):
        svg = (svg_dir / f"{name}.svg").read_text(encoding="utf-8")
        paths = re.findall(r'<path d="([^"]+)"', svg)
        if len(paths) != 1:
            raise SystemExit(f"{name}: erwartet genau einen Pfad, gefunden {len(paths)}")
        icons[name] = paths[0]
    lines = [HEADER.format(version=version)]
    lines += [f'    "{name}": "{icons[name]}",\n' for name in sorted(icons)]
    lines.append("}\n")
    TARGET.write_text("".join(lines), encoding="utf-8")
    print(f"{len(icons)} Icons in {TARGET}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2:])
