# Konzept: Onlineshop für Vereinskleidung (Arbeitstitel „onlineshop“)

Stand: 19.12.2026 · Status: v5, abgestimmt

## 1. Ziel

Registrierte und freigeschaltete Nutzer können Vereinskleidung online auswählen und vormerken. Bezahlt und geliefert wird nicht sofort. Die Bestellungen werden in einer **Sammelbestellung** gesammelt. Nach Ende der Sammelphase bestellt der Verein alles gebündelt beim Lieferanten, verteilt die Kleidung und kassiert bei der Abholung.

Der Shop ist ein **eigenständiges Projekt**, läuft im **Docker-Container** und ist **mandantenfähig**. Mehrere Vereine oder Projekte können also eine Installation nutzen, jeder mit eigenen Artikeln, Nutzern und Sammelbestellungen.

## 2. Mandanten

Ein **Mandant** ist ein Verein, eine Abteilung oder ein Projekt mit eigenem Shop.

- Jeder Mandant hat eigene Artikel, Merkmale, Bilder, Preise, Sammelbestellungen, Bestellungen und Nutzer.
- Mandanten sind streng voneinander getrennt. Kein Mandant sieht Daten eines anderen.
- Einstellungen pro Mandant:
  - Name, Logo, Farben (einfaches Branding)
  - Impressum, Datenschutzerklärung, Kontaktadresse
  - Absenderadresse und -name für E-Mails
  - Abholorte (als Vorlage für die Abholtermine) und allgemeine Hinweise zur Abholung
  - Schriftarten für die Personalisierung
  - Löschfrist für alte Bestellungen
- **Jeder Mandant hat eine eigene Subdomain**, z. B. `verein-a.shop.example.de`. Die Anwendung erkennt den Mandanten am Hostnamen der Anfrage.
  - Systemadmin-Bereich unter einer eigenen Adresse, z. B. `admin.shop.example.de`
  - Betrieb: Wildcard-DNS-Eintrag (`*.shop.example.de`) und Wildcard-TLS-Zertifikat (Let's Encrypt per DNS-Challenge) am Reverse Proxy (z. B. Traefik oder Caddy). Ein neuer Mandant braucht dann keine Änderung an DNS oder Proxy.
  - Entwicklung: `verein-a.localhost` funktioniert in gängigen Browsern ohne weitere Einrichtung.
  - Später möglich: eigene Domains pro Mandant (`shop.verein-a.de`) über eine Zuordnungstabelle Domain → Mandant.

**Technische Umsetzung (Vorschlag):** Alle Mandanten liegen in einer Datenbank. Jede fachliche Tabelle trägt eine Mandanten-ID, die die Anwendung bei jeder Abfrage automatisch berücksichtigt. Das ist einfach zu betreiben und zu sichern. Eigene Datenbanken pro Mandant lohnen sich erst bei sehr vielen oder sehr großen Mandanten.

## 3. Rollen und Zugang

| Rolle | Aufgaben |
|---|---|
| **Systemadmin** (Betreiber der Installation) | Mandanten anlegen, Mandanten-Admins einrichten, Systemeinstellungen (Mailserver, Backup) |
| **Mandanten-Admin** (z. B. Kleidungswart, Vorstand) | Registrierungen freischalten, Artikel, Varianten, Bilder und Preise pflegen, Sammelbestellungen steuern, Auswertungen, Ausgabe und Zahlung erfassen |
| **Besteller** | Artikel ansehen, für die laufende Sammelbestellung vormerken, eigene Bestellungen bis zum Bestellschluss ändern, Bestellhistorie ansehen |

### 3.1 Nutzerkonto und Mandanten-Zugang
Ein Nutzerkonto (E-Mail, Passwort, Name) gibt es **einmal pro Person** für die ganze Installation. Wofür es gilt, regelt ein **Mandanten-Zugang** (Mitgliedschaft):

- Ein Zugang verbindet ein Konto mit einem Mandanten. Er hat eine **Rolle** (Besteller oder Mandanten-Admin) und einen **Status** (wartet auf Freischaltung, aktiv, abgelehnt, gesperrt).
- Bei der Registrierung entsteht das Konto zusammen mit dem Zugang zu genau dem Mandanten, auf dessen Subdomain man sich registriert hat. Vorerst gilt ein Konto also nur für **einen Mandanten**.
- **Zugang für einen weiteren Mandanten:** Der Admin dieses Mandanten oder der Systemadmin berechtigt ein bestehendes Konto anhand der E-Mail-Adresse. Der Nutzer bekommt eine Info-Mail und meldet sich dort mit denselben Zugangsdaten an. Eine zweite Registrierung ist nicht nötig.
- Später möglich: Ein angemeldeter Nutzer beantragt auf einer anderen Subdomain selbst einen Zugang. Der Antrag läuft durch dieselbe Freischaltung.
- Rolle und Status gelten **pro Mandant**. Jemand kann bei Verein A Admin und bei Verein B Besteller sein. Eine Sperre bei A betrifft B nicht.
- Bestellungen und Freischaltungen gehören immer zum jeweiligen Mandanten. Ein Mandant sieht nichts davon, dass das Konto auch anderswo genutzt wird.
- Anmeldung pro Subdomain: Die Sitzung gilt nur für den jeweiligen Mandanten. Mit denselben Zugangsdaten meldet man sich bei jedem Mandanten einzeln an. Das ist einfacher und trennt die Mandanten sauberer als eine gemeinsame Anmeldung für alle Subdomains.
- Ein Mandanten-Admin kann beim Freischalten nur die Angaben sehen, die für seinen Mandanten gemacht wurden. Persönliche Daten des Kontos (E-Mail, Name) kann nur der Nutzer selbst ändern.

### 3.2 Registrierung mit Freischaltung
Bestellen kann nur, wer einen freigeschalteten Zugang zum Mandanten hat.

1. Ein Interessent registriert sich auf der Subdomain des Mandanten mit Name, E-Mail und Passwort.
2. Er bestätigt seine E-Mail-Adresse über einen Link.
3. Der Zugang zum Mandanten steht auf **„wartet auf Freischaltung“**. Die Mandanten-Admins bekommen eine Benachrichtigung.
4. Ein Admin **schaltet frei oder lehnt ab**. Der Nutzer wird per E-Mail informiert.
5. Erst danach kann er bestellen.

Ergänzend:
- **Einladungscodes:** Admins legen Codes an, optional mit Ablaufdatum (gültig einschließlich dieses Tages). Wer sich mit einem gültigen Code registriert, ist nach der E-Mail-Bestätigung sofort freigeschaltet, die Schritte 3 und 4 entfallen. Ein Code kann beliebig oft verwendet werden, bis er abläuft oder deaktiviert wird. Verteilt wird er am einfachsten als Link, der den Code schon enthält. Beim Zugang ist vermerkt, mit welchem Code er entstanden ist.
- Pro Mandant lässt sich die Selbstregistrierung ganz abschalten. Dann kann sich nur noch registrieren, wer einen gültigen Einladungscode hat. Bestehende Konten werden wie gewohnt berechtigt.
- Admins können den Zugang zu ihrem Mandanten sperren. Gesperrte Nutzer können dort nicht mehr bestellen, ihre alten Bestellungen bleiben erhalten.
- Passwort vergessen: Zurücksetzen per E-Mail-Link. Das neue Passwort gilt für alle Mandanten des Kontos.
- **Eigenes Profil:** Mitglieder ändern Name, E-Mail-Adresse und Passwort selbst. Eine neue E-Mail-Adresse gilt erst nach Bestätigung über einen Link an diese Adresse, die alte Adresse wird informiert. Für Adress- und Passwortänderung ist das aktuelle Passwort nötig.
- Status des Kontos: `E-Mail unbestätigt → bestätigt`
- Status des Zugangs (pro Mandant): `wartet auf Freischaltung → aktiv | abgelehnt | gesperrt`

## 4. Fachliches Modell

### 4.0 Lieferant
Aktuell gibt es nur einen Lieferanten. Weil es später mehrere werden können, ist der Lieferant trotzdem ein **eigener Datensatz pro Mandant**:
- Name, Ansprechpartner, E-Mail, Telefon, Kundennummer des Vereins beim Lieferanten
- Jeder Artikel ist genau einem Lieferanten zugeordnet. Gibt es nur einen, wird er automatisch vorbelegt, und der Admin muss nichts auswählen.
- Die Lieferantenliste wird **pro Lieferant** erzeugt. Bei einem Lieferanten ist das eine Liste, bei mehreren entsteht automatisch eine pro Lieferant.

### 4.1 Artikel
Ein Kleidungsstück, z. B. „Trainingsjacke“.
- Name, Beschreibung, Kategorie (Jacken, Shirts, Kinder …), Sortierung
- Lieferant und Artikelnummer beim Lieferanten (nötig für die Bestellung)
- aktiv/inaktiv (inaktive Artikel bleiben in alten Bestellungen erhalten)
- optional: Größentabelle (als Bild oder Tabelle)

### 4.2 Varianten: allgemein gehalten
Farbe und Größe werden nicht fest eingebaut. Es gibt stattdessen frei definierbare **Merkmale**:

- **Merkmal**: z. B. „Farbe“, „Größe“, „Schnitt“ (Damen/Herren/Unisex), „Ärmel“ …
- **Merkmalswert**: z. B. Farbe = Rot, Schwarz; Größe = 116, 128, S, M, L, XL
- Pro Artikel legt der Admin fest, welche Merkmale und welche Werte es gibt.
- Eine **Variante** ist eine konkrete Kombination, z. B. „Rot / M / Herren“. Einzelne Kombinationen lassen sich sperren, wenn der Lieferant sie nicht anbietet. Optional hat jede Variante eine eigene Lieferanten-Artikelnummer.

### 4.3 Bilder
Bilder hängen meist nur an der **Farbe**, nicht an der Größe. Deshalb gilt:
- Bilder werden dem Artikel zugeordnet und können **auf Merkmalswerte eingeschränkt** werden (z. B. „gilt für Farbe = Rot“).
- Der Shop zeigt die Bilder, die zur aktuellen Auswahl passen. Gibt es keine passenden, zeigt er die allgemeinen Artikelbilder.
- Mehrere Bilder pro Artikel (vorne, hinten, Detail), mit Reihenfolge und Hauptbild.
- Auf einem Bild kann der Vorschau-Bereich für die Personalisierung markiert werden (siehe 4.5).

### 4.4 Preise
Der Preis setzt sich aus drei Teilen zusammen:
- **Grundpreis** pro Artikel
- **Aufpreis (oder Abschlag) pro Merkmalswert**, z. B. XXL–4XL +3 €, Kindergrößen −5 €
- **Aufpreis pro Personalisierungsfeld**, z. B. Name +5 €, Rückennummer +3 €

**Endpreis = Grundpreis + Summe der Merkmals-Aufpreise + Summe der genutzten Personalisierungs-Aufpreise**

Optional kann der Admin für einzelne Varianten einen **festen Preis** setzen. Dieser überschreibt die Rechnung, falls eine Kombination nicht ins Schema passt.

Der Preis wird beim Vormerken **in der Bestellposition gespeichert**. Spätere Preisänderungen ändern bestehende Bestellungen also nicht.

*Später möglich:* Preisgruppen (z. B. Mitglied/Nichtmitglied), Rabatte, Vereinszuschuss.

### 4.5 Personalisierung
Aktuell gibt es nur eine Personalisierung: **einen Namen**. Das Modell erlaubt trotzdem mehrere Felder pro Artikel, damit später z. B. eine Rückennummer ohne Umbau dazukommen kann.

**Schriftarten (pro Mandant):**
- Der Admin lädt Schriftdateien hoch (TTF/OTF/WOFF2) und gibt ihnen einen Namen, z. B. „Vereinsschrift Block“.
- Hinweis: Die Lizenz der Schrift muss die Nutzung im Web erlauben. Für Schriften wie Google Fonts ist das gegeben.
- Erster Mandant: **Caladea Bold**. Die Schrift ist frei lizenziert und über Google Fonts erhältlich. Sie wird als Datei mitgeliefert und lokal ausgeliefert, nicht von Google-Servern geladen. Das ist wegen der DSGVO wichtig.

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

### 4.6 Sammelbestellung (Bestellrunde)
- Bezeichnung, z. B. „Frühjahr 2027“
- Zeitraum: Start und **Bestellschluss**
- Auswahl der Artikel, die in dieser Runde bestellbar sind (Standard: alle aktiven)
- Status-Ablauf:
  `Entwurf → offen → geschlossen → beim Lieferanten bestellt → geliefert → abgeschlossen`
- **Pro Mandant ist immer nur eine Sammelbestellung gleichzeitig „offen“.** Der Shop verhindert das Öffnen einer zweiten. Eine neue Runde kann aber schon als Entwurf vorbereitet werden, und die Abwicklung einer geschlossenen Runde (Lieferung, Ausgabe) darf parallel zur nächsten offenen Runde laufen.
- Ein Besteller kann in einer Runde **mehrere Bestellungen** abschicken, z. B. wenn er etwas vergessen hat. Bis zum Bestellschluss kann er jede davon ändern oder stornieren. Danach ist sie gesperrt. Admins können auch danach noch korrigieren.
- Es gibt keine Mindestmengen. Jede vorgemerkte Position wird bestellt.

### 4.7 Bestellung (Vormerkung)
- gehört zu einem Nutzerkonto und einer Sammelbestellung
- der Warenkorb ist eine noch nicht abgeschickte Bestellung (höchstens einer pro Konto und Runde); jedes Abschicken erzeugt eine eigene Bestellung mit Nummer und Bestätigungsmail
- bei Ausgabe, Kasse, Packliste und Abholmail werden alle Bestellungen einer Person zusammengefasst: eine Tüte, ein Betrag
- Positionen: Variante, Menge, Personalisierungswerte, gespeicherter Preis
- Status: `vorgemerkt → beim Lieferanten bestellt → abholbereit → abgeholt`
- Zahlstatus: `offen → bezahlt` mit Betrag, Zahlart (vorerst: bar bei Abholung), Datum und erfassendem Admin
- Optional: Kommentar

### 4.8 Abholtermine
Pro Sammelbestellung legt der Admin einen oder mehrere **Abholtermine** an:
- **Datum und Uhrzeit von–bis**, z. B. „Sa 14.03.2027, 10:00–12:00 Uhr“
- Auch längere **Zeiträume** sind möglich, z. B. „16.03.–20.03.2027, jeweils 17:00–19:00 Uhr beim Training“. Technisch sind das ein Start- und ein Enddatum, die Uhrzeit, ggf. die Wochentage und ein Hinweistext.
- Ort: Auswahl aus den Abholorten des Mandanten oder Freitext
- Hinweis, z. B. „Bitte passend bezahlen“

Die Termine stehen in der Benachrichtigung „Ware ist abholbereit“, auf der Shop-Startseite und unter „Meine Bestellungen“. Termine lassen sich nachträglich ergänzen. Bei Änderung oder Absage werden alle betroffenen Besteller per E-Mail informiert.

## 5. Abläufe

### 5.1 Besteller
1. Registrieren, E-Mail bestätigen, auf Freischaltung warten.
2. Anmelden. Die laufende Sammelbestellung steht mit Bestellschluss oben.
3. Artikel wählen, Merkmale auswählen. Bilder und Preis passen sich der Auswahl an.
4. Ggf. den Namen für die Personalisierung eingeben und das Ergebnis in der Vorschau auf dem Artikelbild prüfen.
5. In den Warenkorb legen und absenden.
6. Bestätigung per E-Mail. Bis zum Bestellschluss kann der Besteller unter „Meine Bestellungen“ ändern oder stornieren.
7. Benachrichtigung, sobald die Ware abholbereit ist, mit dem zu zahlenden Betrag und den Abholterminen.

### 5.2 Mandanten-Admin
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

## 6. Nicht-funktionale Anforderungen
- **Mobil zuerst**: Die meisten bestellen vom Handy aus. Auch die Ausgabe-Ansicht muss auf dem Handy funktionieren.
- **Datenschutz (DSGVO)**: nur nötige Daten speichern, Datenschutzerklärung und Impressum pro Mandant, alte Bestellungen nach einer festgelegten Frist löschen oder anonymisieren, Nutzer können ihr Konto löschen lassen
- **Sicherheit**: Passwörter gehasht, Schutz gegen Brute-Force beim Login, strikte Trennung der Mandanten (mit automatisierten Tests abgesichert)
- **Betrieb**: Docker-Compose mit App, Datenbank und Reverse Proxy. Bilder liegen in einem Volume. Ein einfaches Backup umfasst Datenbank-Dump und Bilder. Konfiguration über Umgebungsvariablen.
- **Erweiterbarkeit**: Zahlarten werden austauschbar angelegt, damit Lastschrift oder PayPal später ohne Umbau dazukommen können.

## 7. Technik (Vorschlag)
**Python/Django + PostgreSQL im Docker-Container**
- Benutzerverwaltung, Login, Passwort-Reset und Rechte bringt Django mit.
- Die eingebaute Admin-Oberfläche eignet sich für den Systemadmin. Für Mandanten-Admins ist eine eigene, einfache Oberfläche sinnvoll, weil sie mobil gut bedienbar sein muss.
- Mandantentrennung über eine Mandanten-ID an allen Tabellen und eine zentrale Filterung
- Oberfläche serverseitig gerendert (Django-Templates, ggf. HTMX für die Variantenauswahl). Das hält das Projekt schlank, eine separate Frontend-App ist nicht nötig.
- **Personalisierungs-Vorschau**: Im Browser wird die hochgeladene Schrift per `@font-face` geladen und der Name als SVG über das Artikelbild gelegt. Das reagiert sofort auf jede Eingabe, ohne Serveranfrage. Für E-Mails und PDFs erzeugt der Server dasselbe SVG und wandelt es in ein Bild um (z. B. mit Pillow oder CairoSVG). Beide Wege nutzen dieselben Regeln für Schreibweise, Größe und Position.
- PDF-Export z. B. mit WeasyPrint, Excel-Export mit openpyxl
- passt zu den bestehenden Python- und Docker-Projekten

## 8. Ausbaustufen
**Stufe 1 (MVP)**
- Mandanten (vom Systemadmin angelegt) mit Grundeinstellungen, erreichbar über die eigene Subdomain
- Registrierung mit E-Mail-Bestätigung und Freischaltung, Login, Passwort-Reset
- Bestehendes Konto für einen weiteren Mandanten berechtigen
- Artikel, Merkmale, Varianten, Bilder, Grundpreis, Merkmals- und Personalisierungs-Aufpreise
- Lieferant als eigener Datensatz (zunächst einer pro Mandant)
- Personalisierung „Name“ mit Schriftart, Schreibweise, Farbe und Vorschau auf dem Artikelbild
- Sammelbestellung mit Bestellschluss, nur eine offene Runde pro Mandant, Bestellen und Ändern bis zum Bestellschluss
- Abholtermine (einzelne Termine und Zeiträume) mit Benachrichtigung
- Lieferantenliste, Personalisierungsliste mit Vorschaubildern, Packliste (CSV/PDF)
- Ausgabe-Ansicht mit Barzahlung bei Abholung

**Stufe 2**
- Einladungslinks, Branding pro Mandant
- Nutzer beantragt selbst einen Zugang bei einem weiteren Mandanten
- Eigene Domains pro Mandant
- Info-Mails an Nutzer
- Besteller wählt einen Abholtermin aus (mit optionaler Höchstzahl pro Termin)
- Weitere Personalisierungsfelder (z. B. Rückennummer)
- Zahlung per Lastschrift (SEPA-Mandat) oder PayPal

**Stufe 3**
- Preisgruppen und Rabatte
- Mehrere Lieferanten pro Mandant mit getrennten Bestelllisten und eigenem Status, Lagerbestand für Restposten (Sofortverkauf)
- Statistiken über mehrere Runden

## 9. Entschiedene Punkte
| Thema | Entscheidung |
|---|---|
| Zugang | Nur registrierte Nutzer mit Freischaltung durch einen Admin |
| Preise | Grundpreis plus Aufpreise je Merkmalswert und je Personalisierung, keine Preisgruppen |
| Bezahlung | Bar bei Abholung. Lastschrift und PayPal kommen eventuell später. |
| Betrieb | Docker, eigenständig, keine Anbindung an Admidio |
| Mandanten | Eine Installation für mehrere Vereine oder Projekte |
| Mandanten-URL | Eigene Subdomain pro Mandant |
| Nutzerkonten | Ein Konto pro Person, vorerst für einen Mandanten. Ein Admin kann es für weitere Mandanten berechtigen. Rolle und Status gelten pro Mandant. |

| Lieferanten | Aktuell einer. Er ist aber ein eigener Datensatz, damit später mehrere möglich sind. |
| Personalisierung | Aktuell nur ein Name. Schriftart, Schreibweise und Farbe gibt der Admin vor. Der Besteller sieht eine generierte Vorschau auf dem Artikelbild. |
| Sammelbestellungen | Pro Mandant nur eine offene Runde gleichzeitig |
| Abholung | Der Admin gibt Abholtermine mit Datum, Uhrzeit oder Zeitraum und Ort vor. |
| Mindestmengen | Keine |
| Schrift (erster Mandant) | Caladea Bold, lokal ausgeliefert |

## 10. Offene Fragen
Derzeit keine. Neue Fragen werden hier während der Umsetzung gesammelt.
