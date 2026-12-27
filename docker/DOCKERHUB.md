# Teamkluft

**Vereinskleidung gemeinsam bestellen – ohne Excel-Listen, Zettelwirtschaft und Kassenchaos.**

Teamkluft ist ein kleiner Online-Shop für Sammelbestellungen im Verein: Katalog mit Varianten und Namensdruck, eingebauter Designer für Wappen und Logos, Bestellrunden mit Bestellschluss, fertige Listen für Lieferant und Ausgabe. Eine Installation ist ein Shop für einen Verein, die Daten bleiben beim Verein.

Quellcode, Dokumentation und Releases: https://github.com/andrewagner86/teamkluft

## Ausprobieren

```sh
mkdir teamkluft && cd teamkluft
curl -LO https://github.com/andrewagner86/teamkluft/releases/latest/download/docker-compose.yml
curl -L -o .env https://github.com/andrewagner86/teamkluft/releases/latest/download/env.demo
docker compose up -d
docker compose exec web python manage.py seed_demo
```

Dann http://localhost:8000/ öffnen. Anmelden als `verein@demo.example` (Admin) oder `anna@demo.example` (Mitglied), Passwort `Demo-Passwort-1`. Aufräumen: `docker compose down -v`.

## Im Verein betreiben

```sh
mkdir teamkluft && cd teamkluft
curl -LO https://github.com/andrewagner86/teamkluft/releases/latest/download/docker-compose.yml
curl -L -o .env https://github.com/andrewagner86/teamkluft/releases/latest/download/env.example
# .env bearbeiten: SHOP_DOMAIN, DJANGO_SECRET_KEY, POSTGRES_PASSWORD
docker compose up -d
docker compose logs web    # zeigt den Einrichtungscode
```

Davor gehört ein Reverse Proxy (z. B. Caddy oder Traefik), der HTTPS übernimmt. Dann `https://deine-domain/setup/` öffnen, den Einrichtungscode eingeben und das Admin-Konto anlegen.

Details zu Proxy, Backup und mehreren Vereinen: [Betrieb mit Docker](https://github.com/andrewagner86/teamkluft/blob/main/docs/DOKUMENTATION.md#betrieb-mit-docker)

## Tags

| Tag | Inhalt |
|---|---|
| `latest` | neuestes Release |
| `0.3`, `1` … | neuestes Release dieser Reihe, z. B. nur Fehlerbehebungen |
| `0.3.1` | genau diese Version |
| `edge` | aktueller Entwicklungsstand, nur zum Testen |

Alle Images gibt es für `linux/amd64` und `linux/arm64` (z. B. Raspberry Pi 4/5, viele NAS).

**Vorabversionen 0.x:** Bis 1.0.0 kann ein Update eine Neuinstallation erfordern. Das steht dann im Release.

## Update

```sh
docker compose pull
docker compose up -d
```

Die Datenbank wird beim Start automatisch auf den neuen Stand gebracht.

## Lizenz

Teamkluft ist freie Software unter der [GNU Affero General Public License 3.0](https://github.com/andrewagner86/teamkluft/blob/main/LICENSE).
