# sim-datacenter: Plant fisico + Slave locali (Probe/Effector) — Spec §6.1
# Build context = radice del repository (serve shared/thermoshift_core).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY shared/thermoshift_core /opt/src/thermoshift_core
COPY sim-datacenter /opt/src/sim-datacenter
RUN pip install /opt/src/thermoshift_core /opt/src/sim-datacenter \
    && useradd --system --no-create-home thermoshift

# config/physics.yaml viene montato in /app/config (volume read-only nel compose)
WORKDIR /app
USER thermoshift
CMD ["python", "-m", "sim_datacenter.main"]
