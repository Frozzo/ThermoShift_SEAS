# master-ap: Autonomic Master (Analyze + Plan centralizzati) — Spec §6.1
# Build context = radice del repository (serve shared/thermoshift_core).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY shared/thermoshift_core /opt/src/thermoshift_core
COPY master-ap /opt/src/master-ap
RUN pip install /opt/src/thermoshift_core /opt/src/master-ap \
    && useradd --system --no-create-home thermoshift

# config/ (physics.yaml + controller.yaml) viene montato in /app/config (read-only)
WORKDIR /app
USER thermoshift
CMD ["python", "-m", "master_ap.main"]
