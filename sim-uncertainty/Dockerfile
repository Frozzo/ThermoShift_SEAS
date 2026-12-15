# sim-uncertainty: iniettore di incertezza (meteo, traffico, guasti) — Spec §6.1, §6.2
# Build context = radice del repository (serve shared/thermoshift_core).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY shared/thermoshift_core /opt/src/thermoshift_core
COPY sim-uncertainty /opt/src/sim-uncertainty
RUN pip install /opt/src/thermoshift_core /opt/src/sim-uncertainty \
    && useradd --system --no-create-home thermoshift

# config/scenarios/*.yaml viene montato in /app/config (volume read-only nel compose)
WORKDIR /app
USER thermoshift
CMD ["python", "-m", "sim_uncertainty.main"]
