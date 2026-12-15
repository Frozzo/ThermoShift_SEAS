# Servizio `tests`: esegue pytest in un ambiente identico ai container dei servizi.
# Build context = radice del repository (vedi docker-compose.yml).
#
# Il pacchetto thermoshift_core viene installato in fase di build (verifica che il
# pyproject sia corretto e porta le dipendenze). A runtime il repository è montato in
# /workspace e PYTHONPATH punta ai sorgenti montati: le modifiche al codice sono
# visibili senza ricostruire l'immagine (si ricostruisce solo se cambiano le dipendenze).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY shared/thermoshift_core /opt/thermoshift_core
RUN pip install "/opt/thermoshift_core[test]"

WORKDIR /workspace
CMD ["pytest"]
