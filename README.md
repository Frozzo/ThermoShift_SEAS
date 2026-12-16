# ThermoShift DC

Sistema autonomo *self-adaptive* (MAPE-K, Master/Slave) per raffreddamento, gestione igrometrica e bilanciamento dei carichi di un Data Center simulato a tre rack. Tutti i componenti sono in Python e containerizzati con Docker Compose.

* Specifica: [thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md](thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md)
* Roadmap di implementazione: [ROADMAP.md](ROADMAP.md)
* Architettura in linea di principio (chi fa cosa, dati, dove sta il MAPE-K): [docs/architettura.md](docs/architettura.md)
* Dettaglio dei componenti dell'Iterazione 1: [docs/iterazione-1.md](docs/iterazione-1.md)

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

## Test di accettazione (Iterazione 1)

Esegue in sequenza gli scenari `baseline`, `fan_fault` e `stress_test` (accelerati 20×, circa 8 minuti in tutto) e poi verifica i criteri di accettazione sui dati in InfluxDB:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_acceptance.ps1
```

Alla fine i servizi tornano alla configurazione di default. I run restano in InfluxDB con `run_id` `acc-<data-ora>-<scenario>` e si possono rivedere in Grafana dal menu **Run**.

## Servizi

| Servizio | Porta host | Stato |
| :--- | :--- | :--- |
| `mosquitto` | 1883 | ✅ step 1.0 |
| `sim-datacenter` | — | ✅ step 1.2 |
| `sim-uncertainty` | — | ✅ step 1.4 |
| `influxdb` | 8086 → http://localhost:8086 (`admin` / `thermoshift-dev`) | ✅ step 1.3 |
| `telegraf` | — | ✅ step 1.3 |
| `grafana` | 3000 → http://localhost:3000 (vista senza login; admin: `admin` / `thermoshift`) | ✅ step 1.3 |
| `tests` (profilo `test`) | — | ✅ step 1.1 |
| `master-ap` | — | ✅ step 1.5 (baseline reattiva; Analyze e fallback in arrivo) |

Le credenziali sono **solo di sviluppo** e si cambiano in `.env`. Il token InfluxDB viene impostato solo al primo avvio: per cambiarlo serve `docker compose down -v`, che cancella i dati.

## Eseguire uno scenario

Gli scenari sono in [config/scenarios/](config/scenarios/) (`baseline`, `fan_fault`, `stress_test`). Esempio: guasto ventola, accelerato 20×, con un run_id dedicato:

```powershell
$env:SCENARIO="fan_fault"; $env:SIM_SPEEDUP="20"; $env:RUN_ID="prova-guasto"
docker compose up -d --force-recreate sim-datacenter sim-uncertainty master-ap
```

I tre servizi vanno ricreati **insieme**: devono condividere lo stesso `run_id` (il Master legge da InfluxDB solo i dati del suo run) e partire nello stesso momento, altrimenti il simulatore avanza senza disturbi né controllo. Se lo stack è spento, avvia prima l'infrastruttura con `docker compose up -d mosquitto influxdb telegraf grafana`.

In Grafana seleziona il run dal menu **Run**. Per tornare ai valori predefiniti, apri un nuovo terminale (o `Remove-Item Env:SCENARIO, Env:SIM_SPEEDUP, Env:RUN_ID`) e ripeti `docker compose up -d --force-recreate sim-datacenter sim-uncertainty master-ap`.

## Arresto

```powershell
docker compose down
```
