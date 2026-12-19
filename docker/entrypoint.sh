#!/bin/sh
set -e

# Datenbank auf den aktuellen Stand bringen, dann den eigentlichen Befehl starten.
python manage.py migrate --noinput

exec "$@"
