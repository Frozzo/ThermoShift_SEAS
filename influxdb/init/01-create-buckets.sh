#!/bin/bash
# Eseguito UNA SOLA VOLTA dall'entrypoint di influxdb:2.7, subito dopo il setup iniziale
# (org, utente, token e bucket "telemetry" creati da DOCKER_INFLUXDB_INIT_*).
# Crea gli altri bucket della Knowledge (Spec §2.2, §6.2):
#   analysis   -> Metrics & Scores Data Model (+ sintomi e allarmi)
#   adaptation -> Adaptation Data Model
#   simulation -> ground truth della simulazione (disturbi e guasti reali, solo per la valutazione)
set -e

for bucket in analysis adaptation simulation; do
  influx bucket create \
    --name "${bucket}" \
    --org "${DOCKER_INFLUXDB_INIT_ORG}" \
    --token "${DOCKER_INFLUXDB_INIT_ADMIN_TOKEN}"
  echo "ThermoShift: bucket '${bucket}' creato"
done
