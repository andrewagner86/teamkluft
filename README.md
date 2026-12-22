# onlineshop

Shop für Sammelbestellungen von Vereinskleidung (Arbeitstitel). Eine Installation ist ein Shop für einen Verein. Für einen weiteren Verein legt man ein weiteres Deployment an, mit eigener Datenbank, eigenen Konten und eigener Domain.
Fachliches Konzept: [docs/KONZEPT.md](docs/KONZEPT.md)

**Technik:** Python 3.14, Django 6.1, PostgreSQL, Docker

**Konvention:** URLs, Code-Bezeichner (Modelle, Felder, URL-Namen, Query-Parameter, Aktionen) und Dateinamen sind englisch. Die Oberfläche und die E-Mails sind deutsch.

## Aufbau

| Pfad | Inhalt |
|---|---|
| `config/` | Einstellungen und URLs |
| `shop/` | Shop-Einstellungen (`ShopSettings`), Startseite, Impressum, Datenschutz, Auslieferung der Uploads, Health-Check, `seed_demo` |
| `accounts/` | Konten (Login per E-Mail) mit Rolle und Freischaltungsstatus, Registrierung, Einladungscodes, Anmeldung |
| `catalog/` | Katalog: Lieferanten, Kategorien, Merkmale, Artikel, Varianten, Bilder; Shop-Ansicht der Artikel |
| `orders/` | Sammelbestellungen, Warenkorb, Bestellungen der Besteller |
| `backoffice/` | Verwaltung für Admins unter `/manage/` (Zugänge, Einstellungen, Sammelbestellungen, Auswertungen, Ausgabe, Katalogpflege) |
| `templates/emails/` | E-Mail-Vorlagen (Betreff und Text) |
| `templates/`, `static/` | Oberfläche |

### Shop, Rollen und Systemverwaltung
- Der Shop läuft unter genau einer Domain (`SHOP_DOMAIN`).
- **Einstellungen** (`shop.models.ShopSettings`, genau ein Datensatz): Name des Shops, Kontakt-E-Mail, Selbstregistrierung an/aus, Datenschutzerklärung und Impressum. Admins pflegen sie unter *Verwaltung → Einstellungen* (`/manage/settings/`). Der Name erscheint im Seitenkopf und als Absender der E-Mails. In Vorlagen steht er als `shop` bereit.
- **Konten** (`accounts.models.User`) tragen Rolle (Besteller, Admin) und Status (wartet auf Freischaltung, aktiv, abgelehnt, gesperrt). `user.is_member` heißt freigeschaltet, `user.is_shop_admin` freigeschalteter Admin. Djangos `is_active` bleibt der technische Schalter für die Anmeldung überhaupt.
- **Systemverwaltung** (Django-Admin) unter `/admin/`, nur für Konten mit `is_staff`. Sie ist der technische Notzugang (Konten, Fehlversuche, Rohdaten); den Shop verwaltet man unter `/manage/`.
- Uploads liegen unter `media/products/`, `media/size-charts/` und `media/fonts/` und werden über `/media/` ausgeliefert.

### Katalog
- **Merkmale** (Farbe, Größe …) mit Werten werden einmal angelegt und an den Artikeln verwendet. Namen von Lieferanten, Kategorien, Merkmalen und Schriften sind ohne Rücksicht auf Groß-/Kleinschreibung eindeutig.
- Am **Artikel** wählt man die angebotenen Werte mit Aufpreis. Aus allen Kombinationen entstehen automatisch die **Varianten** (`catalog.services.sync_variants`). Varianten lassen sich als nicht lieferbar markieren oder mit festem Preis versehen.
- **Preis** = Grundpreis + Aufpreise der gewählten Werte, oder der feste Preis der Variante.
- **Bilder** können auf Merkmalswerte eingeschränkt werden. Passen eingeschränkte Bilder zur Auswahl, ersetzen sie die allgemeinen. Die Logik steht in `select_images` und gleichlautend in `static/js/product.js`.
- **Bildverarbeitung** (`catalog/images.py`, `catalog/signals.py`): Hochgeladene Artikelbilder und Größentabellen werden nach der EXIF-Ausrichtung gedreht, auf höchstens 2000 px verkleinert und neu gespeichert (JPEG, mit Transparenz PNG), wodurch Metadaten wie der GPS-Ort wegfallen. Für Artikelbilder entstehen WebP-Fassungen mit 480 und 1200 px Breite neben dem Original (`abc.jpg` → `abc.w480.webp`). Der Shop nutzt sie per `srcset`, fehlende Fassungen werden beim ersten Abruf erzeugt.
- **Aufräumen**: Beim Löschen von Bildern, Artikeln (samt Bildern) und Schriften sowie beim Ersetzen einer Datei werden Original und Fassungen gelöscht, erst nach erfolgreichem Abschluss der Transaktion. Für Altlasten: `python manage.py cleanup_media` zeigt verwaiste Dateien in den Upload-Ordnern an, mit `--delete` werden sie gelöscht. Dateien, die jünger als eine Stunde sind, bleiben unberührt.

### Personalisierung
- **Schriften** (TTF/OTF) lädt ein Admin unter *Verwaltung → Schriften* hoch. Für den ersten Verein ist das Caladea Bold, als TTF über Google Fonts erhältlich. Schriften werden vom eigenen Server ausgeliefert, nicht von Google.
- **Personalisierungsfeld am Artikel:** Bezeichnung, Schrift, Schreibweise, maximale Länge, erlaubte Zeichen, Aufpreis, eine oder mehrere Schriftfarben, optional ein Vorschau-Bereich in Prozent des Bildes.
- **Vorschau:** Artikelbilder mit „Vorschaubild für Personalisierung“ zeigen den Namen im markierten Bereich. Bei mehreren Farben markiert man jede passende Ansicht, die Auswahl folgt dann der gewählten Farbe. Ohne Bild erscheint der Name auf neutralem Hintergrund.
- Die Regeln (Normalisierung, erlaubte Zeichen, Schriftgröße) gibt es zweimal: in `catalog/personalization.py` für Server-Vorschau und Prüfung, in `static/js/personalization.js` für die Live-Vorschau. Beide müssen übereinstimmen.
- Die Server-Vorschau (`…/personalization/<id>/preview.png?text=…`) ist für Bestellbestätigungen und Listen gedacht.

### Sammelbestellung und Warenkorb
- **Sammelbestellung** (`OrderRound`): Entwurf → offen → geschlossen → beim Lieferanten bestellt → geliefert → abgeschlossen. Es ist höchstens eine Runde offen, abgesichert durch einen Datenbank-Constraint. Optional lassen sich die bestellbaren Artikel einschränken.
- Besteller können vormerken und ändern, solange die Runde offen ist und der Zeitraum läuft (`accepting_orders`). Nach dem Bestellschluss ist das automatisch gesperrt, auch wenn der Admin die Runde noch nicht geschlossen hat.
- **Bestellung** (`Order`): Im Entwurf ist sie der Warenkorb (höchstens einer pro Konto und Runde, per Constraint) und zählt nicht. Jedes „Abschicken“ macht daraus eine eigene, verbindliche Bestellung mit Nummer und Bestätigungsmail; danach ist der Warenkorb leer. Ein Konto kann also mehrere Bestellungen pro Runde haben. Jede lässt sich bis zum Bestellschluss auf ihrer Seite ändern oder stornieren.
- **Positionen** halten Artikelname, Variante, Artikelnummer und Preise beim Vormerken fest. Spätere Katalogänderungen wirken sich nicht aus.
- Bereits bestellte Varianten werden beim Ändern der Merkmale nicht gelöscht, sondern als nicht lieferbar markiert. Bestellte Artikel lassen sich nicht löschen.
- Anmeldung ist nur mit bestätigter E-Mail und freigeschaltetem Konto möglich. Wird ein Konto gesperrt, endet eine laufende Sitzung bei der nächsten Anfrage.

### Auswertungen und Ausgabe
- **Auswertungen** (`backoffice/reports.py`): Lieferantenliste (Mengen je Lieferant, Artikelnummer und Variante), Personalisierungsliste (im PDF mit Vorschaubild) und Packliste pro Person (alle ihre Bestellungen zusammen, mit Bestellnummer je Position), jeweils als PDF, Excel und CSV (Semikolon, UTF-8 mit BOM). Sie enthalten nur abgeschickte Bestellungen. Jede Liste wird einmal als `Report` aufgebaut und dann in das gewünschte Format geschrieben.
- **Abholtermine** (`PickupSlot`): Datum, Uhrzeit von–bis, Ort und Hinweis, gepflegt im Formular der Sammelbestellung. „Abholtermine verschicken“ schickt jeder Person, die noch nicht abgeholt hat, eine E-Mail mit Terminen, allen ihren Bestellungen und dem zu zahlenden Gesamtbetrag.
- **Ausgabe** (`/manage/rounds/<id>/handout/`): Ansicht fürs Handy mit einer Karte pro Person (alle ihre Bestellungen, `orders.services.Customer`), Suche (Name, E-Mail, Bestellnummer), Kassenübersicht und dem Knopf „Bezahlt & abgeholt“, der für alle Bestellungen der Person gilt. In der Bestellansicht lassen sich einzelne Bestellungen getrennt verbuchen. Beim Bezahlen wird der aktuelle Betrag festgehalten. Ändert sich die Summe danach, zeigt die Ausgabe die Differenz zum Kassieren oder Erstatten.
- **Korrekturen durch Admins**: Menge, Preise und Personalisierungstexte einer Position ändern (Texte werden wie im Shop geprüft), Positionen entfernen, vergessene Warenkörbe als abgeschickt übernehmen, Bestellungen stornieren. Optional bekommt der Besteller eine E-Mail. Alles landet im Protokoll der Bestellung (`OrderLog`). Nach „abgeschlossen“ sind keine Korrekturen mehr möglich.

### Registrierung und Freischaltung
1. `/account/register/` legt das Konto und einen wartenden Zugang an und schickt einen Bestätigungslink (3 Tage gültig).
2. Nach der Bestätigung werden die Admins per Mail informiert. Gibt es noch keinen Admin, geht die Mail an die Kontakt-E-Mail aus den Einstellungen.
3. Unter `/manage/members/` schalten Admins den Zugang frei oder lehnen ihn ab. Der Nutzer wird jeweils per Mail informiert.

Einladungscodes (`/manage/members/invites/`): Wer bei der Registrierung einen gültigen Code angibt, bekommt sofort einen aktiven Zugang; nach der E-Mail-Bestätigung geht keine Freischaltungs-Bitte an die Admins. Codes sind mehrfach nutzbar, optional bis zu einem Datum gültig (einschließlich) und lassen sich deaktivieren. Groß-/Kleinschreibung und Leerzeichen spielen keine Rolle. Der Link `/account/register/?code=…` füllt das Feld vor. Ist die Selbstregistrierung aus, geht die Registrierung nur mit gültigem Code. Benutzte Codes lassen sich nicht löschen, nur deaktivieren.

Der erste Admin entsteht mit `python manage.py createsuperuser`: Superuser sind bestätigt, freigeschaltet und haben die Rolle Admin. Weitere Admins ernennt man unter *Verwaltung → Zugänge* („Zum Admin machen“). In der Systemverwaltung angelegte Konten gelten als bestätigt und freigeschaltet.

Ohne `EMAIL_HOST` werden Mails nur in die Konsole bzw. ins Container-Log geschrieben. Dort findet man in der Entwicklung die Bestätigungslinks.

### Eigenes Profil
Unter `/account/profile/` (Name oben rechts in der Kopfzeile) ändern Mitglieder selbst:
- **Name** (Vor- und Nachname, beide Pflicht).
- **E-Mail-Adresse:** mit aktuellem Passwort. Ein Bestätigungslink (3 Tage gültig) geht an die neue Adresse, erst danach gilt sie. Die alte Adresse bekommt einen Hinweis. Adressen, die schon ein anderes Konto nutzt, werden abgelehnt.
- **Passwort:** mit aktuellem Passwort, die Anmeldung bleibt bestehen, per Mail kommt ein Hinweis.

Falsche Passwörter auf der Profilseite zählen wie fehlgeschlagene Anmeldungen.

### Schutz gegen Passwort-Ausprobieren und Mail-Spam
- `accounts/throttle.py` zählt Versuche in der Datenbank (`ThrottleEvent`), damit alle Worker denselben Stand sehen.
- Anmeldung (Shop und Systemverwaltung): Sperre nach 5 Fehlversuchen für Konto und IP in 15 Minuten, nach 20 für ein Konto von beliebigen IPs pro Stunde und nach 30 von einer IP in 15 Minuten. Während der Sperre wird auch das richtige Passwort abgelehnt. Unbekannte E-Mail-Adressen werden genauso behandelt, damit sich nicht prüfen lässt, welche Konten es gibt. Eine erfolgreiche Anmeldung setzt den Zähler für Konto und IP zurück.
- Passwort-Reset, erneuter Bestätigungslink und „bereits registriert“-Hinweis: höchstens 3 Mails pro Adresse und 10 pro IP und Stunde. Die Antwortseite ist dieselbe, es wird nur keine Mail mehr verschickt. Registrierungen: höchstens 10 pro IP und Stunde. Falsche Einladungscodes: höchstens 10 pro IP und Stunde, danach wird jeder Code abgelehnt.
- Hinter einem Reverse-Proxy muss `SHOP_TRUSTED_PROXIES` gesetzt sein, sonst sehen alle Besucher wie die IP des Proxys aus. IPv6-Adressen werden als /64-Netz gezählt.
- Sperre aufheben: in der Systemverwaltung unter „Fehlversuche (Sperren)“ die Einträge zur E-Mail löschen. Einträge älter als ein Tag werden automatisch entfernt.

### Oberfläche und Pictogramme

- Mobil zuerst: Auf schmalen Bildschirmen stehen die Menüpunkte hinter einem Menü-Knopf (`static/js/menu.js`), breite Tabellen scrollen seitlich.
- Pictogramme stammen aus [Material Design Icons](https://pictogrammers.com/library/mdi/) (Apache 2.0, siehe `ui/LICENSE-MDI.txt`). In Vorlagen: `{% icon "cart-outline" %}`, ohne `{% load %}`. Nur Icons mit Beschriftung daneben sind dekorativ; ein alleinstehendes Icon braucht `label="…"`.
- Die SVG-Pfade liegen in `ui/icons.py`. Weitere Icons übernimmt `python scripts/add_icons.py <Pfad zu @mdi/svg/svg> <name> …` (Namen wie auf der Pictogrammers-Seite). Ein unbekannter Name führt zu einem Fehler statt zu einem leeren Platz.

## Lokale Entwicklung (ohne Docker, mit SQLite)

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
$env:DJANGO_DEBUG = "1"
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py createsuperuser
.\.venv\Scripts\python manage.py runserver
```

- Shop: http://localhost:8000/. Mit dem Superuser anmelden und unter *Verwaltung → Einstellungen* den Namen des Shops setzen.
- Systemverwaltung: http://localhost:8000/admin/

### Beispieldaten zum Ausprobieren

```powershell
$env:DJANGO_DEBUG = "1"
.\.venv\Scripts\python manage.py seed_demo          # einmalig anlegen
.\.venv\Scripts\python manage.py seed_demo --reset  # alle Shop-Daten und Demo-Konten löschen und frisch anlegen
```

Macht aus dem Shop unter http://localhost:8000/ den „TSV Musterstadt“: fünf Artikel mit gezeichneten Platzhalterbildern, Namensdruck auf Trainingsjacke und Funktionsshirt, eine offene Sammelbestellung und eine gelieferte (für Auswertungen und Ausgabe). Dazu kommen Testkonten (`verein@`, `anna@`, `ben@`, `clara@`, `david@`, `system@demo.example`, Passwort `Demo-Passwort-1`) und der Einladungscode `TSV-WILLKOMMEN` (60 Tage gültig) sowie ein abgelaufener Code. Ohne `--reset` bricht der Befehl ab, wenn es schon Katalog- oder Bestelldaten gibt. Er läuft nur mit `DJANGO_DEBUG=1`. Die Platzhalterschrift kennt keine Umlaute, für echte Namen die richtige Schrift hochladen.

Tests:

```powershell
$env:DJANGO_DEBUG = "1"; .\.venv\Scripts\python manage.py test
```

## Betrieb mit Docker

```sh
cp .env.example .env    # SHOP_DOMAIN, DJANGO_SECRET_KEY, POSTGRES_PASSWORD setzen
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

Beim Start laufen die Migrationen automatisch. Danach mit dem Superuser im Shop anmelden und unter *Verwaltung → Einstellungen* Name, Kontakt-E-Mail, Datenschutzerklärung und Impressum eintragen.

**Weiterer Verein:** eigenes Verzeichnis mit eigener `.env` (andere `SHOP_DOMAIN`, `SHOP_PORT` und eigenes Passwort) und eigenem Compose-Projekt, z. B. `docker compose -p tsv-neustadt up -d`. Datenbank, Uploads und Konten sind so vollständig getrennt.

Tests im Container (gegen PostgreSQL):

```sh
docker compose exec -e DJANGO_DEBUG=1 web python manage.py test
```

Davor gehört ein Reverse Proxy (z. B. Traefik oder Caddy), der
- für `SHOP_DOMAIN` ein Zertifikat hat (z. B. Let's Encrypt),
- auf Port `SHOP_PORT` weiterleitet und dabei den Host-Header unverändert lässt,
- `X-Forwarded-Proto: https` setzt.

**Backup:** Datenbank (`docker compose exec db pg_dump -U onlineshop onlineshop`) und Volume `media`.
