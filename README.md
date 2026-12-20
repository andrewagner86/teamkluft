# onlineshop

Mandantenfähiger Shop für Sammelbestellungen von Vereinskleidung (Arbeitstitel).
Fachliches Konzept: [docs/KONZEPT.md](docs/KONZEPT.md)

**Technik:** Python 3.14, Django 6.1, PostgreSQL, Docker

**Konvention:** URLs, Code-Bezeichner (Modelle, Felder, URL-Namen, Query-Parameter, Aktionen) und Dateinamen sind englisch. Die Oberfläche und die E-Mails sind deutsch.

## Aufbau

| Pfad | Inhalt |
|---|---|
| `config/` | Einstellungen, URLs für Mandanten (`urls_tenant.py`) und Systemadmin (`urls_system.py`) |
| `tenants/` | Mandanten, Erkennung über die Subdomain, Basisklasse `TenantAwareModel` |
| `accounts/` | Konten (Login per E-Mail), Mandanten-Zugänge mit Rolle und Status, Anmeldung |
| `catalog/` | Katalog: Lieferanten, Kategorien, Merkmale, Artikel, Varianten, Bilder; Shop-Ansicht der Artikel |
| `orders/` | Sammelbestellungen, Warenkorb, Bestellungen der Besteller |
| `backoffice/` | Verwaltung für Mandanten-Admins unter `/manage/` (Zugänge, Sammelbestellungen, Auswertungen, Ausgabe, Katalogpflege) |
| `templates/emails/` | E-Mail-Vorlagen (Betreff und Text) |
| `templates/`, `static/` | Oberfläche |

### Mandanten
- `<slug>.<SHOP_BASE_DOMAIN>` ist der Shop eines Mandanten, `admin.<SHOP_BASE_DOMAIN>` die Systemverwaltung (Django-Admin).
- Fachliche Modelle erben von `tenants.models.TenantAwareModel`:
  - `Model.objects` liefert nur Daten des aktuellen Mandanten und wirft einen Fehler, wenn keiner aktiv ist.
  - `Model.all_objects` ist ungefiltert, nur für Systemadmin und Verwaltungsbefehle.
  - Außerhalb einer Anfrage: `with tenant_context(tenant): ...`
  - Untergeordnete Tabellen (z. B. Merkmalswerte, Varianten, Artikelbilder) tragen keine eigene Mandanten-ID. Sie werden nur über ihr übergeordnetes, mandantengebundenes Objekt geladen.
- Formulare im Mandantenbereich erben von `tenants.forms.TenantModelForm`. Sonst bieten Auswahlfelder Datensätze aller Mandanten an.
- Uploads liegen unter `media/tenants/<id>/…` und werden über `/media/` nur auf der Subdomain des jeweiligen Mandanten ausgeliefert.
- **Mandant löschen** (Systemverwaltung → Mandant → Löschen): Eine Bestätigungsseite zeigt, wie viele Bestellungen, Artikel, Zugänge und Konten betroffen sind, und verlangt die Eingabe der Subdomain. Gelöscht werden alle Daten und Dateien des Mandanten (`tenants/services.py`, in fester Reihenfolge wegen geschützter Verweise). Optional auch die Konten, die zu keinem anderen Mandanten gehören (Systemadmins ausgenommen). Sammel-Löschen über die Liste ist für Mandanten abgeschaltet. Wer die Daten behalten will, schaltet den Mandanten stattdessen inaktiv.

### Katalog
- **Merkmale** (Farbe, Größe …) mit Werten werden einmal pro Mandant angelegt.
- Am **Artikel** wählt man die angebotenen Werte mit Aufpreis. Aus allen Kombinationen entstehen automatisch die **Varianten** (`catalog.services.sync_variants`). Varianten lassen sich als nicht lieferbar markieren oder mit festem Preis versehen.
- **Preis** = Grundpreis + Aufpreise der gewählten Werte, oder der feste Preis der Variante.
- **Bilder** können auf Merkmalswerte eingeschränkt werden. Passen eingeschränkte Bilder zur Auswahl, ersetzen sie die allgemeinen. Die Logik steht in `select_images` und gleichlautend in `static/js/product.js`.
- **Bildverarbeitung** (`catalog/images.py`, `catalog/signals.py`): Hochgeladene Artikelbilder und Größentabellen werden nach der EXIF-Ausrichtung gedreht, auf höchstens 2000 px verkleinert und neu gespeichert (JPEG, mit Transparenz PNG), wodurch Metadaten wie der GPS-Ort wegfallen. Für Artikelbilder entstehen WebP-Fassungen mit 480 und 1200 px Breite neben dem Original (`abc.jpg` → `abc.w480.webp`). Der Shop nutzt sie per `srcset`, fehlende Fassungen werden beim ersten Abruf erzeugt.
- **Aufräumen**: Beim Löschen von Bildern, Artikeln (samt Bildern) und Schriften sowie beim Ersetzen einer Datei werden Original und Fassungen gelöscht, erst nach erfolgreichem Abschluss der Transaktion. Für Altlasten: `python manage.py cleanup_media` zeigt verwaiste Dateien unter `tenants/` an, mit `--delete` werden sie gelöscht. Dateien, die jünger als eine Stunde sind, bleiben unberührt.

### Personalisierung
- **Schriften** (TTF/OTF) lädt der Mandanten-Admin unter *Verwaltung → Schriften* hoch. Für den ersten Mandanten ist das Caladea Bold, als TTF über Google Fonts erhältlich. Schriften werden vom eigenen Server ausgeliefert, nicht von Google.
- **Personalisierungsfeld am Artikel:** Bezeichnung, Schrift, Schreibweise, maximale Länge, erlaubte Zeichen, Aufpreis, eine oder mehrere Schriftfarben, optional ein Vorschau-Bereich in Prozent des Bildes.
- **Vorschau:** Artikelbilder mit „Vorschaubild für Personalisierung“ zeigen den Namen im markierten Bereich. Bei mehreren Farben markiert man jede passende Ansicht, die Auswahl folgt dann der gewählten Farbe. Ohne Bild erscheint der Name auf neutralem Hintergrund.
- Die Regeln (Normalisierung, erlaubte Zeichen, Schriftgröße) gibt es zweimal: in `catalog/personalization.py` für Server-Vorschau und Prüfung, in `static/js/personalization.js` für die Live-Vorschau. Beide müssen übereinstimmen.
- Die Server-Vorschau (`…/personalization/<id>/preview.png?text=…`) ist für Bestellbestätigungen und Listen gedacht.

### Sammelbestellung und Warenkorb
- **Sammelbestellung** (`OrderRound`): Entwurf → offen → geschlossen → beim Lieferanten bestellt → geliefert → abgeschlossen. Pro Mandant ist höchstens eine Runde offen, abgesichert durch einen Datenbank-Constraint. Optional lassen sich die bestellbaren Artikel einschränken.
- Besteller können vormerken und ändern, solange die Runde offen ist und der Zeitraum läuft (`accepting_orders`). Nach dem Bestellschluss ist das automatisch gesperrt, auch wenn der Admin die Runde noch nicht geschlossen hat.
- **Bestellung** (`Order`): Im Entwurf ist sie der Warenkorb (höchstens einer pro Konto und Runde, per Constraint) und zählt nicht. Jedes „Abschicken“ macht daraus eine eigene, verbindliche Bestellung mit Nummer und Bestätigungsmail; danach ist der Warenkorb leer. Ein Konto kann also mehrere Bestellungen pro Runde haben. Jede lässt sich bis zum Bestellschluss auf ihrer Seite ändern oder stornieren.
- **Positionen** halten Artikelname, Variante, Artikelnummer und Preise beim Vormerken fest. Spätere Katalogänderungen wirken sich nicht aus.
- Bereits bestellte Varianten werden beim Ändern der Merkmale nicht gelöscht, sondern als nicht lieferbar markiert. Bestellte Artikel lassen sich nicht löschen.
- Anmeldung ist nur mit bestätigter E-Mail und aktivem Zugang (`Membership`) zum jeweiligen Mandanten möglich. Sitzungen gelten nur für eine Subdomain.

### Auswertungen und Ausgabe
- **Auswertungen** (`backoffice/reports.py`): Lieferantenliste (Mengen je Lieferant, Artikelnummer und Variante), Personalisierungsliste (im PDF mit Vorschaubild) und Packliste pro Person (alle ihre Bestellungen zusammen, mit Bestellnummer je Position), jeweils als PDF, Excel und CSV (Semikolon, UTF-8 mit BOM). Sie enthalten nur abgeschickte Bestellungen. Jede Liste wird einmal als `Report` aufgebaut und dann in das gewünschte Format geschrieben.
- **Abholtermine** (`PickupSlot`): Datum, Uhrzeit von–bis, Ort und Hinweis, gepflegt im Formular der Sammelbestellung. „Abholtermine verschicken“ schickt jeder Person, die noch nicht abgeholt hat, eine E-Mail mit Terminen, allen ihren Bestellungen und dem zu zahlenden Gesamtbetrag.
- **Ausgabe** (`/manage/rounds/<id>/handout/`): Ansicht fürs Handy mit einer Karte pro Person (alle ihre Bestellungen, `orders.services.Customer`), Suche (Name, E-Mail, Bestellnummer), Kassenübersicht und dem Knopf „Bezahlt & abgeholt“, der für alle Bestellungen der Person gilt. In der Bestellansicht lassen sich einzelne Bestellungen getrennt verbuchen. Beim Bezahlen wird der aktuelle Betrag festgehalten. Ändert sich die Summe danach, zeigt die Ausgabe die Differenz zum Kassieren oder Erstatten.
- **Korrekturen durch Admins**: Menge, Preise und Personalisierungstexte einer Position ändern (Texte werden wie im Shop geprüft), Positionen entfernen, vergessene Warenkörbe als abgeschickt übernehmen, Bestellungen stornieren. Optional bekommt der Besteller eine E-Mail. Alles landet im Protokoll der Bestellung (`OrderLog`). Nach „abgeschlossen“ sind keine Korrekturen mehr möglich.

### Registrierung und Freischaltung
1. `/account/register/` legt das Konto und einen wartenden Zugang an und schickt einen Bestätigungslink (3 Tage gültig).
2. Nach der Bestätigung werden die Mandanten-Admins per Mail informiert. Gibt es noch keinen Admin, geht die Mail an die Kontakt-E-Mail des Mandanten.
3. Unter `/manage/members/` schalten Admins den Zugang frei oder lehnen ihn ab. Der Nutzer wird jeweils per Mail informiert.

Einladungscodes (`/manage/members/invites/`): Wer bei der Registrierung einen gültigen Code angibt, bekommt sofort einen aktiven Zugang; nach der E-Mail-Bestätigung geht keine Freischaltungs-Bitte an die Admins. Codes sind mehrfach nutzbar, optional bis zu einem Datum gültig (einschließlich) und lassen sich deaktivieren. Groß-/Kleinschreibung und Leerzeichen spielen keine Rolle. Der Link `/account/register/?code=…` füllt das Feld vor. Ist die Selbstregistrierung des Mandanten aus, geht die Registrierung nur mit gültigem Code. Benutzte Codes lassen sich nicht löschen, nur deaktivieren.

Der erste Mandanten-Admin wird in der Systemverwaltung angelegt: Konto anlegen und beim Mandanten einen Zugang mit Rolle „Mandanten-Admin“ und Status „aktiv“ hinzufügen. Vom Systemadmin angelegte Konten gelten als bestätigt.

Ohne `EMAIL_HOST` werden Mails nur in die Konsole bzw. ins Container-Log geschrieben. Dort findet man in der Entwicklung die Bestätigungslinks.

### Eigenes Profil
Unter `/account/profile/` (Name oben rechts in der Kopfzeile) ändern Mitglieder selbst:
- **Name** (Vor- und Nachname, beide Pflicht).
- **E-Mail-Adresse:** mit aktuellem Passwort. Ein Bestätigungslink (3 Tage gültig) geht an die neue Adresse, erst danach gilt sie. Die alte Adresse bekommt einen Hinweis. Adressen, die schon ein anderes Konto nutzt, werden abgelehnt.
- **Passwort:** mit aktuellem Passwort, die Anmeldung bleibt bestehen, per Mail kommt ein Hinweis.

Falsche Passwörter auf der Profilseite zählen wie fehlgeschlagene Anmeldungen. Das Konto gilt für alle Shops der Installation, die Seite nennt die anderen Shops.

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

- Systemverwaltung: http://admin.localhost:8000/. Dort einen Mandanten (z. B. Subdomain `verein-a`) und einen Zugang anlegen.
- Shop: http://verein-a.localhost:8000/

Subdomains von `localhost` funktionieren in Chrome, Firefox und Edge ohne Eintrag in der hosts-Datei.

### Beispieldaten zum Ausprobieren

```powershell
$env:DJANGO_DEBUG = "1"
.\.venv\Scripts\python manage.py seed_demo          # einmalig anlegen
.\.venv\Scripts\python manage.py seed_demo --reset  # Demo-Daten löschen und frisch anlegen
```

Legt den Mandanten „TSV Musterstadt“ unter http://demo.localhost:8000/ an. Er enthält fünf Artikel mit gezeichneten Platzhalterbildern, Namensdruck auf Trainingsjacke und Funktionsshirt, eine offene Sammelbestellung und eine gelieferte (für Auswertungen und Ausgabe). Dazu kommen Testkonten (`verein@`, `anna@`, `ben@`, `clara@`, `david@`, `system@demo.example`, Passwort `Demo-Passwort-1`) und der Einladungscode `TSV-WILLKOMMEN` (60 Tage gültig) sowie ein abgelaufener Code. Der Befehl läuft nur mit `DJANGO_DEBUG=1`. Die Platzhalterschrift kennt keine Umlaute, für echte Namen die richtige Schrift hochladen.

Tests:

```powershell
$env:DJANGO_DEBUG = "1"; .\.venv\Scripts\python manage.py test
```

## Betrieb mit Docker

```sh
cp .env.example .env    # SHOP_BASE_DOMAIN, DJANGO_SECRET_KEY, POSTGRES_PASSWORD setzen
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

Beim Start laufen die Migrationen automatisch.

Tests im Container (gegen PostgreSQL):

```sh
docker compose exec -e DJANGO_DEBUG=1 web python manage.py test
```

Davor gehört ein Reverse Proxy (z. B. Traefik oder Caddy), der
- für `*.SHOP_BASE_DOMAIN` ein Wildcard-Zertifikat hat (Let's Encrypt per DNS-Challenge),
- auf Port `SHOP_PORT` weiterleitet und dabei den Host-Header unverändert lässt,
- `X-Forwarded-Proto: https` setzt.

Im DNS reicht ein Wildcard-Eintrag `*.SHOP_BASE_DOMAIN`. Für neue Mandanten muss dann nichts mehr geändert werden.

**Backup:** Datenbank (`docker compose exec db pg_dump -U onlineshop onlineshop`) und Volume `media`.
