# Servizio `tests`: esegue pytest in un ambiente identico ai container dei servizi.
# Build context = radice del repository (vedi docker-compose.yml).
#
# In fase di build vengono installati TUTTI i pacchetti del progetto, per avere le
# dipendenze (numpy, paho-mqtt, influxdb-client, ...) e verificare che i pyproject siano
# corretti. A runtime il repository è montato in /workspace e PYTHONPATH punta ai
# sorgenti montati: le modifiche al codice sono visibili senza ricostruire l'immagine
# (si ricostruisce solo se cambiano le dipendenze).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY shared/thermoshift_core /opt/src/thermoshift_core
COPY sim-datacenter /opt/src/sim-datacenter
COPY sim-uncertainty /opt/src/sim-uncertainty
COPY master-ap /opt/src/master-ap
RUN pip install "/opt/src/thermoshift_core[test]" /opt/src/sim-datacenter \
    /opt/src/sim-uncertainty /opt/src/master-ap

WORKDIR /workspace
CMD ["pytest"]
