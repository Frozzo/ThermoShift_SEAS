# ThermoShift DC

Sistema autonomo *self-adaptive* (MAPE-K, Master/Slave) per raffreddamento, gestione igrometrica e bilanciamento dei carichi di un Data Center simulato a tre rack. Tutti i componenti sono in Python e containerizzati con Docker Compose.

* Specifica: [thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md](thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md)
* Roadmap di implementazione: [ROADMAP.md](ROADMAP.md)

## Prerequisiti

* WSL2 installato: da PowerShell **come amministratore** `wsl --install --no-distribution`, poi riavvio di Windows
* Docker Desktop (backend WSL2), **avviato** (icona della balena verde, `docker info` senza errori)
* Python locale opzionale (solo per l'IDE): tutto, test inclusi, gira nei container

## Avvio rapido

```powershell
Copy-Item .env.example .env      # opzionale: tutte le variabili hanno un default
docker compose up -d
docker compose ps                # mosquitto deve risultare "healthy"
```

## Verifica del broker MQTT

```powershell
# terminale 1: ascolta tutti i topic del progetto
docker compose exec mosquitto mosquitto_sub -t 'thermoshift/#' -v

# terminale 2: pubblica un messaggio di prova
docker compose exec mosquitto mosquitto_pub -t thermoshift/test -m 'hello'
```

Il terminale 1 deve stampare `thermoshift/test hello`.

## Test

```powershell
docker compose --profile test run --rm tests            # esegue tutti i test (pytest)
docker compose --profile test build tests               # solo se cambiano le dipendenze
```

## Servizi

| Servizio | Porta host | Stato |
| :--- | :--- | :--- |
| `mosquitto` | 1883 | ✅ step 1.0 |
| `sim-datacenter` | — | ✅ step 1.2 |
| `tests` (profilo `test`) | — | ✅ step 1.1 |
| `sim-uncertainty`, `master-ap`, `telegraf`, `influxdb`, `grafana` | — | in arrivo (vedi roadmap) |

Per accelerare la simulazione (es. 10× il tempo reale): `$env:SIM_SPEEDUP="10"; docker compose up -d sim-datacenter`.

## Arresto

```powershell
docker compose down
```
