#!/bin/bash
# Eseguito UNA SOLA VOLTA dall'entrypoint di influxdb:2.7, subito dopo il setup iniziale
# (org, utente, token e bucket "telemetry" creati da DOCKER_INFLUXDB_INIT_*).
# Crea gli altri due livelli della Knowledge (Spec §2.2):
#   analysis   -> Metrics & Scores Data Model (+ sintomi e allarmi)
#   adaptation -> Adaptation Data Model
set -e

for bucket in analysis adaptation; do
  influx bucket create \
    --name "${bucket}" \
    --org "${DOCKER_INFLUXDB_INIT_ORG}" \
    --token "${DOCKER_INFLUXDB_INIT_ADMIN_TOKEN}"
  echo "ThermoShift: bucket '${bucket}' creato"
done
