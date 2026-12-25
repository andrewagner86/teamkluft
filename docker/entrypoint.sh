#!/bin/sh
set -e

# Datenbank auf den aktuellen Stand bringen, dann den eigentlichen Befehl starten.
python manage.py migrate --noinput

# Ohne Admin-Konto: Einrichtungscode für /setup/ ins Log schreiben.
python manage.py setup_code

# Artikelbilder aus älteren Versionen standardisieren (tut nichts, wenn alle schon standardisiert sind).
python manage.py standardize_images

# Favicon und Home-Bildschirm-Icon aus dem Vereinslogo (tut nichts, wenn sie aktuell sind).
python manage.py refresh_icons

exec "$@"
