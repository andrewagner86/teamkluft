# Teamkluft – Dokumentation

Alles über Teamkluft an einem Ort. Den schnellen Einstieg gibt die [README](../README.md).

1. [Konzept](#teil-1-konzept): wofür Teamkluft da ist und wie es fachlich funktioniert
2. [Technik](#teil-2-technik): Aufbau, Regeln im Detail, Entwicklung und Betrieb mit Docker
3. [Import und Export des Katalogs](#teil-3-import-und-export-des-katalogs): Dateiformat, Abläufe und Ausbaustufen

Die Abschnittsnummern gelten jeweils innerhalb eines Teils.

## Teil 1: Konzept

Stand: 22.12.2026 · Status: v6, abgestimmt

### 1. Ziel

Registrierte und freigeschaltete Nutzer können Vereinskleidung online auswählen und vormerken. Bezahlt und geliefert wird nicht sofort. Die Bestellungen werden in einer **Sammelbestellung** gesammelt. Nach Ende der Sammelphase bestellt der Verein alles gebündelt beim Lieferanten, verteilt die Kleidung und kassiert bei der Abholung.

Der Shop ist ein **eigenständiges Projekt** und läuft im **Docker-Container**. Eine Installation ist **ein Shop für einen Verein**. Will ein weiterer Verein oder ein Projekt den Shop nutzen, bekommt er ein eigenes Deployment mit eigener Datenbank, eigenen Konten und eigener Domain.

### 2. Ein Shop pro Installation

Der Shop wird **selbst gehostet**. Für jeden Verein gibt es eine eigene Installation. Das ist bei selbst gehosteter Software üblich und hat Vorteile:
- **Klare Trennung:** Daten, Konten, Backups und Mail-Konfiguration eines Vereins liegen nie in derselben Datenbank wie die eines anderen.
- **Datenschutz:** Jeder Verein ist allein für seine Daten verantwortlich. Es gibt keine Konten, die für mehrere Vereine gelten und bei denen unklar wäre, wer Auskunft gibt oder löscht.
- **Einfacher Betrieb:** Eine feste Domain mit normalem TLS-Zertifikat, kein Wildcard-DNS. Mit Docker Compose ist ein weiteres Deployment schnell angelegt.
- **Einfacherer Code:** Keine Mandanten-ID an den Tabellen, keine Filterung, die man vergessen könnte.

**Einstellungen des Shops** pflegen die Admins in der Verwaltung:
- Name des Shops (Seitenkopf, Absendername der E-Mails), Kontakt-E-Mail
- Selbstregistrierung an/aus
- Impressum und Datenschutzerklärung
- Später möglich: Logo und Farben (einfaches Branding), Abholorte als Vorlage, allgemeine Hinweise zur Abholung, Löschfrist für alte Bestellungen

Technische Einstellungen (Domain, Mailserver, Datenbank) kommen aus Umgebungsvariablen des Deployments.

### 3. Rollen und Zugang

| Rolle | Aufgaben |
|---|---|
| **Betreiber** (wer die Installation betreibt) | Deployment einrichten, ersten Admin über die Einrichtungsseite anlegen, technische Systemverwaltung, Backup |
| **Admin** (z. B. Kleidungswart, Vorstand) | Registrierungen freischalten, weitere Admins ernennen, Einstellungen pflegen, Artikel, Varianten, Bilder und Preise pflegen, Sammelbestellungen steuern, Auswertungen, Ausgabe und Zahlung erfassen |
| **Besteller** | Artikel ansehen, für die laufende Sammelbestellung vormerken, eigene Bestellungen bis zum Bestellschluss ändern, Bestellhistorie ansehen |

#### 3.1 Nutzerkonto
Ein Nutzerkonto (E-Mail, Passwort, Name) gibt es **einmal pro Person** im Shop. Es hat eine **Rolle** (Besteller oder Admin) und einen **Status** (wartet auf Freischaltung, aktiv, abgelehnt, gesperrt).
- Persönliche Daten des Kontos (E-Mail, Name, Passwort) ändert nur der Nutzer selbst.
- Die technische Systemverwaltung (Django-Admin) ist nur für den Betreiber gedacht. Der Shop wird in der eigenen Verwaltungsoberfläche gepflegt.

#### 3.2 Registrierung mit Freischaltung
Bestellen kann nur, wer ein freigeschaltetes Konto hat.

1. Ein Interessent registriert sich mit Name, E-Mail und Passwort.
2. Er bestätigt seine E-Mail-Adresse über einen Link.
3. Das Konto steht auf **„wartet auf Freischaltung“**. Die Admins bekommen eine Benachrichtigung.
4. Ein Admin **schaltet frei oder lehnt ab**. Der Nutzer wird per E-Mail informiert.
5. Erst danach kann er bestellen.

Ergänzend:
- **Einladungscodes:** Admins legen Codes an, optional mit Ablaufdatum (gültig einschließlich dieses Tages). Wer sich mit einem gültigen Code registriert, ist nach der E-Mail-Bestätigung sofort freigeschaltet, die Schritte 3 und 4 entfallen. Ein Code kann beliebig oft verwendet werden, bis er abläuft oder deaktiviert wird. Verteilt wird er am einfachsten als Link, der den Code schon enthält. Am Konto ist vermerkt, mit welchem Code es entstanden ist.
- Die Selbstregistrierung lässt sich ganz abschalten. Dann kann sich nur noch registrieren, wer einen gültigen Einladungscode hat.
- Admins können Konten sperren. Gesperrte Nutzer können nicht mehr bestellen, ihre alten Bestellungen bleiben erhalten.
- Passwort vergessen: Zurücksetzen per E-Mail-Link.
- **Eigenes Profil:** Mitglieder ändern Name, E-Mail-Adresse und Passwort selbst. Eine neue E-Mail-Adresse gilt erst nach Bestätigung über einen Link an diese Adresse, die alte Adresse wird informiert. Für Adress- und Passwortänderung ist das aktuelle Passwort nötig.
- Status der E-Mail-Adresse: `unbestätigt → bestätigt`
- Status des Kontos: `wartet auf Freischaltung → aktiv | abgelehnt | gesperrt`

### 4. Fachliches Modell

#### 4.0 Lieferant
Aktuell gibt es nur einen Lieferanten. Weil es später mehrere werden können, ist der Lieferant trotzdem ein **eigener Datensatz**:
- Name, Ansprechpartner, E-Mail, Telefon, Kundennummer des Vereins beim Lieferanten
- Jeder Artikel ist genau einem Lieferanten zugeordnet. Gibt es nur einen, wird er automatisch vorbelegt, und der Admin muss nichts auswählen.
- Die Lieferantenliste wird **pro Lieferant** erzeugt. Bei einem Lieferanten ist das eine Liste, bei mehreren entsteht automatisch eine pro Lieferant.

#### 4.1 Artikel
Ein Kleidungsstück, z. B. „Trainingsjacke“.
- Name, Beschreibung, Kategorie (Jacken, Shirts, Kinder …), Sortierung
- Lieferant und Artikelnummer beim Lieferanten (nötig für die Bestellung)
- aktiv/inaktiv (inaktive Artikel bleiben in alten Bestellungen erhalten)
- optional: Größentabelle (als Bild oder Tabelle)

#### 4.2 Varianten: allgemein gehalten
Farbe und Größe werden nicht fest eingebaut. Es gibt stattdessen frei definierbare **Merkmale**:

- **Merkmal**: z. B. „Farbe“, „Größe“, „Schnitt“ (Damen/Herren/Unisex), „Ärmel“ …
- **Merkmalswert**: z. B. Farbe = Rot, Schwarz; Größe = 116, 128, S, M, L, XL
- Pro Artikel legt der Admin fest, welche Merkmale und welche Werte es gibt.
- Eine **Variante** ist eine konkrete Kombination, z. B. „Rot / M / Herren“. Einzelne Kombinationen lassen sich sperren, wenn der Lieferant sie nicht anbietet. Optional hat jede Variante eine eigene Lieferanten-Artikelnummer.

#### 4.3 Bilder
Bilder hängen meist nur an der **Farbe**, nicht an der Größe. Deshalb gilt:
- Bilder werden dem Artikel zugeordnet und können **auf Merkmalswerte eingeschränkt** werden (z. B. „gilt für Farbe = Rot“).
- Der Shop zeigt die Bilder, die zur aktuellen Auswahl passen. Gibt es keine passenden, zeigt er die allgemeinen Artikelbilder.
- Mehrere Bilder pro Artikel (vorne, hinten, Detail), mit Reihenfolge und Hauptbild.
- Auf einem Bild kann der Vorschau-Bereich für die Personalisierung markiert werden (siehe 4.5).

#### 4.4 Preise
Der Preis setzt sich aus drei Teilen zusammen:
- **Grundpreis** pro Artikel
- **Aufpreis (oder Abschlag) pro Merkmalswert**, z. B. XXL–4XL +3 €, Kindergrößen −5 €
- **Aufpreis pro Personalisierungsfeld**, z. B. Name +5 €, Rückennummer +3 €

**Endpreis = Grundpreis + Summe der Merkmals-Aufpreise + Summe der genutzten Personalisierungs-Aufpreise**

Optional kann der Admin für einzelne Varianten einen **festen Preis** setzen. Dieser überschreibt die Rechnung, falls eine Kombination nicht ins Schema passt.

Der Preis wird beim Vormerken **in der Bestellposition gespeichert**. Spätere Preisänderungen ändern bestehende Bestellungen also nicht.

*Später möglich:* Preisgruppen (z. B. Mitglied/Nichtmitglied), Rabatte, Vereinszuschuss.

#### 4.5 Personalisierung
Aktuell gibt es nur eine Personalisierung: **einen Namen**. Das Modell erlaubt trotzdem mehrere Felder pro Artikel, damit später z. B. eine Rückennummer ohne Umbau dazukommen kann.

**Schriftarten:**
- Der Admin lädt Schriftdateien hoch (TTF/OTF/WOFF2) und gibt ihnen einen Namen, z. B. „Vereinsschrift Block“.
- Hinweis: Die Lizenz der Schrift muss die Nutzung im Web erlauben. Für Schriften wie Google Fonts ist das gegeben.
- Erster Verein: **Caladea Bold**. Die Schrift ist frei lizenziert und über Google Fonts erhältlich. Sie wird als Datei mitgeliefert und lokal ausgeliefert, nicht von Google-Servern geladen. Das ist wegen der DSGVO wichtig.

**Personalisierungsfeld am Artikel**, festgelegt vom Admin:
- Bezeichnung, z. B. „Name auf dem Rücken“
- **Schriftart**: eine der hochgeladenen Schriften. Optional kann der Admin mehrere zur Auswahl freigeben.
- **Schreibweise**: wie eingegeben, NUR GROSSBUCHSTABEN, nur kleinbuchstaben oder Erster Buchstabe Groß. Die Umwandlung geschieht automatisch, Besteller müssen nicht selbst darauf achten.
- maximale Länge, erlaubte Zeichen (z. B. Buchstaben, Leerzeichen, Bindestrich, Umlaute)
- Schriftfarbe: fest vorgegeben oder zur Auswahl
- Pflichtfeld oder optional
- Aufpreis
- **Vorschau-Bereich**: Auf einem Artikelbild (z. B. der Rückenansicht) markiert der Admin ein Rechteck, in dem der Name erscheinen soll.

**Generierte Vorschau:**
- Während der Eingabe sieht der Besteller den Namen **in der festgelegten Schrift, Schreibweise und Farbe auf dem Artikelbild** im markierten Bereich. Passt die gewählte Farbvariante zu einem anderen Bild, wechselt auch die Vorschau.
- Zu lange Namen werden im Bereich verkleinert. Ab einer festgelegten Mindestgröße weist der Shop darauf hin, dass der Name möglicherweise nicht gut lesbar ist.
- Gibt es keinen Vorschau-Bereich, zeigt der Shop den Namen in der Schrift auf neutralem Hintergrund.
- Die Vorschau erscheint auch in der Bestellbestätigung, in „Meine Bestellungen“ und in der Personalisierungsliste. So sieht der Lieferant genau, was gewünscht ist.
- Gespeichert werden der umgewandelte Text und die gewählten Optionen. Die Vorschau lässt sich daraus jederzeit neu erzeugen.

Personalisierte Artikel lassen sich nicht umtauschen. Der Besteller bestätigt deshalb vor dem Absenden die Schreibweise anhand der Vorschau.

#### 4.6 Sammelbestellung (Bestellrunde)
- Bezeichnung, z. B. „Frühjahr 2027“
- Zeitraum: Start und **Bestellschluss**
- Auswahl der Artikel, die in dieser Runde bestellbar sind (Standard: alle aktiven)
- Status-Ablauf:
  `Entwurf → offen → geschlossen → beim Lieferanten bestellt → geliefert → abgeschlossen`
- **Es ist immer nur eine Sammelbestellung gleichzeitig „offen“.** Der Shop verhindert das Öffnen einer zweiten. Eine neue Runde kann aber schon als Entwurf vorbereitet werden, und die Abwicklung einer geschlossenen Runde (Lieferung, Ausgabe) darf parallel zur nächsten offenen Runde laufen.
- Ein Besteller kann in einer Runde **mehrere Bestellungen** abschicken, z. B. wenn er etwas vergessen hat. Bis zum Bestellschluss kann er jede davon ändern oder stornieren. Danach ist sie gesperrt. Admins können auch danach noch korrigieren.
- Es gibt keine Mindestmengen. Jede vorgemerkte Position wird bestellt.

#### 4.7 Bestellung (Vormerkung)
- gehört zu einem Nutzerkonto und einer Sammelbestellung
- der Warenkorb ist eine noch nicht abgeschickte Bestellung (höchstens einer pro Konto und Runde); jedes Abschicken erzeugt eine eigene Bestellung mit Nummer und Bestätigungsmail
- bei Ausgabe, Kasse, Packliste und Abholmail werden alle Bestellungen einer Person zusammengefasst: eine Tüte, ein Betrag
- Positionen: Variante, Menge, Personalisierungswerte, gespeicherter Preis
- Status: `vorgemerkt → beim Lieferanten bestellt → abholbereit → abgeholt`
- Zahlstatus: `offen → bezahlt` mit Betrag, Zahlart (vorerst: bar bei Abholung), Datum und erfassendem Admin
- Optional: Kommentar

#### 4.8 Abholtermine
Pro Sammelbestellung legt der Admin einen oder mehrere **Abholtermine** an:
- **Datum und Uhrzeit von–bis**, z. B. „Sa 14.03.2027, 10:00–12:00 Uhr“
- Auch längere **Zeiträume** sind möglich, z. B. „16.03.–20.03.2027, jeweils 17:00–19:00 Uhr beim Training“. Technisch sind das ein Start- und ein Enddatum, die Uhrzeit, ggf. die Wochentage und ein Hinweistext.
- Ort: Auswahl aus den Abholorten des Vereins oder Freitext
- Hinweis, z. B. „Bitte passend bezahlen“

Die Termine stehen in der Benachrichtigung „Ware ist abholbereit“, auf der Shop-Startseite und unter „Meine Bestellungen“. Termine lassen sich nachträglich ergänzen. Bei Änderung oder Absage werden alle betroffenen Besteller per E-Mail informiert.

### 5. Abläufe

#### 5.1 Besteller
1. Registrieren, E-Mail bestätigen, auf Freischaltung warten.
2. Anmelden. Die laufende Sammelbestellung steht mit Bestellschluss oben.
3. Artikel wählen, Merkmale auswählen. Bilder und Preis passen sich der Auswahl an.
4. Ggf. den Namen für die Personalisierung eingeben und das Ergebnis in der Vorschau auf dem Artikelbild prüfen.
5. In den Warenkorb legen und absenden.
6. Bestätigung per E-Mail. Bis zum Bestellschluss kann der Besteller unter „Meine Bestellungen“ ändern oder stornieren.
7. Benachrichtigung, sobald die Ware abholbereit ist, mit dem zu zahlenden Betrag und den Abholterminen.

#### 5.2 Admin
1. Registrierungen freischalten.
2. Lieferant, Schriftarten und Abholorte einmalig anlegen. Danach Artikel mit Merkmalen, Varianten, Bildern, Preisen und Personalisierung anlegen, inklusive Vorschau-Bereich.
3. Sammelbestellung anlegen und öffnen. Optional Info-Mail an alle aktiven Nutzer.
4. Während der Laufzeit: aktuellen Stand ansehen (wie viel ist schon bestellt?).
5. Nach dem Bestellschluss diese Auswertungen erzeugen:
   - **Lieferantenliste** (pro Lieferant): Summe je Variante (Artikelnummer, Farbe, Größe, Menge)
   - **Personalisierungsliste**: je Stück die Variante, der genaue Text, Schrift, Farbe und das Vorschaubild
   - **Packliste je Besteller** für die Ausgabe
   - Export als CSV/Excel und PDF
6. Abholtermine anlegen. Bei Lieferung die Runde auf „geliefert“ setzen. Besteller werden mit den Abholterminen benachrichtigt.
7. **Ausgabe-Ansicht** (fürs Handy oder Tablet bei der Abholung): Besteller suchen, Positionen und offenen Betrag sehen, mit einem Klick „bezahlt und abgeholt“ setzen.
8. Kassenübersicht: Wie viel wurde eingenommen, was ist noch offen?

### 6. Nicht-funktionale Anforderungen
- **Mobil zuerst**: Die meisten bestellen vom Handy aus. Auch die Ausgabe-Ansicht muss auf dem Handy funktionieren.
- **Datenschutz (DSGVO)**: nur nötige Daten speichern, Datenschutzerklärung und Impressum in den Einstellungen, alte Bestellungen nach einer festgelegten Frist löschen oder anonymisieren, Nutzer können ihr Konto löschen lassen
- **Sicherheit**: Passwörter gehasht, Schutz gegen Brute-Force beim Login, Vereine durch getrennte Installationen vollständig voneinander getrennt
- **Betrieb**: Docker-Compose mit App, Datenbank und Reverse Proxy. Bilder liegen in einem Volume. Ein einfaches Backup umfasst Datenbank-Dump und Bilder. Konfiguration über Umgebungsvariablen.
- **Erweiterbarkeit**: Zahlarten werden austauschbar angelegt, damit Lastschrift oder PayPal später ohne Umbau dazukommen können.

### 7. Technik (Vorschlag)
**Python/Django + PostgreSQL im Docker-Container**
- Benutzerverwaltung, Login, Passwort-Reset und Rechte bringt Django mit.
- Die eingebaute Admin-Oberfläche eignet sich für den Betreiber. Für Admins ist eine eigene, einfache Oberfläche sinnvoll, weil sie mobil gut bedienbar sein muss.
- Oberfläche serverseitig gerendert (Django-Templates, ggf. HTMX für die Variantenauswahl). Das hält das Projekt schlank, eine separate Frontend-App ist nicht nötig.
- **Personalisierungs-Vorschau**: Im Browser wird die hochgeladene Schrift per `@font-face` geladen und der Name als SVG über das Artikelbild gelegt. Das reagiert sofort auf jede Eingabe, ohne Serveranfrage. Für E-Mails und PDFs erzeugt der Server dasselbe SVG und wandelt es in ein Bild um (z. B. mit Pillow oder CairoSVG). Beide Wege nutzen dieselben Regeln für Schreibweise, Größe und Position.
- PDF-Export z. B. mit WeasyPrint, Excel-Export mit openpyxl
- passt zu den bestehenden Python- und Docker-Projekten

### 8. Ausbaustufen
**Stufe 1 (MVP)**
- Ein Shop pro Installation mit Grundeinstellungen (Name, Kontakt, Registrierung, Impressum, Datenschutz)
- Registrierung mit E-Mail-Bestätigung und Freischaltung, Login, Passwort-Reset
- Artikel, Merkmale, Varianten, Bilder, Grundpreis, Merkmals- und Personalisierungs-Aufpreise
- Lieferant als eigener Datensatz (zunächst einer)
- Personalisierung „Name“ mit Schriftart, Schreibweise, Farbe und Vorschau auf dem Artikelbild
- Sammelbestellung mit Bestellschluss, nur eine offene Runde gleichzeitig, Bestellen und Ändern bis zum Bestellschluss
- Abholtermine (einzelne Termine und Zeiträume) mit Benachrichtigung
- Lieferantenliste, Personalisierungsliste mit Vorschaubildern, Packliste (CSV/PDF)
- Ausgabe-Ansicht mit Barzahlung bei Abholung

**Stufe 2**
- Einladungslinks, Branding (Logo, Farben)
- Info-Mails an Nutzer
- Besteller wählt einen Abholtermin aus (mit optionaler Höchstzahl pro Termin)
- Weitere Personalisierungsfelder (z. B. Rückennummer)
- Zahlung per Lastschrift (SEPA-Mandat) oder PayPal

**Stufe 3**
- Preisgruppen und Rabatte
- Mehrere Lieferanten mit getrennten Bestelllisten und eigenem Status, Lagerbestand für Restposten (Sofortverkauf)
- Statistiken über mehrere Runden

### 9. Entschiedene Punkte
| Thema | Entscheidung |
|---|---|
| Zugang | Nur registrierte Nutzer mit Freischaltung durch einen Admin |
| Preise | Grundpreis plus Aufpreise je Merkmalswert und je Personalisierung, keine Preisgruppen |
| Bezahlung | Bar bei Abholung. Lastschrift und PayPal kommen eventuell später. |
| Betrieb | Docker, eigenständig, keine Anbindung an Admidio |
| Installationen | Ein Shop pro Installation. Ein weiterer Verein bekommt ein eigenes Deployment (keine Mandanten in einer Installation, entschieden am 22.12.2026). |
| URL | Eine feste Domain pro Installation |
| Nutzerkonten | Ein Konto pro Person und Shop, mit Rolle und Status. Keine Konten über mehrere Installationen. |

| Lieferanten | Aktuell einer. Er ist aber ein eigener Datensatz, damit später mehrere möglich sind. |
| Personalisierung | Aktuell nur ein Name. Schriftart, Schreibweise und Farbe gibt der Admin vor. Der Besteller sieht eine generierte Vorschau auf dem Artikelbild. |
| Sammelbestellungen | Nur eine offene Runde gleichzeitig |
| Abholung | Der Admin gibt Abholtermine mit Datum, Uhrzeit oder Zeitraum und Ort vor. |
| Mindestmengen | Keine |
| Schrift (erster Verein) | Caladea Bold, lokal ausgeliefert |

### 10. Offene Fragen
Derzeit keine. Neue Fragen werden hier während der Umsetzung gesammelt.

## Teil 2: Technik

Aufbau, Regeln und Betrieb für alle, die am Code arbeiten oder einen Shop betreiben.

**Technik:** Python 3.14, Django 6.1, PostgreSQL, Docker

**Konvention:** URLs, Code-Bezeichner (Modelle, Felder, URL-Namen, Query-Parameter, Aktionen) und Dateinamen sind englisch. Die Oberfläche und die E-Mails sind deutsch.

### Aufbau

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

#### Shop, Rollen und Systemverwaltung
- Der Shop läuft unter genau einer Domain (`SHOP_DOMAIN`).
- **Einstellungen** (`shop.models.ShopSettings`, genau ein Datensatz): Name des Shops, Kontakt-E-Mail, Selbstregistrierung an/aus, Datenschutzerklärung und Impressum sowie das Erscheinungsbild (Hauptfarbe, Farbe der Kopfzeile, Vereinslogo mit daraus erzeugtem Favicon, Darstellung hell/dunkel/automatisch). Admins pflegen sie unter *Verwaltung → Einstellungen* (`/manage/settings/`). Der Name erscheint im Seitenkopf und als Absender der E-Mails. In Vorlagen steht er als `shop` bereit.
- **Konten** (`accounts.models.User`) tragen Rolle (Besteller, Admin) und Status (wartet auf Freischaltung, aktiv, abgelehnt, gesperrt). `user.is_member` heißt freigeschaltet, `user.is_shop_admin` freigeschalteter Admin. Djangos `is_active` bleibt der technische Schalter für die Anmeldung überhaupt.
- **Systemverwaltung** (Django-Admin) unter `/admin/`, nur für Konten mit `is_staff`. Sie ist der technische Notzugang (Konten, Fehlversuche, Rohdaten); den Shop verwaltet man unter `/manage/`.
- Uploads liegen unter `media/products/`, `media/size-charts/` und `media/fonts/` und werden über `/media/` ausgeliefert. Ausnahme ist `media/private/` (Importe und Sicherungen des Katalogs): `/media/` liefert den Ordner nie aus. Liefert ein Reverse Proxy `/media/` selbst aus, muss er `private/` ebenfalls sperren.

#### Katalog
- **Merkmale** (Farbe, Größe …) mit Werten werden einmal angelegt und an den Artikeln verwendet. Namen von Lieferanten, Kategorien, Merkmalen und Schriften sind ohne Rücksicht auf Groß-/Kleinschreibung eindeutig.
- Am **Artikel** wählt man die angebotenen Werte mit Aufpreis. Aus allen Kombinationen entstehen automatisch die **Varianten** (`catalog.services.sync_variants`). Varianten lassen sich als nicht lieferbar markieren oder mit festem Preis versehen.
- **Preis** = Grundpreis + Aufpreise der gewählten Werte, oder der feste Preis der Variante.
- **Bilder** können auf Merkmalswerte eingeschränkt werden. Passen eingeschränkte Bilder zur Auswahl, ersetzen sie die allgemeinen. Die Logik steht in `select_images` und gleichlautend in `static/js/product.js`.
- **Bildverarbeitung** (`catalog/images.py`, `catalog/signals.py`): Hochgeladene Artikelbilder und Größentabellen werden nach der EXIF-Ausrichtung gedreht, auf höchstens 2000 px verkleinert und neu gespeichert (JPEG, mit Transparenz PNG), wodurch Metadaten wie der GPS-Ort wegfallen. Für Artikelbilder entstehen WebP-Fassungen mit 480 und 1200 px Breite neben dem Original (`abc.jpg` → `abc.w480.webp`). Der Shop nutzt sie per `srcset`, fehlende Fassungen werden beim ersten Abruf erzeugt.
- **Export und Import** unter *Verwaltung → Katalog → Import/Export* (`catalog/transfer/`): Der Export schreibt den Katalog als ZIP-Datei mit `manifest.json`, `catalog.json` und den Dateien, wählbar nach Bereichen, Kategorien, mit oder ohne Bilder und Kontaktdaten der Lieferanten. Der Import zeigt zuerst eine Vorschau (der Import läuft dafür in einer zurückgerollten Transaktion, ohne Dateien zu schreiben) und übernimmt dann in einer Transaktion, auf Wunsch nach einer Sicherung des aktuellen Katalogs. Betriebsarten: Ergänzen, Zusammenführen und Abgleichen (was im Umfang der Datei fehlt, wird inaktiv bzw. nicht lieferbar); Bestelltes wird nie gelöscht. Datensätze tragen eine `uid`, die über Installationen hinweg gleich bleibt; ersatzweise wird über den Namen zugeordnet. Als zweites Format gibt es die **Preisliste (Excel)**: je Artikel Grundpreis und Artikelnummer, je Variante fester Preis, Lieferbarkeit und Artikelnummer, in einem geschützten Blatt mit mitrechnendem Shoppreis. Bearbeitet und hochgeladen ändert sie nur vorhandene Artikel, ebenfalls erst nach der Vorschau. Drittes Format ist die **Lieferantenliste**: Artikel eines Lieferanten mit Farben, Größen, Bildern und Namensbereich als einfache JSON-Datei (mit Bildern als ZIP), Aufbau in `catalog/transfer/supplier_list.py`. Sie ersetzt den früheren Befehl `import_catalog`. Der Verlauf auf derselben Seite zeigt die letzten übernommenen Importe mit Protokoll und Sicherung. Uploads und Sicherungen liegen unter `media/private/`, ungenutzte Uploads werden nach einem Tag gelöscht, von den Sicherungen bleiben die letzten zehn. Konzept und Ausbaustufen: [Teil 3](#teil-3-import-und-export-des-katalogs).
- **Aufräumen**: Beim Löschen von Bildern, Artikeln (samt Bildern) und Schriften sowie beim Ersetzen einer Datei werden Original und Fassungen gelöscht, erst nach erfolgreichem Abschluss der Transaktion. Für Altlasten: `python manage.py cleanup_media` zeigt verwaiste Dateien in den Upload-Ordnern an, mit `--delete` werden sie gelöscht. Dateien, die jünger als eine Stunde sind, bleiben unberührt.

#### Personalisierung
- **Schriften** (TTF/OTF) lädt ein Admin unter *Verwaltung → Katalog → Schriften* hoch. Für den ersten Verein ist das Caladea Bold, als TTF über Google Fonts erhältlich. Schriften werden vom eigenen Server ausgeliefert, nicht von Google.
- **Personalisierungsfeld am Artikel:** Bezeichnung, Schrift, Schreibweise, maximale Länge, erlaubte Zeichen, Aufpreis, eine oder mehrere Schriftfarben, optional ein Vorschau-Bereich in Prozent des Bildes.
- **Vorschau:** Artikelbilder mit „Vorschaubild für Personalisierung“ zeigen den Namen im markierten Bereich. Bei mehreren Farben markiert man jede passende Ansicht, die Auswahl folgt dann der gewählten Farbe. Ohne Bild erscheint der Name auf neutralem Hintergrund.
- Die Regeln (Normalisierung, erlaubte Zeichen, Schriftgröße) gibt es zweimal: in `catalog/personalization.py` für Server-Vorschau und Prüfung, in `static/js/personalization.js` für die Live-Vorschau. Beide müssen übereinstimmen.
- Die Server-Vorschau (`…/personalization/<id>/preview.png?text=…`) ist für Bestellbestätigungen und Listen gedacht.

#### Sammelbestellung und Warenkorb
- **Sammelbestellung** (`OrderRound`): Entwurf → offen → geschlossen → beim Lieferanten bestellt → geliefert → abgeschlossen. Es ist höchstens eine Runde offen, abgesichert durch einen Datenbank-Constraint. Optional lassen sich die bestellbaren Artikel einschränken.
- Besteller können vormerken und ändern, solange die Runde offen ist und der Zeitraum läuft (`accepting_orders`). Nach dem Bestellschluss ist das automatisch gesperrt, auch wenn der Admin die Runde noch nicht geschlossen hat.
- **Bestellung** (`Order`): Im Entwurf ist sie der Warenkorb (höchstens einer pro Konto und Runde, per Constraint) und zählt nicht. Jedes „Abschicken“ macht daraus eine eigene, verbindliche Bestellung mit Nummer und Bestätigungsmail; danach ist der Warenkorb leer. Ein Konto kann also mehrere Bestellungen pro Runde haben. Jede lässt sich bis zum Bestellschluss auf ihrer Seite ändern oder stornieren.
- **Positionen** halten Artikelname, Variante, Artikelnummer und Preise beim Vormerken fest. Spätere Katalogänderungen wirken sich nicht aus.
- Bereits bestellte Varianten werden beim Ändern der Merkmale nicht gelöscht, sondern als nicht lieferbar markiert. Bestellte Artikel lassen sich nicht löschen.
- Anmeldung ist nur mit bestätigter E-Mail und freigeschaltetem Konto möglich. Wird ein Konto gesperrt, endet eine laufende Sitzung bei der nächsten Anfrage.

#### Auswertungen und Ausgabe
- **Auswertungen** (`backoffice/reports.py`): Lieferantenliste (Mengen je Lieferant, Artikelnummer und Variante), Personalisierungsliste (im PDF mit Vorschaubild) und Packliste pro Person (alle ihre Bestellungen zusammen, mit Bestellnummer je Position), jeweils als PDF, Excel und CSV (Semikolon, UTF-8 mit BOM). Sie enthalten nur abgeschickte Bestellungen. Jede Liste wird einmal als `Report` aufgebaut und dann in das gewünschte Format geschrieben.
- **Abholtermine** (`PickupSlot`): Datum, Uhrzeit von–bis, Ort und Hinweis, gepflegt im Formular der Sammelbestellung. „Abholtermine verschicken“ schickt jeder Person, die noch nicht abgeholt hat, eine E-Mail mit Terminen, allen ihren Bestellungen und dem zu zahlenden Gesamtbetrag.
- **Ausgabe** (`/manage/rounds/<id>/handout/`): Ansicht fürs Handy mit einer Karte pro Person (alle ihre Bestellungen, `orders.services.Customer`), Suche (Name, E-Mail, Bestellnummer), Kassenübersicht und dem Knopf „Bezahlt & abgeholt“, der für alle Bestellungen der Person gilt. In der Bestellansicht lassen sich einzelne Bestellungen getrennt verbuchen. Beim Bezahlen wird der aktuelle Betrag festgehalten. Ändert sich die Summe danach, zeigt die Ausgabe die Differenz zum Kassieren oder Erstatten.
- **Korrekturen durch Admins**: Menge, Preise und Personalisierungstexte einer Position ändern (Texte werden wie im Shop geprüft), Positionen entfernen, vergessene Warenkörbe als abgeschickt übernehmen, Bestellungen stornieren. Optional bekommt der Besteller eine E-Mail. Alles landet im Protokoll der Bestellung (`OrderLog`). Nach „abgeschlossen“ sind keine Korrekturen mehr möglich.

#### Registrierung und Freischaltung
1. `/account/register/` legt das Konto und einen wartenden Zugang an und schickt einen Bestätigungslink (3 Tage gültig).
2. Nach der Bestätigung werden die Admins per Mail informiert. Gibt es noch keinen Admin, geht die Mail an die Kontakt-E-Mail aus den Einstellungen.
3. Unter `/manage/members/` schalten Admins den Zugang frei oder lehnen ihn ab. Der Nutzer wird jeweils per Mail informiert.

Einladungscodes (`/manage/members/invites/`): Wer bei der Registrierung einen gültigen Code angibt, bekommt sofort einen aktiven Zugang; nach der E-Mail-Bestätigung geht keine Freischaltungs-Bitte an die Admins. Codes sind mehrfach nutzbar, optional bis zu einem Datum gültig (einschließlich) und lassen sich deaktivieren. Groß-/Kleinschreibung und Leerzeichen spielen keine Rolle. Der Link `/account/register/?code=…` füllt das Feld vor. Ist die Selbstregistrierung aus, geht die Registrierung nur mit gültigem Code. Benutzte Codes lassen sich nicht löschen, nur deaktivieren.

Der erste Admin entsteht auf der Einrichtungsseite `/setup/`. Solange es kein aktives Admin-Konto gibt, leiten Startseite, Anmeldung und Registrierung dorthin um. Wer die Seite nutzen will, braucht den Einrichtungscode. Den schreibt der Container beim Start ins Log (`docker compose logs web`), ohne Docker zeigt ihn `python manage.py setup_code`. Der Code wird aus `DJANGO_SECRET_KEY` abgeleitet, steht also nirgends gespeichert, und Fehlversuche sind auf 10 pro Stunde und IP begrenzt. So kann niemand, der die frisch gestartete Seite zufällig vor dem Betreiber findet, sich zum Admin machen. Das neue Konto ist bestätigt, freigeschaltet, Admin und zugleich Superuser für die Systemverwaltung. Gibt es die E-Mail-Adresse schon, wird dieses Konto hochgestuft. Sobald ein Admin existiert, ist die Seite gesperrt. `createsuperuser` funktioniert weiterhin: Superuser sind bestätigt, freigeschaltet und haben die Rolle Admin. Weitere Admins ernennt man unter *Verwaltung → Zugänge* („Zum Admin machen“). In der Systemverwaltung angelegte Konten gelten als bestätigt und freigeschaltet.

Kommt die Bestätigungsmail nicht an, helfen Admins unter *Verwaltung → Zugänge*: „Link erneut senden“ (höchstens 3 Mails pro Stunde und Adresse) oder „E-Mail als bestätigt markieren“. Die Bestätigung von Hand wirkt wie der Klick auf den Link, schickt aber keine Freischaltungs-Bitte an die Admins. Bei abgelehnten und gesperrten Zugängen gibt es beide Aktionen nicht.

Ohne `EMAIL_HOST` werden Mails nur in die Konsole bzw. ins Container-Log geschrieben. Dort findet man in der Entwicklung die Bestätigungslinks.

#### Eigenes Profil
Unter `/account/profile/` (Name oben rechts in der Kopfzeile) ändern Mitglieder selbst:
- **Name** (Vor- und Nachname, beide Pflicht).
- **E-Mail-Adresse:** mit aktuellem Passwort. Ein Bestätigungslink (3 Tage gültig) geht an die neue Adresse, erst danach gilt sie. Die alte Adresse bekommt einen Hinweis. Adressen, die schon ein anderes Konto nutzt, werden abgelehnt.
- **Passwort:** mit aktuellem Passwort, die Anmeldung bleibt bestehen, per Mail kommt ein Hinweis.

Falsche Passwörter auf der Profilseite zählen wie fehlgeschlagene Anmeldungen.

#### Schutz gegen Passwort-Ausprobieren und Mail-Spam
- `accounts/throttle.py` zählt Versuche in der Datenbank (`ThrottleEvent`), damit alle Worker denselben Stand sehen.
- Anmeldung (Shop und Systemverwaltung): Sperre nach 5 Fehlversuchen für Konto und IP in 15 Minuten, nach 20 für ein Konto von beliebigen IPs pro Stunde und nach 30 von einer IP in 15 Minuten. Während der Sperre wird auch das richtige Passwort abgelehnt. Unbekannte E-Mail-Adressen werden genauso behandelt, damit sich nicht prüfen lässt, welche Konten es gibt. Eine erfolgreiche Anmeldung setzt den Zähler für Konto und IP zurück.
- Passwort-Reset, erneuter Bestätigungslink und „bereits registriert“-Hinweis: höchstens 3 Mails pro Adresse und 10 pro IP und Stunde. Die Antwortseite ist dieselbe, es wird nur keine Mail mehr verschickt. Registrierungen: höchstens 10 pro IP und Stunde. Falsche Einladungscodes: höchstens 10 pro IP und Stunde, danach wird jeder Code abgelehnt.
- Hinter einem Reverse-Proxy muss `SHOP_TRUSTED_PROXIES` gesetzt sein, sonst sehen alle Besucher wie die IP des Proxys aus. IPv6-Adressen werden als /64-Netz gezählt.
- Sperre aufheben: in der Systemverwaltung unter „Fehlversuche (Sperren)“ die Einträge zur E-Mail löschen. Einträge älter als ein Tag werden automatisch entfernt.

#### Oberfläche und Pictogramme

- Mobil zuerst: Auf schmalen Bildschirmen stehen die Menüpunkte hinter einem Menü-Knopf (`static/js/menu.js`), breite Tabellen scrollen seitlich.
- Pictogramme stammen aus [Material Design Icons](https://pictogrammers.com/library/mdi/) (Apache 2.0, siehe `ui/LICENSE-MDI.txt`). In Vorlagen: `{% icon "cart-outline" %}`, ohne `{% load %}`. Nur Icons mit Beschriftung daneben sind dekorativ; ein alleinstehendes Icon braucht `label="…"`.
- Die SVG-Pfade liegen in `ui/icons.py`. Weitere Icons übernimmt `python scripts/add_icons.py <Pfad zu @mdi/svg/svg> <name> …` (Namen wie auf der Pictogrammers-Seite). Ein unbekannter Name führt zu einem Fehler statt zu einem leeren Platz.


### Betrieb mit Docker

Teamkluft läuft als zwei Container: `web` (Django mit Gunicorn) und `db` (PostgreSQL 17). Uploads liegen im Volume `media`, die Datenbank im Volume `db-data`. Beim Start laufen die Migrationen automatisch.

Das Image `andrewagner86/teamkluft` liegt fertig auf Docker Hub, für `linux/amd64` und `linux/arm64`. Für den Betrieb braucht man den Quellcode nicht: Jedes [Release](https://github.com/andrewagner86/teamkluft/releases) hat als Anhänge eine `docker-compose.yml` und die Vorlagen `env.example` und `env.demo`. Unter Windows in PowerShell `curl.exe` statt `curl` schreiben.

#### Zum Ausprobieren

`env.demo` ist fertig eingestellt für http://localhost:8000/, ohne Reverse Proxy und mit `DJANGO_DEBUG=1`:

```sh
mkdir teamkluft && cd teamkluft
curl -LO https://github.com/andrewagner86/teamkluft/releases/latest/download/docker-compose.yml
curl -L -o .env https://github.com/andrewagner86/teamkluft/releases/latest/download/env.demo
docker compose up -d
docker compose exec web python manage.py seed_demo
```

`seed_demo` macht daraus den „TSV Musterstadt“: fünf Artikel mit gezeichneten Platzhalterbildern, Namensdruck auf Trainingsjacke und Funktionsshirt, eine offene und eine gelieferte Sammelbestellung (für Auswertungen und Ausgabe). Dazu kommen Testkonten (`verein@`, `anna@`, `ben@`, `clara@`, `david@`, `system@demo.example`, Passwort `Demo-Passwort-1`), der Einladungscode `TSV-WILLKOMMEN` (60 Tage gültig) und ein abgelaufener Code. Der Befehl läuft nur mit `DJANGO_DEBUG=1`. Ohne `--reset` bricht er ab, wenn es schon Katalog- oder Bestelldaten gibt; mit `--reset` löscht er alle Shop-Daten und Demo-Konten und legt sie frisch an. Die Platzhalterschrift kennt keine Umlaute, für echte Namen die richtige Schrift hochladen. E-Mails stehen im Log: `docker compose logs -f web`.

Aufräumen samt Daten: `docker compose down -v`. Für den echten Betrieb nie `env.demo` verwenden: Debug-Modus, bekanntes Passwort, kein HTTPS.

#### Im Verein

```sh
mkdir teamkluft && cd teamkluft
curl -LO https://github.com/andrewagner86/teamkluft/releases/latest/download/docker-compose.yml
curl -L -o .env https://github.com/andrewagner86/teamkluft/releases/latest/download/env.example
# in .env: SHOP_DOMAIN, DJANGO_SECRET_KEY, POSTGRES_PASSWORD setzen
docker compose up -d
docker compose logs web    # zeigt den Einrichtungscode
```

Dann `https://<SHOP_DOMAIN>/setup/` öffnen, den Einrichtungscode aus dem Log eingeben und Vereinsname sowie das eigene Admin-Konto anlegen (siehe [Registrierung und Freischaltung](#registrierung-und-freischaltung)). Danach unter *Verwaltung → Einstellungen* Kontakt-E-Mail, Logo, Datenschutzerklärung und Impressum eintragen. Die Systemverwaltung liegt unter `/admin/`.

Davor gehört ein Reverse Proxy (z. B. Traefik oder Caddy), der
- für `SHOP_DOMAIN` ein Zertifikat hat (z. B. Let's Encrypt),
- auf Port `SHOP_PORT` weiterleitet und dabei den Host-Header unverändert lässt,
- `X-Forwarded-Proto: https` setzt,
- große Uploads durchlässt: Katalog-Importe dürfen bis 500 MB groß sein (`CATALOG_IMPORT_MAX_BYTES`),
- `/media/private/` sperrt, falls er `/media/` selbst ausliefert.

`SHOP_TRUSTED_PROXIES` in der `.env` gibt an, wie viele Proxys davor stehen (meist 1).

**Weiterer Verein:** eigenes Verzeichnis mit eigener `.env` (andere `SHOP_DOMAIN`, `SHOP_PORT` und eigenes Passwort) und eigenem Compose-Projekt, z. B. `docker compose -p tsv-neustadt up -d`. Datenbank, Uploads und Konten sind so vollständig getrennt.

**Update:** `docker compose pull && docker compose up -d`. Die Migrationen laufen beim Start. Vorher die Hinweise im [Release](https://github.com/andrewagner86/teamkluft/releases) lesen und ein Backup machen.

**Versionen:** `TEAMKLUFT_TAG` in der `.env` legt fest, welches Image `docker compose pull` holt:

| `TEAMKLUFT_TAG` | Image |
|---|---|
| `latest` (Standard) | neuestes Release |
| `0.3` oder ab 1.0 z. B. `1` | neuestes Release dieser Reihe |
| `0.3.1` | genau diese Version, ändert sich nie |
| `edge` | aktueller Stand von `main`, nur zum Testen |

Bis 1.0.0 sind alle Releases Vorabversionen: Ein Update kann eine Neuinstallation erfordern, das steht dann im Release. Wer nicht überrascht werden will, legt sich mit `TEAMKLUFT_TAG` auf eine Version fest. Ab 1.0.0 lassen sich Updates innerhalb einer Hauptversion ohne Weiteres einspielen. Welche Version läuft, steht unten in der Verwaltung.

**Backup:** Datenbank (`docker compose exec db pg_dump -U teamkluft teamkluft`) und Volume `media`.

**Aus dem Quellcode bauen:** Im geklonten Repository baut `docker compose up -d --build` das Image selbst, statt es zu ziehen (z. B. mit `cp .env.demo .env`). Die Verwaltung zeigt dann die Version `dev`.

**Tests im Container** (gegen PostgreSQL, im geklonten Repository): Das Image enthält keine Tests, `tests/` wird dafür eingehängt. Der Testlauf legt eine eigene Testdatenbank an; die Daten des Shops bleiben unberührt.

```sh
docker compose run --rm --entrypoint python -e DJANGO_DEBUG=1 -v "$PWD/tests:/app/tests:ro" web manage.py test
```

### Entwicklung ohne Docker

Für die Arbeit am Code geht es schneller ohne Container, mit SQLite und Python 3.14. Unter Windows (PowerShell):

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
$env:DJANGO_DEBUG = "1"
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py seed_demo        # oder setup_code für einen leeren Shop (Code für /setup/)
.\.venv\Scripts\python manage.py runserver
```

Unter Linux und macOS heißt der Ordner `.venv/bin/`, die Variable setzt man mit `export DJANGO_DEBUG=1`. Der Shop läuft dann unter http://localhost:8000/, Mails erscheinen in der Konsole.

Tests liegen in `tests/` (je App ein Unterordner) und gehören nicht ins Docker-Image:

```powershell
$env:DJANGO_DEBUG = "1"; .\.venv\Scripts\python manage.py test
```

### Releases und Docker-Image

Der Workflow `.github/workflows/docker.yml` testet, baut und veröffentlicht:

| Ereignis | Was passiert | Tags auf Docker Hub |
|---|---|---|
| Pull Request (z. B. von Dependabot) | Tests, Build für beide Plattformen, Rauchtest | – |
| Push auf `main` | dazu veröffentlichen | `edge`, `sha-<commit>` |
| Tag `v0.3.0` | dazu Docker-Hub-Beschreibung und GitHub-Release | `0.3.0`, `0.3`, `latest` (ab 1.0 auch `1`) |
| Tag `v0.3.0-rc.1` | wie oben, Release als Vorabversion | nur `0.3.0-rc.1` |

Ablauf:

1. **Tests** mit Python 3.14 und PostgreSQL 17, dazu `check` und `makemigrations --check`. Bei einem Tag wird außerdem geprüft, dass er auf einem Commit von `main` liegt.
2. **Bauen** je Plattform auf eigener Hardware (amd64 und arm64, ohne Emulation). Ein Rauchtest startet das Image mit PostgreSQL und prüft Health-Check, Einrichtungscode im Log und Versionsnummer. Das Image wird nur unter seiner Prüfsumme hochgeladen, mit Herkunftsnachweis (Provenance) und SBOM.
3. **Veröffentlichen** setzt die Tags erst, wenn beide Plattformen fertig sind. Ein halbfertiges Release landet so nie auf `latest`.
4. **Release** (nur bei Tags): Beschreibung auf Docker Hub aus `docker/DOCKERHUB.md`, GitHub-Release mit den Commit-Betreffs seit dem letzten Tag und den Anhängen `docker-compose.yml` (ohne `build:`), `env.example` und `env.demo`.

Ein Release erstellen:

```sh
git tag -a v0.3.0 -m "Teamkluft 0.3.0"
git push origin v0.3.0
```

Die Versionsnummer folgt [Semantic Versioning](https://semver.org/lang/de/): Fehlerbehebungen erhöhen die letzte Stelle, neue Funktionen die mittlere, inkompatible Änderungen die erste. Die Commit-Betreffs bilden die Änderungsliste, deshalb sollten sie für Vereine verständlich sein. Den Text des Releases kann man danach auf GitHub noch ergänzen, etwa um Hinweise zum Update.

**Migrationen:** Bis 1.0.0 dürfen Migrationen noch zu einer `0001_initial` je App zusammengefasst werden; ein solches Release braucht den Hinweis auf eine Neuinstallation. Ab 1.0.0 kommen nur noch neue Migrationen hinzu, bestehende werden nie mehr geändert.

**Einmalig einzurichten:** auf Docker Hub das Repository `andrewagner86/teamkluft` und ein Personal Access Token mit „Read, Write, Delete“ („Delete“ braucht das Aktualisieren der Beschreibung). In GitHub unter *Settings → Secrets and variables → Actions* die Variable `DOCKERHUB_USERNAME` und das Secret `DOCKERHUB_TOKEN`. Empfohlen: ein Ruleset für Tags `v*`, das Verschieben und Löschen verbietet. Solange `DOCKERHUB_USERNAME` fehlt, wird auf `main` nur getestet und gebaut; ein Release-Tag schlägt dann mit einem Hinweis fehl.

Dependabot (`.github/dependabot.yml`) schlägt wöchentlich Updates für die Actions und die Python-Pakete vor. Python selbst (Basis-Image und CI) wird von Hand angehoben.

### Lizenzen

Teamkluft steht unter der [AGPL-3.0](../LICENSE). Mitgelieferte Bestandteile Dritter behalten ihre eigene Lizenz:

- Schriften unter `static/fonts/` (Montserrat, Nunito, Open Sans, Source Sans 3): SIL Open Font License 1.1, je Schrift `OFL.txt`.
- Icons aus Material Design Icons in `ui/icons.py`: Apache License 2.0, siehe `ui/LICENSE-MDI.txt`.

## Teil 3: Import und Export des Katalogs

Stand: 24.12.2026 · Status: abgestimmt

### 1. Ziel

Der Katalog ist der wertvollste Teil einer Installation. Darin stecken viele Stunden Arbeit: Artikel, Varianten, Preise, Fotos, Designs, Motive, Farben und Schriften. Diese Arbeit soll sich sichern, übertragen und in Ruhe bearbeiten lassen. Dabei soll nichts verloren gehen und nichts unbemerkt überschrieben werden.

Anwendungsfälle:

1. **Sichern und Wiederherstellen.** Der Katalog wird gesichert, unabhängig vom kompletten Datenbank-Backup. Bei einem Fehler, etwa nach versehentlich gelöschten Artikeln, lässt sich der Katalog gezielt zurückholen. Bestellungen und Konten bleiben dabei unberührt.
2. **Übertragen zwischen Installationen.** Ein Testshop gibt seinen Katalog an den Livebetrieb weiter. Ein zweiter Verein startet mit dem Katalog eines anderen als Vorlage, denn jede Installation ist genau ein Shop.
3. **Teilen von Bausteinen.** Nur Schriften, Farben, Motive oder einzelne Artikel werden weitergegeben.
4. **Massenbearbeitung in einer Tabelle.** Preise, Lieferbarkeit und Artikelnummern werden vor einer Sammelbestellung in Excel angepasst und wieder eingespielt.

Nicht Teil dieses Konzepts: Bestellungen, Sammelbestellungen, Konten, Einladungscodes und Shop-Einstellungen wie Erscheinungsbild oder Rechtstexte. Das Erscheinungsbild gehört zum Verein, nicht zum Katalog, und wandert auch nicht optional mit. Für diese Daten bleibt das komplette Backup aus Datenbank-Dump und Medien-Volume zuständig.

### 2. Was zum Katalog gehört

| Bereich | Inhalt | Dateien |
|---|---|---|
| Stammdaten | Kategorien, Hersteller, Lieferanten (auch Versender), Merkmalsvorlagen | – |
| Veredelung | Veredelungen mit Effekt, Farbpalette mit Ausprägungen je Veredelung (CMYK, Code beim Veredler) | – |
| Schriften | Name, Schriftdatei | TTF/OTF |
| Motive | Name, „Hintergrund entfernen“ | Originaldatei und aufbereitetes PNG |
| Artikel | Grunddaten, Preise, Lieferant/Versender, aktiv, Reihenfolge, Größentabelle | Größentabelle |
| je Artikel | Merkmale und Werte mit Aufpreisen, Varianten (lieferbar, Artikelnummer, fester Preis), Veredelungen mit Aufpreisen, Personalisierungsfelder | – |
| Bilder | Reihenfolge, Bildbeschreibung, „gilt nur für“ | Foto (Original) |
| Designs | je Bild: Vorlage und Ebenen (Motiv, Text, Schrift, Farbe, Eckpunkte, Personalisierung) | Vorlage |

**Abgeleitete Daten werden nicht exportiert.** Das Ziel erzeugt sie beim Import neu:

- die WebP-Fassungen der Bilder,
- die gerenderten Artikelbilder mit Design (`designer.services.regenerate_product`),
- die Bilder je weiterer Veredelung (FinishingImage),
- die Schlüssel der Varianten, die auf Datenbank-IDs beruhen.

Die Exportdatei bleibt damit klein, und Darstellungsfehler im Quellshop wandern nicht mit.

### 3. Dateiformat

Ein Export ist **eine ZIP-Datei**, z. B. `teamkluft-katalog-2026-12-24.zip`:

```
manifest.json      Format, Version, Erstellt am, Quelle, Inhalt, Prüfsummen
catalog.json       alle Daten, Verweise nur über Schlüssel (siehe 4)
files/ab/ab12…ef.jpg   Dateien, benannt nach SHA-256 des Inhalts
```

- **Dateien nach Inhalt benannt.** Gleiche Dateien liegen nur einmal im Archiv, z. B. ein Motiv in vielen Designs. Die Prüfsumme erkennt beim Import beschädigte Dateien.
- **Lesbares JSON**, deterministisch sortiert und eingerückt. Zwei Exporte desselben Stands sind byte-gleich, so lassen sich Exporte mit `diff` vergleichen und versionieren.
- **Formatversion** im Manifest (`"format": "teamkluft-katalog", "version": 1`). Der Import lehnt unbekannte, neuere Versionen mit einer klaren Meldung ab.
- **Werte wie in der Oberfläche:** Preise als Zeichenkette mit Punkt (`"36.00"`), Auswahlfelder mit ihrem internen Wert (`"embroidery"`), Verweise über die `uid`, mit dem Namen daneben zum Lesen (siehe 4).

Ausschnitt aus `catalog.json`:

```json
{
  "categories": [{"uid": "3b7e…", "name": "Hoodies", "sort_order": 1}],
  "finishings": [{"uid": "a91d…", "name": "Stick", "effect": "embroidery", "sort_order": 2}],
  "colors": [{"uid": "c40f…", "name": "Vereinsrot", "hex": "#c8102e",
              "shades": [{"finishing": "a91d…", "finishing_name": "Stick",
                          "cmyk": "0/100/80/5", "code": "Garn 1147"}]}],
  "fonts": [{"uid": "5e22…", "name": "Vereinsschrift", "file": "files/3f/3f9a….ttf"}],
  "motifs": [{"uid": "d8c1…", "name": "Wappen", "source": "files/…/….pdf", "image": "files/…/….png",
              "remove_background": false}],
  "products": [{
    "uid": "6f1c…", "name": "College Hoodie",
    "category": "3b7e…", "category_name": "Hoodies",
    "manufacturer": "…", "manufacturer_name": "Beispielmarke",
    "supplier": "…", "supplier_name": "Textildruck Beispiel",
    "supplier_sku": "HO-100", "base_price": "36.00",
    "attributes": [{"name": "Farbe", "values": [{"value": "Rot", "surcharge": "0.00"}]},
                   {"name": "Größe", "values": [{"value": "XXL", "surcharge": "2.00"}]}],
    "variants": [{"values": {"Farbe": "Rot", "Größe": "XXL"}, "is_available": true,
                  "supplier_sku": "HO-100-RD-XXL", "price_override": null}],
    "finishings": [{"finishing": "a91d…", "finishing_name": "Stick",
                    "surcharge": "4.00", "personalization_surcharge": "0.00"}],
    "personalization_fields": [{"uid": "77ab…", "label": "Name auf dem Rücken", "max_length": 15, "…": "…"}],
    "images": [{"uid": "e2f0…", "file": "files/…/….jpg", "alt_text": "", "restrict_to": [{"attribute": "Farbe", "value": "Rot"}],
                "design": {"layers": [
                  {"kind": "motif", "motif": "d8c1…", "motif_name": "Wappen",
                   "corners": [[0.4, 0.2], [0.6, 0.2], [0.6, 0.3], [0.4, 0.3]]},
                  {"kind": "text", "personalization": "77ab…", "font": "5e22…",
                   "palette_color": "c40f…", "corners": "…"}]}}]
  }]
}
```

### 4. Wiedererkennen: Was ist „derselbe“ Datensatz?

Der Import muss erkennen, ob ein Datensatz neu ist oder einen vorhandenen aktualisiert. Datenbank-IDs taugen dafür nicht, sie unterscheiden sich in jeder Installation. Deshalb bekommt **jeder eigenständige Datensatz ein Feld `uid`** (UUID, eindeutig, nicht bearbeitbar):

| Datensatz | Schlüssel |
|---|---|
| Kategorie, Hersteller, Lieferant, Veredelung, Farbe, Schrift, Motiv, Merkmalsvorlage | `uid`, ersatzweise Name (siehe unten) |
| Artikel | `uid`, ersatzweise Lieferant + Artikelnummer |
| Personalisierungsfeld, Artikelbild | `uid` |
| Merkmal, Merkmalswert | Name im Artikel bzw. Wert im Merkmal |
| Variante | Menge ihrer Merkmalswerte (`{"Farbe": "Rot", "Größe": "XXL"}`) |
| Veredelung des Artikels, Farbausprägung | Artikel + Veredelung bzw. Farbe + Veredelung |
| Design | gehört zum Bild |

**Modelländerung:** Elf Modelle bekommen ein Feld `uid`:

- `Category`, `Manufacturer`, `Supplier`, `Finishing`, `Color`, `Font`, `AttributeTemplate`,
- `designer.Motif`,
- `Product`, `ProductImage`, `PersonalizationField`.

Bestehende Datensätze bekommen beim Anpassen der Datenbanken eine UUID, ohne zusätzliche Migrationsschritte. Verweise in `catalog.json` laufen über die `uid`, z. B. `"category": "3b7e…"`. Damit die Datei lesbar bleibt, steht der Name als Kommentarfeld daneben (`"category_name": "Hoodies"`); der Import ignoriert es.

**Zuordnung beim Import:**

1. **`uid` gefunden:** derselbe Datensatz. Hat er im Quellshop einen anderen Namen, wird er im Ziel **umbenannt**. Ist der neue Name im Ziel schon an einen anderen Datensatz vergeben, meldet die Vorschau einen Fehler, und der Import wird nicht übernommen.
2. **`uid` unbekannt, aber Name vorhanden** (ohne Groß-/Kleinschreibung): Beide Shops haben z. B. unabhängig voneinander „Hoodies“ angelegt. Der Datensatz wird über den Namen zugeordnet und behält seine `uid` im Ziel. Die Vorschau weist darauf hin („über Namen zugeordnet“).
3. **Weder `uid` noch Name bekannt:** neu anlegen, mit der `uid` aus der Datei.

Fehlt die `uid` in einer von Hand erstellten Datei, gelten Schritte 2 und 3. Verweise dürfen dann auch einfach den Namen enthalten (`"category": "Hoodies"`). Der Import erkennt eine UUID an ihrer Form.

### 5. Import

#### 5.1 Ablauf: erst prüfen, dann übernehmen

1. **Hochladen.** Der Admin lädt die Datei im Backoffice hoch und wählt die Betriebsart (5.2). Die Bereiche (5.3) wählt er in der Vorschau, denn erst dort ist bekannt, was die Datei enthält.
2. **Prüfen.** Das System liest die Datei vollständig, prüft sie (5.5) und spielt den Import zur Probe durch: in einer Transaktion, die zurückgerollt wird, ohne Dateien zu schreiben.
3. **Vorschau.** Je Bereich zeigt die Vorschau, wie viele Datensätze neu, geändert, unverändert oder übersprungen sind. Geänderte Artikel lassen sich aufklappen und zeigen ihre Änderungen (z. B. „Grundpreis 34,00 → 36,00“, „+2 Bilder“, „Größe 5XL neu“). Fehler blockieren den Import, Warnungen nicht:
   - Preisänderung bei einem Artikel einer offenen Sammelbestellung,
   - Name im Ziel nur ähnlich (z. B. „T-Shirt“ und „T-Shirts“),
   - Schrift ohne ein Zeichen, das ein Personalisierungsfeld erlaubt.
4. **Übernehmen.** Auf Wunsch (Standard: an) sichert das System vorher den aktuellen Katalog als Export (siehe 7.3). Der Import läuft in einer Transaktion. Dateien landen erst nach dem Commit an ihrem Platz (`transaction.on_commit`). Bei einem Fehler bleibt der alte Stand vollständig erhalten, und es entstehen keine verwaisten Dateien.
5. **Nacharbeiten.** Designbilder und WebP-Fassungen werden neu erzeugt. Ein Protokoll fasst das Ergebnis zusammen und lässt sich herunterladen.

Die hochgeladene Datei liegt zwischen Prüfen und Übernehmen im Ordner `private/catalog-imports/` und wird danach gelöscht, spätestens nach einem Tag (über `cleanup_media`).

**Private Dateien:** Das Docker-Volume umfasst nur das Medienverzeichnis, und die Medien-Ansicht (`shop.views.media`) liefert bisher alles darin öffentlich aus. Hochgeladene Importe und Sicherungen enthalten aber ganze Kataloge, unter Umständen mit Kontaktdaten. Sie liegen deshalb unter `private/`, und die Medien-Ansicht antwortet für diesen Ordner mit 404. Heruntergeladen werden sie nur über eine Backoffice-Ansicht mit `admin_required`. Teil 2 ([Betrieb mit Docker](#betrieb-mit-docker)) weist darauf hin, dass ein Reverse Proxy, der `/media/` selbst ausliefert, `private/` ebenfalls sperren muss.

#### 5.2 Betriebsarten

| Betriebsart | Neue Datensätze | Vorhandene | Im Ziel, aber nicht in der Datei |
|---|---|---|---|
| **Ergänzen** | anlegen | unverändert lassen | bleiben |
| **Zusammenführen** (Standard) | anlegen | aktualisieren | bleiben |
| **Abgleichen** | anlegen | aktualisieren | Artikel werden **inaktiv** gesetzt, Varianten **nicht lieferbar** |

Bewusst **gibt es kein „Ersetzen“ mit Löschen.** Bestellungen verweisen fest auf Artikel und Varianten (`PROTECT`), und Sammelbestellungen führen Artikellisten. Gelöscht wird nur, was nie bestellt wurde und nicht mehr in der Datei steht. Das gilt für Bilder, Merkmalswerte ohne Varianten mit Bestellungen und Personalisierungsfelder ohne Bestellungen. Alles andere wird nur deaktiviert. Ein leerer Shop ist der Sonderfall, in dem „Zusammenführen“ einem vollständigen Wiederherstellen entspricht.

**Umfang beim Abgleichen** (umgesetzt): Inaktiv werden nur Artikel, die die Datei abdeckt. Bei einem Export aus bestimmten Kategorien sind das die Artikel dieser Kategorien (dazu die ohne Kategorie, wenn sie im Export gewählt waren), bei einer Lieferantenliste die Artikel dieses Lieferanten, sonst alle. Stammdaten werden beim Abgleichen nie deaktiviert. Varianten, die die Datei bei einem Artikel nicht nennt, werden nicht lieferbar.

Innerhalb eines aktualisierten Artikels gilt die Datei als Wahrheit. Merkmale, Werte, Varianten, Veredelungen, Bilder und Designs werden so angepasst, dass der Artikel danach der Datei entspricht. Die Grenze zieht das Löschen-Verbot oben.

#### 5.3 Bereiche wählbar

Beim Export und beim Import lässt sich wählen, was dazugehört: Stammdaten, Veredelungen und Farben, Schriften, Motive, Artikel (alle oder aus bestimmten Kategorien), Bilder und Designs.

Abhängigkeiten zieht das System automatisch mit. Ein Artikel bringt seinen Lieferanten, seine Kategorie, seine Veredelungen und die Motive, Schriften und Farben seiner Designs mit. Sie werden aber nur angelegt, wenn es sie im Ziel noch nicht gibt. Ein Export ohne Bilder ist z. B. ein schneller Preis- und Datenstand.

#### 5.4 Vertrauliches beim Export

Lieferanten enthalten Interna des Vereins: Ansprechpartner, E-Mail, Telefon und Kundennummer. Sie werden **standardmäßig nicht exportiert**. Für eine vollständige Sicherung setzt man die Option **„Kontaktdaten der Lieferanten mitnehmen“**. Das Manifest vermerkt, ob sie enthalten sind. Fehlen sie, bleiben die Kontaktdaten im Ziel unverändert, statt sie zu leeren.

Schriften und Vereinslogos können Lizenzen oder Rechten Dritter unterliegen. Der Exportdialog weist darauf hin, wenn sie enthalten sind.

#### 5.5 Prüfungen und Sicherheit

Der Import verarbeitet Dateien von außen und ist auf Admins beschränkt (`admin_required`, wie das übrige Backoffice). Trotzdem gilt:

- **ZIP:** Grenzen für Gesamtgröße (Vorschlag 500 MB entpackt, einstellbar), Dateizahl und Kompressionsverhältnis (gegen ZIP-Bomben). Pfade nur unter `files/`, ohne `..` und absolute Pfade (gegen Zip-Slip). Nichts wird ins Medienverzeichnis entpackt, bevor die Prüfung durch ist.
- **Inhalt:** JSON gegen das Formatschema prüfen, danach jeden Datensatz mit den normalen Modellprüfungen (`full_clean`, z. B. Hex-Farben, Preise ≥ 0, eindeutige Namen). Fehlermeldungen nennen Artikel und Feld.
- **Dateien:** Prüfsumme gegen Manifest. Bilder mit Pillow öffnen und auf die erlaubten Formate und Größen prüfen, wie beim Hochladen. Schriften mit Pillow laden.
- **Motive:** Das aufbereitete PNG wird übernommen, die Originaldatei (EPS, PDF, SVG, DXF) nur abgelegt. Beim Import läuft **keine** Umwandlung über Ghostscript oder andere Werkzeuge, die fremde Dateien interpretieren. Neu aufbereitet wird erst, wenn ein Admin das Motiv bewusst bearbeitet.
- **Größenlimit** auch im Reverse Proxy beachten (steht unter [Betrieb mit Docker](#betrieb-mit-docker)).

### 6. Tabelle für Preise und Lieferbarkeit

Für die Massenbearbeitung ist das ZIP unpraktisch. Dafür gibt es eine **Excel-Datei** (`openpyxl` ist schon vorhanden) mit genau den Spalten, die sich typischerweise ändern:

| uid | Artikel | Variante | Grundpreis | fester Preis | lieferbar | Artikelnummer |
|---|---|---|---|---|---|---|
| 6f1c… | College Hoodie | (Artikel) | 36,00 | | | HO-100 |
| 6f1c… | College Hoodie | Rot / XXL | | 38,00 | ja | HO-100-RD-XXL |

- Je Artikel eine Zeile, darunter je Variante eine. Name und Variante dienen nur der Orientierung. Gesperrte Spalten und eine Dropdown-Liste für „lieferbar“ verhindern Tippfehler.
- Der Import übernimmt nur diese Spalten und nur bei vorhandener `uid`. Er legt nie etwas an und löscht nie etwas. Auch er zeigt erst eine Vorschau der Änderungen.
- Optional später weitere Blätter: Aufpreise der Merkmalswerte und der Veredelungen.

Umgesetzt (`catalog/transfer/spreadsheet.py`):

- Blatt „Preise“ mit Artikelzeilen (fett) und Variantenzeilen, dazu ein Blatt „Hinweise“. Die Spalten `uid` und Varianten-Kennung (die Merkmalswerte als JSON) sind ausgeblendet. Die Varianten werden über ihre Merkmalswerte zugeordnet, Groß- und Kleinschreibung zählt nicht.
- Das Blatt ist geschützt; nur die bearbeitbaren Zellen sind frei. Filtern und Spaltenbreiten bleiben erlaubt. Eine schreibgeschützte Spalte „Preis im Shop“ rechnet per Formel wie der Shop: fester Preis oder Grundpreis plus Aufpreise, dazu die Gebühr für angelieferte Artikel. Der Aufpreis der Veredelung zählt nicht mit.
- Die Datei trägt ihr Format in den Dokumenteigenschaften (Stichwort `teamkluft-preisliste`, Version 1, Shopname). Geänderte Spaltenköpfe werden abgelehnt. Preise dürfen Zahlen oder Text wie „38,50“ sein; „lieferbar“ versteht ja/nein.
- Unbekannte Artikel und Varianten sind Hinweise und werden übersprungen. Ungültige Werte sind Fehler und sperren das Übernehmen. Ändert sich ein Grundpreis bei offener Sammelbestellung, gibt es denselben Hinweis wie beim Katalog-Import.
- Gelesen wird mit `openpyxl` über `defusedxml`, mit Grenzen für Größe und Packrate. Die Sicherung vor dem Übernehmen ist ein Katalog-ZIP ohne Bilder.

### 7. Bedienung im Backoffice

Import und Export laufen **ausschließlich über den Shop**. Es gibt keine Kommandozeilenbefehle dafür, und jede Option ist in der Oberfläche wählbar. Unter *Katalog* kommt ein neuer Reiter **„Import/Export“** hinter Hersteller und Lieferanten dazu, mit einem eigenen Trennstrich davor. Er hat drei Bereiche: Exportieren, Importieren und Verlauf.

#### 7.1 Exportieren

Ein Formular mit allen Optionen und einem Knopf „Herunterladen“:

| Option | Auswahl | Standard |
|---|---|---|
| Format | Katalog (ZIP) · Preisliste (Excel) | Katalog |
| Bereiche | Kontrollkästchen: Stammdaten (Kategorien, Hersteller, Lieferanten, Merkmalsvorlagen) · Veredelungen und Farben · Schriften · Motive · Artikel | alle |
| Artikel | alle · nur aus bestimmten Kategorien (Mehrfachauswahl) | alle |
| inaktive Artikel mitnehmen | Kontrollkästchen | an |
| Bilder und Designs mitnehmen | Kontrollkästchen. Aus ergibt einen kleinen Daten- und Preisstand | an |
| Kontaktdaten der Lieferanten mitnehmen | Kontrollkästchen | aus |

- Abhängigkeiten nimmt der Export automatisch mit (5.3). Das Formular sagt das in einem Satz, damit niemand sich über mitgelieferte Lieferanten wundert.
- Neben dem Knopf steht der Umfang der aktuellen Auswahl, z. B. „42 Artikel, 269 Dateien, ca. 12 MB“. Er aktualisiert sich beim Ändern der Auswahl, ohne die Seite neu zu laden.
- Sind Schriften oder Motive dabei, erscheint der Hinweis auf Lizenzen und Rechte Dritter (5.4).
- Beim Format **Preisliste** gelten nur die Artikelauswahl und „inaktive Artikel mitnehmen“. Die übrigen Optionen sind ausgegraut.
- Dateiname: `teamkluft-katalog-<Shopname>-2026-12-24.zip` bzw. `teamkluft-preise-<Shopname>-2026-12-24.xlsx`.

#### 7.2 Importieren

**Schritt 1, Datei wählen:**

| Option | Auswahl | Standard |
|---|---|---|
| Datei | ZIP oder Excel. Das Format erkennt der Import selbst | – |
| Betriebsart | Ergänzen · Zusammenführen · Abgleichen, je mit einem Satz Erklärung (5.2). Bei Excel fest „nur vorhandene ändern“ | Zusammenführen |

Danach führt der Knopf „Prüfen“ zur Vorschau.

**Schritt 2, Vorschau und Auswahl.** Je Bereich der Datei zeigt eine Zeile ein Kontrollkästchen und die Zahlen: neu, geändert, unverändert, übersprungen. Bereiche, die die Datei nicht enthält, fehlen. Darunter stehen:

- die geänderten Artikel, aufklappbar mit ihren Änderungen,
- Warnungen (gelb) und Fehler (rot), jeweils mit Artikel und Feld,
- **Kontaktdaten der Lieferanten übernehmen:** Kontrollkästchen, nur sichtbar, wenn die Datei Kontaktdaten enthält. Standard: an.
- **Vorher den aktuellen Katalog sichern:** Kontrollkästchen, Standard: an.

Ändert der Admin die Auswahl, rechnet „Vorschau aktualisieren“ neu. „Übernehmen“ ist nur aktiv, wenn es keine Fehler gibt, und fragt vor dem Start noch einmal nach. Die Betriebsart lässt sich hier noch ändern, ohne die Datei erneut hochzuladen.

**Schritt 3, Ergebnis:** eine Zusammenfassung wie in der Vorschau, aber mit den tatsächlichen Zahlen. Dazu Links zu den neuen und geänderten Artikeln, das Protokoll zum Herunterladen und gegebenenfalls die Sicherung.

#### 7.3 Verlauf und Sicherungen

Der Verlauf listet die letzten 20 übernommenen Importe mit Datum, Person, Dateiname, Format (Katalog, Preisliste, Lieferantenliste), Betriebsart, gewählten Bereichen und Ergebnis. Der Dateiname öffnet das Ergebnis, daneben liegen Protokoll und Sicherung zum Herunterladen. Grundlage ist das Modell `CatalogImport`.

Sicherungen vor einem Import hängen am jeweiligen Eintrag und lassen sich dort herunterladen. Mit derselben Datei kehrt man über einen normalen Import zum alten Stand zurück. Die Sicherungen liegen unter `private/catalog-backups/` (siehe 5.1). Der Shop behält die letzten zehn, ältere löscht er automatisch.

#### 7.4 Lieferantenliste (früher Befehl `import_catalog`)

Der Befehl legte Artikel aus einer vereinfachten JSON-Datei an, etwa aus einem Lieferantenkatalog. Seit Stufe 4 nimmt der Import-Dialog dieses Format als **Lieferantenliste** an (`catalog/transfer/supplier_list.py`), und der Befehl ist entfallen:

- Hochgeladen wird die JSON-Datei allein oder, mit Bildern, als ZIP-Datei mit JSON-Datei und Bildern. Eine ZIP-Datei ohne `manifest.json` gilt als Lieferantenliste.
- Beim Hochladen wird die Liste einmal in ein Katalog-Archiv umgewandelt und als solches abgelegt. Die Fotos werden dabei wie beim Hochladen im Backoffice standardisiert, der Namensbereich (`name_area`) wird auf das standardisierte Bild umgerechnet. Vorschau, Betriebsarten und Sicherung sind danach dieselben wie beim Katalog.
- Artikel werden über Lieferant und Artikelnummer wiedererkannt, Bilder und Namensfelder über feste, aus Lieferant, Artikelnummer und Farbe abgeleitete Kennungen. Dieselbe Liste erneut eingespielt ändert daher nichts.
- Lieferant, Versender, Hersteller, Kategorien und Veredelungen werden nur angelegt, wenn es sie noch nicht gibt. Schrift und Namensfarbe müssen im Shop vorhanden sein.

### 8. Umsetzung

Kern ist ein eigenes Modul `catalog/transfer/`. Es enthält die Logik ohne Oberfläche und lässt sich so gut testen. Die Ansichten in `backoffice/transfer_views.py` sind nur dünne Schichten darüber:

- `schema.py`: Formatversion, Aufbau und Prüfung der Datei
- `export.py`: Datenbank → Python-Struktur → ZIP. Dateien werden gestreamt, damit große Kataloge nicht komplett im Speicher liegen.
- `importer.py`: ZIP → Prüfung → Plan (Liste der Änderungen) → Ausführen. Vorschau und Übernehmen nutzen denselben Plan, deshalb zeigt die Vorschau genau das, was passiert.
- `spreadsheet.py`: Excel-Export und Excel-Import für Preise und Lieferbarkeit

Vorhandene Dienste werden wiederverwendet, statt Logik zu doppeln:

- `catalog.services.add_values` und `sync_variants` für Merkmale und Varianten,
- `catalog.images` für das Standardisieren und die WebP-Fassungen,
- `designer.services.regenerate_product` für die Designbilder,
- `catalog.ordering.next_sort_order` für neue Datensätze.

Größe: Bei einem Katalog wie dem aktuellen (rund 270 Dateien, 12 MB) laufen Export und Import in wenigen Sekunden direkt in der Anfrage. Eine Hintergrundverarbeitung ist vorerst nicht nötig. Wird sie es später, ist der Plan-Schritt die natürliche Stelle dafür.

### 9. Tests

- **Rundreise:** Katalog exportieren, in eine leere Datenbank importieren, wieder exportieren. Die beiden `catalog.json` und alle Dateien müssen identisch sein. Dieser Test sichert ab, dass das Format vollständig ist, auch wenn später Felder dazukommen. Er bricht, wenn ein neues Feld im Export fehlt.
- **Zuordnung:** über `uid` mit Umbenennen, über den Namen bei unbekannter `uid`, Fehler bei Namenskonflikt nach Umbenennen, Datei ganz ohne `uid`.
- **Zusammenführen:** geänderte Preise, neue und entfallene Varianten, Bilder und Personalisierungsfelder. Artikel mit Bestellungen werden nur deaktiviert, nie gelöscht.
- **Vorschau** verändert weder Datenbank noch Dateien.
- **Oberfläche:** Jede Option aus 7.1 und 7.2 wirkt wie beschrieben. Ohne Admin-Rechte gibt es keinen Zugriff. Dateien unter `private/` sind über `/media/` nicht abrufbar.
- **Fehlerfall** mitten im Import: Datenbank unverändert, keine verwaisten Dateien.
- **Bösartige Dateien:** Zip-Slip, ZIP-Bombe, falsche Prüfsumme, als Bild getarnte Datei, unbekannte Formatversion.
- **Excel:** Rundreise und Änderung einzelner Preise. Unbekannte `uid` werden gemeldet.

### 10. Ausbaustufen

1. **Export** (umgesetzt am 24.12.2026) als ZIP im Backoffice mit allen Optionen, die `uid`-Felder aller elf Modelle und der gesperrte Ordner `private/`. Sofort nützlich als Sicherung.
2. **Import mit Vorschau** (umgesetzt am 24.12.2026) in den Betriebsarten Ergänzen und Zusammenführen, mit Sicherung vorher und Rundreise-Test.
3. **Excel** für Preise und Lieferbarkeit (umgesetzt am 24.12.2026): Export als Format „Preisliste“ im selben Formular, Import über denselben Upload mit Vorschau und Sicherung.
4. **Abgleichen**, Verlauf im Backoffice, Lieferantenliste über den Import-Dialog statt `import_catalog` (umgesetzt am 24.12.2026).

### 11. Entschiedene Punkte (24.12.2026)

1. **Kontaktdaten der Lieferanten** werden standardmäßig **nicht** exportiert. Man kann sie für eine vollständige Sicherung zuwählen.
2. **Excel-Tabelle** für Preise, Lieferbarkeit und Artikelnummern: ja, als Stufe 3.
3. **Erscheinungsbild** des Shops wird nicht exportiert, auch nicht optional.
4. **Schlüssel der Stammdaten** ist eine `uid`. Ersatzweise ordnet der Import über den Namen zu (siehe 4).
5. **Bedienung nur über den Shop.** Es gibt keine Kommandozeilenbefehle. Alle Optionen sind im Backoffice wählbar (siehe 7).
