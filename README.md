# Teamkluft

**Vereinskleidung gemeinsam bestellen – ohne Excel-Listen, Zettelwirtschaft und Kassenchaos.**

Teamkluft ist ein kleiner Online-Shop für Sammelbestellungen im Verein. Der Verein stellt Hoodies, Shirts und Jacken zusammen, die Mitglieder bestellen in ihrer Größe und mit ihrem Namen auf dem Rücken, und am Ende gibt es fertige Listen für den Lieferanten und die Ausgabe. Teamkluft läuft im eigenen Docker-Container, die Daten bleiben beim Verein.

## So läuft eine Sammelbestellung

1. **Katalog anlegen:** Artikel mit Farben, Größen, Preisen und Bildern. Wappen und Namensdruck setzt man im eingebauten Designer direkt aufs Bild.
2. **Bestellrunde öffnen:** Mitglieder melden sich an, wählen ihre Artikel, tippen ihren Namen ein und sehen sofort, wie es aussieht.
3. **Bestellen und ausgeben:** Ein Klick erzeugt die Bestellliste für den Lieferanten. Bei der Ausgabe hakt man auf dem Handy ab, wer bezahlt und abgeholt hat.

## Was Teamkluft kann

- 👕 **Artikel mit Varianten:** Farben, Größen, Aufpreise, nicht lieferbare Kombinationen
- ✍️ **Personalisierung:** Namen und Nummern mit Live-Vorschau in der Vereinsschrift
- 🎨 **Designer:** Logos und Textfelder auf die Produktbilder setzen, je Veredelung (Druck, Stick)
- 🛒 **Sammelbestellungen:** mit Bestellschluss, Warenkorb und Bestätigungsmail
- 📋 **Listen:** für Lieferant, Personalisierung und Packen, als PDF, Excel oder CSV
- 💶 **Ausgabe:** Abholtermine per Mail, Kasse und Abhaken auf dem Handy
- 🔁 **Import/Export:** Katalog sichern und übertragen, Preise in Excel bearbeiten
- 🔐 **Zugänge:** Registrierung mit Freischaltung oder Einladungscode
- 🏳️ **Im Vereinslook:** eigenes Logo, eigene Farben, hell oder dunkel

Eine Installation ist ein Shop für einen Verein, mit eigener Domain, Datenbank und eigenen Konten.

## In fünf Minuten ausprobieren

Du brauchst nur [Docker](https://docs.docker.com/get-docker/). Unter Windows in PowerShell `curl.exe` statt `curl` schreiben.

```sh
mkdir teamkluft && cd teamkluft
curl -LO https://github.com/andrewagner86/teamkluft/releases/latest/download/docker-compose.yml
curl -L -o .env https://github.com/andrewagner86/teamkluft/releases/latest/download/env.demo
docker compose up -d
docker compose exec web python manage.py seed_demo
```

Dann http://localhost:8000/ öffnen. Der Demo-Verein „TSV Musterstadt“ ist fertig eingerichtet, mit Artikeln, Namensdruck und einer offenen Sammelbestellung. Passwort für alle Testkonten: `Demo-Passwort-1`

| Konto | Rolle |
|---|---|
| `anna@demo.example` | Mitglied: einkaufen und bestellen |
| `verein@demo.example` | Admin: Katalog, Sammelbestellungen, Listen, Ausgabe |

Fertig geschaut? `docker compose down -v` räumt alles wieder ab.

## Im Verein betreiben

```sh
mkdir teamkluft && cd teamkluft
curl -LO https://github.com/andrewagner86/teamkluft/releases/latest/download/docker-compose.yml
curl -L -o .env https://github.com/andrewagner86/teamkluft/releases/latest/download/env.example
# in .env: SHOP_DOMAIN, DJANGO_SECRET_KEY und POSTGRES_PASSWORD eintragen
docker compose up -d
docker compose logs web    # zeigt den Einrichtungscode
```

Davor gehört ein Reverse Proxy wie Caddy oder Traefik, der HTTPS für deine Domain übernimmt. Dann `https://deine-domain/setup/` öffnen, den Einrichtungscode aus dem Log eingeben und dein Admin-Konto anlegen. Logo, Impressum und Datenschutzerklärung trägst du danach unter *Verwaltung → Einstellungen* ein.

Update auf die neueste Version: `docker compose pull && docker compose up -d`. Das Image gibt es für `amd64` und `arm64`, also auch für Raspberry Pi und viele NAS. Was sich geändert hat, steht unter [Releases](https://github.com/andrewagner86/teamkluft/releases).

Proxy, Versionen, Backup und mehrere Vereine: [Betrieb mit Docker](docs/DOKUMENTATION.md#betrieb-mit-docker).

## Mehr erfahren

Die [Dokumentation](docs/DOKUMENTATION.md) beschreibt das fachliche Konzept, die Technik im Detail und den Import und Export des Katalogs. Wer am Code mitarbeiten will, findet dort auch die [Entwicklung ohne Docker](docs/DOKUMENTATION.md#entwicklung-ohne-docker).

Gebaut mit Python, Django und PostgreSQL.

## Lizenz

Copyright (C) 2026 André Wagner. Teamkluft ist freie Software unter der [GNU Affero General Public License 3.0](LICENSE). Mitgelieferte Schriften und Icons haben eigene Lizenzen, siehe [Lizenzen](docs/DOKUMENTATION.md#lizenzen).
