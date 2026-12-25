"""Aufbau der Exportdatei: Format, Version, Bereiche und Namen im Archiv."""

FORMAT = "teamkluft-katalog"
VERSION = 1

MANIFEST = "manifest.json"
CATALOG = "catalog.json"
FILES_DIR = "files"

# Wählbare Bereiche, in der Reihenfolge der Oberfläche
MASTER = "master"
FINISHING = "finishing"
FONTS = "fonts"
MOTIFS = "motifs"
PRODUCTS = "products"

SECTIONS = [
    (MASTER, "Stammdaten (Kategorien, Hersteller, Lieferanten, Merkmalsvorlagen)"),
    (FINISHING, "Veredelungen und Farben"),
    (FONTS, "Schriften"),
    (MOTIFS, "Motive"),
    (PRODUCTS, "Artikel"),
]

# Felder eines Lieferanten, die nur mit „Kontaktdaten mitnehmen“ in die Datei kommen
SUPPLIER_CONTACT_FIELDS = ["contact_person", "email", "phone", "customer_number"]

# Bereits komprimierte Formate werden ohne erneute Kompression abgelegt.
STORED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".woff", ".woff2", ".pdf", ".zip"}
