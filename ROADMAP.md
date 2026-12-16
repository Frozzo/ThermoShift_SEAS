# ThermoShift DC — Roadmap di Implementazione

Roadmap incrementale per realizzare ThermoShift DC come descritto in
[thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md](thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md)
(d'ora in poi *Spec*).

---

## 0. Come usare questa roadmap

* **Uno step = un commit.** Ogni step è piccolo, si costruisce e si testa da solo. Il messaggio di commit suggerito segue [Conventional Commits](https://www.conventionalcommits.org/) (`feat`, `fix`, `test`, `docs`, `chore`, `refactor`).
* **Un'iterazione = un tag.** A fine iterazione c'è un test di accettazione end-to-end. Se passa, si crea il tag (`v0.1.0`, `v0.2.0`, `v1.0.0`).
* **Definition of Done di ogni step:**
  1. `docker compose build` termina senza errori;
  2. i test indicati nella sezione *Come testare* passano;
  3. se lo step ha introdotto convenzioni, topic o parametri nuovi, la Spec e/o questa roadmap sono aggiornate;
  4. la casella dello step in questa roadmap è spuntata (`[x]`).
* **Progressività.** Ogni iterazione parte da un sistema che funziona e lo arricchisce. Non si lascia codice "morto" in attesa di step futuri: si implementa la versione più semplice che chiude il ciclo e la si raffina dopo.
* **Punti aperti.** Le decisioni che richiedono un confronto sono raccolte nella [Sezione 6](#6-punti-aperti-da-decidere-insieme) e richiamate negli step con l'etichetta **[P#]**. Vanno chiusi prima di iniziare lo step che li cita.

### Le tre iterazioni a colpo d'occhio

| Iterazione | Tema | Risultato verificabile | Tag |
| :--- | :--- | :--- | :--- |
| **1 — Fondamenta e loop chiuso sicuro** ✅ COMPLETATA | Infrastruttura Docker, modello fisico condiviso, simulatore con Slave, Knowledge, Master con baseline reattiva, Analyze di base, fallback di emergenza | Il DC simulato resta sotto i 35 °C e nella fascia 20–80 % RH in scenario nominale e con guasto ventola, tutto visibile in Grafana | `v0.1.0` ✅ |
| **2 — Planner predittivo e utility** | Spazio delle azioni, modello *what-if* vettoriale, filtro Hard Goals, Utility Function, Analyze completo (umidità, free cooling), Load Balancer con migrazioni | Il Planner sceglie il piano a utilità massima, usa il free cooling quando conviene e gestisce picchi e criticità igrometriche | `v0.2.0` |
| **3 — Robustezza, monitoraggio adattivo e benchmarking** | Campionamento adattivo, scenari riproducibili, KPI della Sezione 7, confronto baseline vs Planner, tuning, hardening | Report comparativo con KPI su tutti gli scenari; sistema pronto per la consegna | `v1.0.0` |

---

## 1. Decisioni architetturali consolidate

| Tema | Decisione | Motivazione |
| :--- | :--- | :--- |
| Linguaggio | **Python 3.12** per tutti i componenti applicativi | Coerenza, un solo toolchain, NumPy/SciPy per calcolo vettoriale e regressioni |
| Modello fisico | **Libreria condivisa `thermoshift_core`** installata in `sim-datacenter` e `master-ap` | *Single Source of Truth*: simulatore e modello predittivo del Planner usano le stesse equazioni e gli stessi parametri |
| Calcolo | Equazioni NumPy *broadcastable* | La stessa funzione `step()` fa avanzare 1 stato (simulatore) o N piani candidati in un colpo (Planner) |
| Struttura Master | `dataclasses` tipizzate + **Strategy Pattern** (`ControlStrategy`) | Baseline reattiva e Planner a utility sono intercambiabili da variabile d'ambiente, a parità di infrastruttura (necessario per la Sezione 7) |
| Container Master | **Un solo container `master-ap`** con package `analyze/`, `plan/`, `execute/` separati | Come da Spec §6.1. La separazione in container distinti è un'evoluzione futura (Sezione 7 di questa roadmap) |
| Broker | Eclipse Mosquitto 2.x | Da Spec |
| Knowledge | **InfluxDB 2.7** (Flux) + Telegraf `mqtt_consumer` | Da Spec; versione stabile e ben supportata da Telegraf/Grafana |
| Dashboard | Grafana con **provisioning as code** (datasource e dashboard JSON versionati) | `docker compose up` dà subito una dashboard funzionante, senza configurazioni manuali |
| Test | **pytest eseguito dentro Docker** (servizio `tests`, profilo compose `test`) | Sulla macchina di sviluppo non c'è Python: i test devono girare ovunque ci sia Docker |
| Unità di misura | Grandezze fisiche in unità fisiche (°C, %RH, kW, job/s); **comandi e utilizzi normalizzati in [0, 1]** (`f_cpu`, `v_fan`, `p_comp`, `v_crac`, `u_hum`, `u_dehum`, `a_fc`, `U_i`, pesi di routing) | Elimina le ambiguità %/frazione nelle equazioni (es. $\alpha_i \cdot U_i \cdot f_{cpu,i}$). Grafana mostra in % dove serve |
| Identificazione run | Ogni messaggio contiene `run_id` e `sim_time` | Permette di confrontare run e strategie diverse nello stesso InfluxDB (fondamentale per l'iterazione 3, introdotto da subito per non doverlo aggiungere dopo) |

### Struttura target del repository

```text
ThermoShift_SEAS/
├── docker-compose.yml
├── .env.example                    # token Influx, strategia, scenario, seed, Δt...
├── config/
│   ├── physics.yaml                # coefficienti τ, α, β, γ, η, capacità, potenze di targa
│   ├── controller.yaml             # soglie, isteresi, pesi utility w1..w3, periodi di controllo
│   └── scenarios/                  # baseline.yaml, heatwave_peak.yaml, humidity_critical.yaml, fan_fault.yaml
├── shared/thermoshift_core/        # LIBRERIA CONDIVISA (pip install)
│   ├── pyproject.toml
│   ├── src/thermoshift_core/
│   │   ├── models.py               # dataclass: RackState, RoomState, PlantState, Disturbances, ControlVector
│   │   ├── params.py               # physics.yaml → PhysicsParams (frozen dataclass)
│   │   ├── physics.py              # step() vettoriale: dinamica termica + igrometrica (Spec §1.2)
│   │   ├── workload.py             # modello a fluido di code, servizio e job scartati
│   │   ├── power.py                # potenza server/ventole/CRAC, PUE
│   │   ├── topics.py               # costanti dei topic MQTT (Spec §2.2)
│   │   └── messaging.py            # factory client paho-mqtt (riconnessione), (de)serializzazione JSON
│   └── tests/
├── sim-datacenter/                 # PLANT + SLAVE (Monitor/Execute locali)
│   ├── Dockerfile
│   ├── src/sim_datacenter/
│   │   ├── main.py
│   │   ├── plant.py                # stato globale, integrazione a passi Δt
│   │   └── slaves/                 # base.py, rack.py, crac.py, freecooling.py, loadbalancer.py
│   └── tests/
├── sim-uncertainty/                # DISTURBI: traffico, meteo, guasti
│   ├── Dockerfile
│   ├── src/sim_uncertainty/        # main.py, profiles.py, scenario.py
│   └── tests/
├── master-ap/                      # AUTONOMIC MASTER (Analyze + Plan)
│   ├── Dockerfile
│   ├── src/master_ap/
│   │   ├── main.py                 # ciclo MAPE periodico
│   │   ├── knowledge/              # InfluxReader (query Flux) → KnowledgeSnapshot
│   │   ├── analyze/                # trends.py, horizon.py, anomaly.py, freecooling.py, humidity.py
│   │   ├── plan/                   # strategy.py (ABC), reactive.py, fallback.py, action_space.py,
│   │   │                           # predictor.py, goals.py, utility.py, utility_planner.py
│   │   └── execute/                # dispatcher.py: ControlPlan → comandi MQTT verso gli Slave
│   └── tests/
├── mosquitto/config/mosquitto.conf
├── telegraf/telegraf.conf
├── influxdb/init/                  # script di creazione bucket aggiuntivi
├── grafana/
│   ├── provisioning/datasources/influxdb.yml
│   ├── provisioning/dashboards/dashboards.yml
│   └── dashboards/thermoshift.json
├── tests/                          # Dockerfile del servizio `tests` + test di integrazione
├── tools/                          # (iter. 3) kpi/, benchmark/
└── docs/                           # diagrammi, report di benchmark
```

### Flusso dei dati (riferimento per tutti gli step)

```text
 sim-uncertainty ──(thermoshift/sim/disturbances, thermoshift/sim/faults)──┐   [topic interni alla simulazione,
                                                                            │    il Master NON li sottoscrive]
                                                                            ▼
                                       ┌──────────── sim-datacenter ────────────┐
                                       │  Plant (thermoshift_core.physics)      │
                                       │  Slave: LB, Rack1..3, CRAC, FreeCool   │
                                       │   Probe ─► telemetry   Effector ◄─ cmd │
                                       └──────┬───────────────────────▲─────────┘
                        thermoshift/telemetry/#│                       │thermoshift/commands/#
                                               ▼                       │
                                          mosquitto ◄───────────────────┤
                                               │                       │
                                   telegraf ◄──┘ (telemetry, events,    │
                                       │          analysis, adaptation) │
                                       ▼                                │
                                   influxdb  ──► grafana                │
                                       │ (query Flux)                   │
                                       ▼                                │
                     master-ap: Knowledge ► Analyze ► Plan(Strategy) ► Dispatcher
                                         └► events/symptoms, alerts/safety, analysis/*, adaptation/*
```

---

## 2. ITERAZIONE 1 — Fondamenta e loop chiuso sicuro (`v0.1.0`)

**Obiettivo:** avere un loop MAPE-K completo, anche se semplice, che mantiene il Data Center simulato in sicurezza. Questa iterazione contiene le parti più critiche: modello fisico, contratti MQTT, pipeline della Knowledge, baseline reattiva (che resta come termine di confronto per la Sezione 7), diagnostica guasti e fallback di emergenza.

### Step 1.0 — Ambiente di sviluppo e scheletro del repository
- [x] **Cosa implementa**
  - Prerequisiti: Docker Desktop (backend WSL2) installato e **avviato**, con `docker`/`docker compose` disponibili nel PATH (dopo l'installazione va riavviato VS Code). Python locale (3.15 sulla macchina di sviluppo) è opzionale e serve solo all'IDE; i container usano l'immagine `python:3.12-slim`, quindi il codice deve restare compatibile con 3.12.
  - Struttura delle cartelle (vuote, con `.gitkeep`), `.gitignore` (Python, `.env`, dati dei volumi), `.env.example`, `README.md` con istruzioni di avvio.
  - `docker-compose.yml` con il solo servizio `mosquitto` e la sua `mosquitto.conf` (listener 1883, `allow_anonymous true` solo per sviluppo, persistence off).
- **Spiegazione:** il broker è il "sistema nervoso" dell'architettura External (Spec §3): tutti i componenti parlano solo tramite topic, quindi è il primo servizio da avere.
- **Come testare**
  ```powershell
  docker compose version
  docker compose up -d mosquitto
  # terminale 1
  docker compose exec mosquitto mosquitto_sub -t 'thermoshift/#' -v
  # terminale 2
  docker compose exec mosquitto mosquitto_pub -t thermoshift/test -m 'hello'
  ```
  ✅ Il terminale 1 stampa `thermoshift/test hello`.
- **Commit:** `chore: repository skeleton and mosquitto broker`

### Step 1.1 — Libreria condivisa `thermoshift_core`: modelli e fisica
- [x] **Prerequisiti:** **[P1]**, **[P2]** e **[P9]** chiusi (Spec §1.2–1.3).
- [x] **Cosa implementa**
  - `models.py`: dataclass `PlantState` (stato dei 3 rack e della sala in un unico oggetto), `Disturbances`, `ControlVector`, con metodi `to_arrays()`/`from_arrays()` verso le controparti vettoriali `PlantArrays`, `DisturbanceArrays`, `ControlArrays`.
  - `params.py` + `config/physics.yaml`: coefficienti $\tau_i, \tau_{rh}, \alpha_i, \beta_i, \gamma_{crac}, \gamma_{fc}, \eta_{fc}, \eta_{hum}, \eta_{dehum}$ diversi per i 3 rack eterogenei, più capacità e potenze di targa. Caricati in una `PhysicsParams` immutabile, con validazione (valori positivi, $\Delta t / \tau < 1$ per la stabilità numerica).
  - `physics.py`: `thermal_step()` e `humidity_step()` (Spec §1.2), scritte in NumPy in modo che accettino sia scalari sia array di forma `(N_piani, 3)`. Clipping fisico dei risultati (RH in [0, 100]).
  - `workload.py`: modello a fluido delle code (vedi **[P2]**). Arrivi per rack $\lambda_i = w_{r,i}\lambda_{in}$, capacità $\mu_i \cdot f_{cpu,i}$, coda $Q_i$, utilizzo $U_i$, job scartati oltre $Q_{max}$.
  - `power.py`: potenza dei server (idle + dinamica), delle ventole ($\propto v^3$), di compressore, ventilatori CRAC e umidificazione/deumidificazione; poi $P_{tot}$ e PUE $= P_{tot}/P_{IT}$.
  - `topics.py`: tutte le stringhe dei topic della Spec §2.2 più i topic interni `thermoshift/sim/*`.
  - Servizio compose `tests` (profilo `test`) con `tests/Dockerfile`, che installa la libreria ed esegue pytest.
- **Spiegazione:** è il cuore del progetto e il pezzo più critico. Se le equazioni sono sbagliate, sia il simulatore sia il Planner sbagliano allo stesso modo. Per questo vanno coperte da test di proprietà fisiche e non da semplici "snapshot".
- **Come testare** — `docker compose --profile test run --rm tests pytest shared -v`
  - ✅ *Equilibrio:* con carico nullo, ventole e CRAC spenti e serrande chiuse, $T_{in}$ resta costante.
  - ✅ *Monotonia:* aumentando $U_i$ a parità di tutto il resto, $T_{in,i}(k+1)$ cresce; aumentando $p_{comp}$, diminuisce.
  - ✅ *Free cooling:* con $a_{fc}=1$ e nessun altro attuatore, $T_{in}$ converge verso $T_{ext}$ e $RH_{in}$ converge verso $RH_{ext}$.
  - ✅ *Ventola guasta:* con $F_{ok,i}=0$ il termine $\beta_i v_{fan,i}$ è nullo.
  - ✅ *Limite di mandata (P1, P9):* con CRAC e ventole al 100 %, carico nullo e serrande chiuse, $T_{in}$ converge a $T_{mandata}$ e non scende sotto di essa.
  - ✅ *Interblocco igrostatico (P2):* con $RH_{in} \in [40, 55]$ e $u_{hum} = u_{dehum} = 1$ comandati, $RH_{in}$ non cambia per effetto del CRAC e $P_{hum} = P_{dehum} = 0$; fuori banda il consumo è proporzionale al comando.
  - ✅ *Vettorizzazione:* `step()` su un array di N piani dà gli stessi risultati di N chiamate scalari.
  - ✅ *Code:* la conservazione dei job vale (arrivati = serviti + in coda + scartati).
- **Commit:** `feat(core): shared physics, workload and power models with tests`

### Step 1.2 — `sim-datacenter`: Plant e Slave (Probe/Effector)
- [x] **Prerequisiti:** **[P3]** chiuso (Spec §6.2).
- [x] **Cosa implementa** (in aggiunta: `FacilityMeterSlave`, sonda di sola lettura su `telemetry/facility` con $P_{IT}$, $P_{cool}$, $P_{tot}$, PUE)
  - `plant.py`: tiene lo `PlantState` e a ogni tick applica `thermoshift_core.physics` con i comandi correnti e i disturbi correnti. In questo step i disturbi sono costanti da `.env`.
  - `slaves/`: una classe base `Slave` con due responsabilità:
    - **Probe (Monitor locale):** pubblica la telemetria JSON sul proprio topic (`getRackTelemetry`, `getCracStatus`, `getOutdoorEnvironment`, `getWorkloadMetrics`);
    - **Effector (Execute locale):** sottoscrive `thermoshift/commands/<risorsa>`, valida il payload (clamp in [0, 1], rinormalizzazione $\sum w = 1$, rifiuto di campi sconosciuti) e applica il comando al Plant. Pubblica l'esito (`ack`/`rejected`) nella telemetria.
  - Sottoclassi `RackSlave` (×3), `CracSlave`, `FreeCoolingSlave`, `LoadBalancerSlave` (in questo step solo `setRoutingWeights`).
  - Payload di esempio (`thermoshift/telemetry/rack/2`):
    ```json
    {"run_id": "dev", "sim_time": 1250.0, "rack_id": 2, "t_in": 24.8, "t_out": 37.1,
     "cpu_util": 0.63, "queue_len": 4.0, "fan_rpm": 4100, "fan_ok": 1,
     "f_cpu": 1.0, "v_fan": 0.6, "power_kw": 3.4}
    ```
- **Spiegazione:** qui si realizza il lato *Slave* del pattern Hybrid Master/Slave (Spec §3). Gli Slave non decidono nulla: osservano ed eseguono. La validazione negli Effector è la prima linea di difesa contro comandi malformati.
- **Come testare**
  - Unit test: `docker compose --profile test run --rm tests pytest sim-datacenter -v` (validazione dei comandi, rinormalizzazione dei pesi, clamp).
  - Integrazione:
    ```powershell
    docker compose up -d mosquitto sim-datacenter
    docker compose exec mosquitto mosquitto_sub -t 'thermoshift/telemetry/#' -v
    docker compose exec mosquitto mosquitto_pub -t thermoshift/commands/crac -m '{"p_comp":1.0,"v_crac":1.0,"u_hum":0,"u_dehum":0}'
    ```
  - ✅ Telemetria periodica da tutti e 6 gli Slave. Dopo il comando, $T_{in}$ dei rack scende nei tick successivi. Un payload invalido (`"p_comp": 7`) viene limitato a 1.0 e segnalato nei log.
- **Commit:** `feat(sim): plant loop and local slaves with probe/effector over MQTT`

### Step 1.3 — Knowledge: Telegraf → InfluxDB → Grafana
- [x] **Prerequisiti:** **[P5]** chiuso (Spec §2.2).
- [x] **Cosa implementa** (in aggiunta: riga di indicatori con $T_{in}$ massima, $RH_{in}$, $P_{tot}$ e PUE, e `tests/test_infrastructure.py` per la coerenza tra codice e configurazione)
  - `influxdb:2.7` con setup automatico (`DOCKER_INFLUXDB_INIT_*`: org, bucket `telemetry`, token admin da `.env`). Uno script in `influxdb/init/` crea i bucket `analysis` (Metrics & Scores) e `adaptation` (Adaptation Data Model), corrispondenti ai tre livelli della Spec §2.2.
  - `telegraf.conf`: input `mqtt_consumer` + parser `json_v2`, con `topic_parsing` per estrarre `resource` e `rack_id` come tag. Output `influxdb_v2` con routing verso il bucket corretto in base al topic. `flush_interval = "1s"`.
  - Grafana con datasource Flux e dashboard provisionate. Primo pannello: §6.3 punto 1 ($T_{in,1..3}$, $T_{ext}$ con soglia a 35 °C; $RH_{in}$, $RH_{ext}$ con bande 40–55 % e 20/80 %).
- **Spiegazione:** la Knowledge della Spec è una pipeline e non un singolo processo. Gli Slave non conoscono InfluxDB e il Master non scrive sul DB direttamente: ogni componente fa una cosa sola.
- **Come testare**
  - `docker compose up -d` e poi InfluxDB UI su `http://localhost:8086`, *Data Explorer*, bucket `telemetry`: ✅ measurement `rack` con tag `rack_id=1..3`.
  - Grafana su `http://localhost:3000`: ✅ il pannello termo-igrometrico si aggiorna in tempo reale. Inviando di nuovo il comando CRAC dello step 1.2, si vede la discesa delle temperature.
- **Commit:** `feat(knowledge): telegraf ingestion, influxdb buckets and provisioned grafana`

### Step 1.4 — `sim-uncertainty`: disturbi base e iniezione guasti
- [x] **Prerequisiti:** **[P8]** chiuso (Spec §6.2).
- [x] **Cosa implementa** (in aggiunta: sincronizzazione sul clock simulato `thermoshift/sim/clock` al posto di un periodo proprio; segnali con gradini e deriva lenta, già pronti per gli scenari dello step 2.7; bucket *ground truth* `simulation` per i KPI)
  - `profiles.py`: profilo meteo diurno sinusoidale ($T_{ext}$, $RH_{ext}$ in controfase) con rumore gaussiano; traffico $\lambda_{in}$ stazionario con rumore e seed riproducibile.
  - `scenario.py` + `config/scenarios/baseline.yaml` e `fan_fault.yaml`: uno scenario è una sequenza temporale di profili ed eventi (es. `at: 600s, fault: {rack: 2, mode: silent}`).
  - Pubblica su `thermoshift/sim/disturbances` e `thermoshift/sim/faults`. `sim-datacenter` li riceve e smette di usare i disturbi costanti.
- **Spiegazione:** i disturbi $d(k)$ sono esogeni (Spec §1.1). Arrivano al Plant su topic *interni alla simulazione* che il Master non legge. Il Master li conosce solo tramite le Probe, come avverrebbe in un DC reale.
- **Come testare**
  - Unit test dei profili (periodicità, limiti fisici, riproducibilità a parità di seed).
  - ✅ In Grafana $T_{ext}$/$RH_{ext}$ oscillano. Con `SCENARIO=fan_fault`, al tempo previsto il rack 2 smette di ricevere raffreddamento dalla ventola e la sua temperatura sale (in assenza di un controllore, cosa voluta in questo step).
- **Commit:** `feat(uncertainty): weather/traffic profiles and fan fault injection`

### Step 1.5 — `master-ap`: scheletro MAPE, Knowledge reader e baseline reattiva
- [x] **Prerequisiti:** **[P4]** chiuso (Spec §3).
- [x] **Cosa implementa** (in aggiunta: ritmo delle decisioni sul tempo simulato osservato; baseline senza stato con isteresi e bande morte anti-thrashing su serrande e routing; `config/controller.yaml`; riga Grafana "Decisioni del Master")
  - `knowledge/influx_reader.py`: query Flux dell'ultimo stato per risorsa e delle finestre storiche, poi costruzione di una `KnowledgeSnapshot` (dataclass). Gestisce dati mancanti o vecchi (staleness).
  - `plan/strategy.py`: classe astratta `ControlStrategy.decide(snapshot, analysis) -> ControlPlan`.
  - `plan/reactive.py`: **`ReactiveThresholdStrategy`**, la baseline a soglie fisse richiesta dalla Spec §7:
    - $p_{comp}$, $v_{crac}$ e $v_{fan,i}$ a gradini su $\max_i T_{in,i}$ e su $T_{in,i}$;
    - serrande aperte solo se $T_{ext} < \min_i T_{in,i} - \Delta$ e $RH_{ext}$ in una fascia accettabile;
    - umidificatore e deumidificatore con l'isteresi della Spec §4.1;
    - pesi di routing proporzionali al margine $(35 - T_{in,i})$, nulli se $F_{ok,i}=0$.
  - `execute/dispatcher.py`: traduce il `ControlPlan` in comandi per risorsa e pubblica **solo i comandi cambiati** (meno traffico, prepara la metrica di stabilità).
  - `main.py`: ciclo periodico *read Knowledge → Analyze (per ora vuoto) → Plan → dispatch*, con strategia scelta tramite `MASTER_STRATEGY=reactive`. Ogni decisione è pubblicata su `thermoshift/adaptation/plan` (bucket `adaptation`).
- **Spiegazione:** prima di costruire il Planner sofisticato serve un loop chiuso che funzioni. La baseline reattiva svolge tre ruoli: valida l'infrastruttura end-to-end, è la base del fallback di emergenza e diventa il termine di confronto del benchmark.
- **Come testare**
  - Unit test di `ReactiveThresholdStrategy` con snapshot sintetici (rack caldo → $p_{comp}$ alto; RH al 38 % e aria esterna secca → serrande chiuse e umidificatore acceso; ventola guasta → peso nullo).
  - Integrazione: `docker compose up -d` con `SCENARIO=baseline`. ✅ Dopo 10 minuti tutte le $T_{in,i} < 35$ °C e $RH_{in}$ in 20–80 %. In Grafana i comandi del Master compaiono nel bucket `adaptation`.
- **Commit:** `feat(master): MAPE loop skeleton, influx knowledge reader and reactive baseline strategy`

### Step 1.6 — Analyze v1: trend termici, disaster horizon e diagnostica ventole
- [x] **Cosa implementa** (correzione emersa dalla verifica: il rack con ventola guasta è escluso dal routing **nei limiti della capacità residua**, per non violare l'Hard Goal 2, Spec §4.1; boost delle ventole sane)
  - `analyze/trends.py`: $\frac{dT_{in,i}}{dt}$ tramite regressione lineare (`scipy.stats.linregress`) su una finestra mobile di W campioni, con pendenza, $R^2$ e numero di campioni.
  - `analyze/horizon.py`: $DH_{T,i} = (35 - T_{in,i}) / (dT/dt)$ solo se la pendenza è positiva e significativa, altrimenti `inf`.
  - `analyze/anomaly.py`: diagnostica di coerenza delle ventole (Spec §4.2), che confronta RPM attesi (da $v_{fan,i}$) e misurati e l'incremento termico rispetto al carico $U_i$. Restituisce `fan_suspect`/`fan_failed` con un livello di confidenza, così da gestire anche i guasti *silent* di **[P8]**.
  - Pubblicazione di `Symptom` su `thermoshift/events/symptoms` (es. `THERMAL_RISE`, `FAN_ANOMALY`) e di `Alert` su `thermoshift/alerts/safety` (es. $DH_T < H_{crit}$, $T_{in} \ge 33$ °C). Pubblicazione delle metriche derivate su `thermoshift/analysis/metrics` (bucket `analysis`).
  - La baseline reattiva usa i sintomi: una ventola sospetta porta il peso di routing a zero e alza le ventole degli altri rack.
- **Spiegazione:** qui il sistema diventa *proattivo* in forma minima. Il disaster horizon dice *quanto tempo resta* prima della violazione, non solo *se* c'è violazione. La diagnostica di coerenza serve perché un flag di guasto non è sempre affidabile.
- **Come testare**
  - Unit test: serie sintetica lineare → pendenza esatta; serie piatta → `DH = inf`; RPM a 0 con $v_{fan}=0.8$ → `FAN_ANOMALY`.
  - Integrazione con `SCENARIO=fan_fault` (mode `silent`): ✅ il sintomo `FAN_ANOMALY` sul rack giusto compare entro K cicli dal guasto (annotare K: è la prima misura di *Failure Avoidance*). ✅ Il rack guasto viene escluso dal routing nei limiti della capacità residua (peso 0 se i rack sani bastano, altrimenti solo l'eccedenza; 0 job scartati). **Misurato: K = 1 ciclo, rilevamento in 10 s simulati.**
- **Commit:** `feat(analyze): thermal trend regression, disaster horizon and fan coherence diagnostics`

### Step 1.7 — Fallback *Safety-First* e test di accettazione dell'iterazione 1
- [x] **Cosa implementa** (✅ accettazione superata il 2026-12-15, run `acc-3`; orchestratore `tools/run_acceptance.ps1`; il throttling è scelto simulando i livelli candidati col modello fisico condiviso. Limite noto: in `stress_test` 1473 job scartati durante l'emergenza, termine di confronto per l'Iterazione 2)
  - `plan/fallback.py`: `SafetyFirstFallback` (Spec §5.1), che porta compressore e ventilatori al 100 %, chiude le serrande se le condizioni esterne sono sfavorevoli, attiva umidificatore o deumidificatore al 100 % vicino ai limiti critici e applica il *CPU throttling* sui rack più caldi.
  - Realizzato come *decorator* di `ControlStrategy` (`SafeStrategy(inner)`): se arriva un `Alert` critico, scavalca la strategia interna. Nell'iterazione 2 scatterà anche quando $\mathcal{A}_{safe} = \emptyset$.
  - Uscita dall'emergenza con isteresi: si richiedono M cicli consecutivi senza alert critici, per evitare il *chattering*. Ogni attivazione è loggata nel bucket `adaptation` con il campo `emergency=true`.
  - Uno scenario di stress `config/scenarios/stress_test.yaml` (ventola guasta più traffico alto) e un test di integrazione automatico in `tests/integration/test_iteration1.py`, che avvia lo stack, attende N minuti simulati e interroga InfluxDB.
- **Spiegazione:** gli Hard Goals sono inviolabili. Questo componente garantisce un comportamento sicuro anche quando la strategia "intelligente" non trova soluzioni o sbaglia.
- **Come testare — accettazione Iterazione 1**
  ```powershell
  powershell -ExecutionPolicy Bypass -File tools\run_acceptance.ps1   # esegue i 3 scenari e poi pytest tests/integration
  ```
  - ✅ Scenario `baseline`: 0 campioni con $T_{in,i} \ge 35$ °C, 0 campioni con RH fuori da 20–80 %.
  - ✅ Scenario `fan_fault`: guasto rilevato, nessuna violazione termica, rack guasto escluso dal routing nei limiti della capacità residua, 0 job scartati.
  - ✅ Scenario `stress_test`: almeno un'attivazione del fallback, poi rientro in modalità normale.
  - ✅ Grafana mostra stato fisico, comandi ed eventi di emergenza.
- **Commit:** `feat(plan): safety-first fallback decorator and iteration 1 acceptance tests`
- **Tag:** `git tag v0.1.0`

---

## 3. ITERAZIONE 2 — Planner predittivo e Utility Function (`v0.2.0`)

**Obiettivo:** sostituire la baseline con il Planner ibrido della Spec §5 (modello + goals + utility + regole), completare Analyze con la parte igrometrica e il free cooling, e rendere il Load Balancer completo.

### Step 2.1 — Predictor *what-if* vettoriale
- [ ] **Prerequisiti:** chiudere **[P7]**.
- [ ] **Cosa implementa**
  - `plan/predictor.py`: dato lo stato corrente $x(k)$, una stima dei disturbi $\hat d(k)$ (ultimo valore osservato) e una matrice di N piani candidati, calcola $\hat{x}(k+1 \mid a)$ e $\hat P_{tot}(k+1 \mid a)$ per tutti gli N piani **in un'unica chiamata** a `thermoshift_core.physics.step()`.
  - Opzionale (vedi **[P7]**): rollout su un orizzonte di H passi a comando costante.
- **Spiegazione:** è la *Single Source of Truth* all'opera. Il Planner non ha un "suo" modello: usa esattamente la fisica del simulatore. Con la vettorizzazione si valutano decine di migliaia di piani in pochi millisecondi.
- **Come testare**
  - ✅ *Test di coerenza:* il Predictor applicato a uno stato registrato con il comando realmente eseguito restituisce lo stato misurato al passo successivo, a meno del rumore.
  - ✅ *Benchmark:* tempo di valutazione di 50 000 piani inferiore al periodo di controllo (annotare il valore).
- **Commit:** `feat(plan): vectorized what-if predictor based on shared physics`

### Step 2.2 — Spazio delle azioni $\mathcal{A}$
- [ ] **Prerequisiti:** chiudere **[P6]**.
- [ ] **Cosa implementa**
  - `plan/action_space.py`: genera la griglia discreta dei piani come prodotto cartesiano di livelli configurabili (`controller.yaml`), ad esempio $p_{comp} \in \{0, .25, .5, .75, 1\}$, $a_{fc} \in \{0, .25, .5, .75, 1\}$, modalità igrometrica ∈ {off, hum 50/100 %, dehum 50/100 %}, preset di routing, profili per rack ($f_{cpu}$, $v_{fan}$).
  - Potatura guidata da Analyze: niente piani con serrande aperte se il free cooling è inibito, niente routing verso rack con `FAN_ANOMALY`, niente umidificatore e deumidificatore attivi insieme.
  - Rappresentazione come matrice NumPy `(N, n_controlli)` più una decodifica verso `ControlPlan`.
- **Come testare**
  - ✅ Cardinalità attesa con e senza potatura.
  - ✅ Tutti i piani rispettano i domini ($\sum w = 1$, valori in [0, 1], $u_{hum} \cdot u_{dehum} = 0$).
- **Commit:** `feat(plan): configurable discrete action space with analysis-driven pruning`

### Step 2.3 — Filtro Hard Goals e integrazione con il fallback
- [ ] **Cosa implementa**
  - `plan/goals.py`: maschera booleana vettoriale che scarta i piani con $\hat T_{in,i} \ge 35$, con $\widehat{RH}_{in} \le 20$ o $\ge 80$, oppure con job scartati quando esiste capacità residua (Spec §5.1).
  - Se $\mathcal{A}_{safe} = \emptyset$, si attiva `SafetyFirstFallback`, che sceglie l'azione di emergenza che *minimizza il superamento* tra le varianti di throttling disponibili.
- **Come testare**
  - ✅ Unit test con stati costruiti ad hoc: rack a 34.8 °C → i piani senza raffreddamento vengono scartati; stato impossibile → insieme vuoto e fallback attivato.
- **Commit:** `feat(plan): vectorized hard-goal filter with safety-first fallback on empty set`

### Step 2.4 — Utility Function e `UtilityPlannerStrategy`
- [ ] **Cosa implementa**
  - `plan/utility.py`: $E_{save}$, $M_{safe}$, $C_{stab}$ e $U(a) = w_1 E_{save} + w_2 M_{safe} - w_3 C_{stab}$ (Spec §5.2), vettoriali, con tutti i pesi ($w_{1..3}$, $\alpha_e, \alpha_m, \beta_m, \gamma_m, \alpha_s$) in `controller.yaml` e validati (somma = 1).
  - `plan/utility_planner.py`: `UtilityPlannerStrategy`, pipeline *genera → predici → filtra → valuta → argmax*, avvolta da `SafeStrategy`. Si attiva con `MASTER_STRATEGY=utility`.
  - Adaptation Data Model: per ogni ciclo pubblica sul bucket `adaptation` il piano scelto, $U$ e le sue tre componenti, $|\mathcal{A}|$, $|\mathcal{A}_{safe}|$, il tempo di decisione e il top-3 dei piani. $C_{stab}$ usa il piano del ciclo precedente letto da qui.
- **Spiegazione:** la utility traduce in numeri il compromesso tra energia, sicurezza e stabilità. I pesi sono la "politica operativa" configurabile e verranno tarati nell'iterazione 3.
- **Come testare**
  - ✅ Unit test su ogni termine: piani noti → valori attesi in [0, 1]; a parità di tutto, il piano con meno potenza ha $E_{save}$ maggiore; un cambio brusco ha $C_{stab}$ maggiore.
  - ✅ Integrazione: con `MASTER_STRATEGY=utility` e lo scenario `baseline` il sistema resta sicuro e il consumo medio è **≤** quello della baseline reattiva sullo stesso seed (primo confronto qualitativo).
- **Commit:** `feat(plan): utility function and utility-based planner strategy`

### Step 2.5 — Analyze v2: umidità e convenienza del free cooling
- [ ] **Cosa implementa**
  - `analyze/humidity.py`: deriva $\frac{dRH_{in}}{dt}$ e disaster horizon igrometrico verso l'uscita dalla banda morta (40–55 %) e verso i limiti critici (20/80 %).
  - `analyze/freecooling.py`: $\Delta T_{fc} = \min_i T_{in,i} - T_{ext}$ e $\Delta RH_{fc} = RH_{ext} - RH_{in}$, con un punteggio di convenienza e l'inibizione delle serrande se l'aria esterna allontana $RH_{in}$ dalla banda morta.
  - Logica di isteresi della Spec §4.1, obiettivo 3, come vincolo sul generatore di azioni: dentro la banda morta umidificatore e deumidificatore sono spenti; la prima leva è la serranda, la seconda è hum/dehum oltre le soglie 35/40 % e 55/60 %.
- **Come testare**
  - ✅ Unit test sui casi della Spec §4.1 (RH al 38 % con aria secca, RH al 58 % con aria umida, ecc.).
  - ✅ Integrazione con un mini-scenario "aria esterna umida": la serranda si chiude prima che $RH_{in}$ esca dalla banda.
- **Commit:** `feat(analyze): humidity drift/horizon, free-cooling convenience and RH hysteresis`

### Step 2.6 — Load Balancer completo: code, job scartati e migrazioni
- [ ] **Cosa implementa**
  - `LoadBalancerSlave` con `migrateActiveJobs(src, dst, n)`, metriche della coda globale e contatore dei job scartati.
  - Spazio delle azioni esteso con migrazioni $N_{mig} \in \{0, n_1, n_2\}$ dal rack più caldo o guasto al rack con più margine. $C_{stab}$ ora include $N_{mig}/N_{max}$.
  - Hard Goal 2 (continuità di servizio) pienamente attivo nel filtro.
- **Come testare**
  - ✅ Unit test di conservazione dei job anche con migrazioni.
  - ✅ Scenario `fan_fault`: i task attivi del rack guasto vengono migrati e la sua coda si svuota.
- **Commit:** `feat(lb): job migration effector, global queue metrics and service continuity goal`

### Step 2.7 — Scenari "Picco + Ondata di calore" e "Criticità igrometrica"
- [ ] **Cosa implementa**
  - `config/scenarios/heatwave_peak.yaml`: gradino di $\lambda_{in}$ e $T_{ext}$ elevata. `humidity_critical.yaml`: fasi con $RH_{ext} < 25\%$ e $> 75\%$ (Spec §6.2).
  - Estensione dei test di integrazione con queste due situazioni.
- **Come testare**
  - ✅ `heatwave_peak`: nessuna violazione; il routing si sposta verso i rack con più inerzia o margine; $p_{comp}$ modula invece di saturare.
  - ✅ `humidity_critical`: serrande inibite nelle fasi sfavorevoli; $RH_{in}$ sempre in 20–80 %.
- **Commit:** `feat(uncertainty): heatwave+peak and humidity-critical scenarios`

### Step 2.8 — Dashboard Grafana completa e accettazione dell'iterazione 2
- [ ] **Cosa implementa**
  - I pannelli 2, 3 e 4 della Spec §6.3: carichi e routing con marker di migrazioni e guasti; potenza, PUE istantaneo e medio, serrande e attuatori; andamento di $U(a)$ con la scomposizione $E_{save}/M_{safe}/C_{stab}$, il disaster horizon e il log delle emergenze.
  - Variabili di dashboard `run_id` e `strategy` per filtrare i run.
- **Come testare — accettazione Iterazione 2**
  - ✅ I 4 scenari girano con `MASTER_STRATEGY=utility` senza violazioni degli Hard Goals.
  - ✅ Il free cooling è usato nello scenario `baseline`; nessun *chattering* visibile di umidificatore e deumidificatore.
  - ✅ La dashboard mostra le decisioni del Master e le sue motivazioni (componenti della utility).
- **Commit:** `feat(grafana): complete MAPE-K observability dashboard`
- **Tag:** `git tag v0.2.0`

---

## 4. ITERAZIONE 3 — Robustezza, monitoraggio adattivo e benchmarking (`v1.0.0`)

**Obiettivo:** completare le funzioni avanzate della Spec (campionamento adattivo, pre-aggregazione), misurare il sistema con i KPI della Sezione 7, confrontarlo con la baseline e rendere il progetto solido e ben documentato.

### Step 3.1 — Monitoraggio adattivo negli Slave
- [ ] **Cosa implementa**
  - Pre-aggregazione negli Slave: media, min e max su finestre brevi di tick interni prima della pubblicazione (Spec §4.2).
  - Campionamento adattivo: periodo $\delta_{nom}$ in condizioni normali e $\delta_{fast}$ quando una grandezza entra in una fascia di guardia (es. $T_{in} > 30$ °C, RH fuori da 38–57 %), con isteresi di rientro. La frequenza corrente viene pubblicata nella telemetria.
  - Analyze adattato per gestire campioni non equispaziati (la regressione usa i timestamp reali).
- **Come testare**
  - ✅ Unit test della logica di commutazione.
  - ✅ In Grafana la densità dei punti aumenta vicino alle soglie; il traffico MQTT in condizioni nominali diminuisce (contare i messaggi al minuto prima e dopo).
- **Commit:** `feat(sim): slave-side pre-aggregation and adaptive sampling rate`

### Step 3.2 — Scenari riproducibili e *scenario runner*
- [ ] **Cosa implementa**
  - Ogni run ha `run_id`, `seed`, `scenario`, `strategy` e una durata simulata. Alla fine di uno scenario, `sim-uncertainty` pubblica `thermoshift/sim/control` con `END` e il run si chiude in modo ordinato.
  - Uno script `tools/run_scenario.ps1` (e `.sh`) che avvia lo stack con le variabili giuste, attende la fine e ferma i container.
  - Modalità di simulazione accelerata (vedi **[P3]**) per eseguire run di ore simulate in pochi minuti.
- **Come testare**
  - ✅ Due run con lo stesso seed e la stessa strategia producono serie identiche per i disturbi.
- **Commit:** `feat(tools): reproducible scenario runner with run metadata`

### Step 3.3 — Calcolo dei KPI (Spec §7)
- [ ] **Cosa implementa**
  - `tools/kpi/`: modulo Python, eseguibile nel servizio `tests` o come container `kpi-evaluator`, che legge un `run_id` da InfluxDB e calcola:
    - Homeostasis (% del tempo in sicurezza e % in banda morta, job scartati);
    - energia (kWh, PUE medio);
    - Reaction Time e Time to Adapt;
    - Sensitivity (commutazioni degli attuatori al minuto, numero di migrazioni);
    - Settling Time $t_{s,\epsilon}$ e ISE dopo una perturbazione;
    - tempo di rilevamento dei guasti.
  - I risultati vengono scritti in un bucket `kpi` e in un file JSON/CSV.
- **Come testare**
  - ✅ Unit test di ogni KPI su serie sintetiche con risultato noto (es. un gradino seguito da un esponenziale → settling time atteso).
- **Commit:** `feat(kpi): evaluation of homeostasis, energy, reaction, stability and robustness KPIs`

### Step 3.4 — Benchmark: baseline reattiva vs Planner a utility
- [ ] **Cosa implementa**
  - `tools/benchmark/`: esegue la matrice {4 scenari} × {`reactive`, `utility`} × {S seed}, raccoglie i KPI e genera `docs/benchmark_report.md` con tabelle comparative e una dashboard Grafana di confronto.
- **Come testare**
  - ✅ Il report viene generato in modo completo.
  - ✅ Atteso (da verificare, non da forzare): pari sicurezza, minore energia o PUE e più tempo in banda morta per `utility`.
- **Commit:** `feat(benchmark): automated reactive-vs-utility comparison and report`

### Step 3.5 — Tuning e analisi di sensitività (anti-thrashing)
- [ ] **Cosa implementa**
  - Sweep sui pesi $w_1, w_2, w_3$ e sui parametri di isteresi. Analisi del trade-off tra energia, sicurezza e stabilità, con grafico di Pareto nel report.
  - Scelta e motivazione della configurazione di default in `controller.yaml`.
  - Opzionale: orizzonte predittivo H > 1, se non già introdotto in **[P7]**, e confronto dei risultati.
- **Come testare**
  - ✅ Aumentando $w_3$ diminuisce il numero di commutazioni degli attuatori (KPI Sensitivity), entro limiti di sicurezza invariati.
- **Commit:** `feat(tuning): utility weight sensitivity analysis and default policy`

### Step 3.6 — Hardening, CI e documentazione finale
- [ ] **Cosa implementa**
  - `healthcheck` e `depends_on: condition: service_healthy` nel compose; `restart: unless-stopped`; riconnessione MQTT e retry verso InfluxDB; logging strutturato.
  - Test di resilienza: riavvio di `master-ap` o di `mosquitto` durante un run, con il sistema che riprende e gli Slave che mantengono l'ultimo comando valido.
  - CI con GitHub Actions: build delle immagini e pytest nel container `tests`.
  - README finale (architettura, avvio rapido, scenari, come leggere la dashboard), diagramma architetturale in `docs/` e allineamento della Spec con le scelte effettive.
- **Come testare — accettazione finale**
  - ✅ `git clone` più `docker compose up` su una macchina pulita mostra la dashboard funzionante.
  - ✅ La CI è verde.
  - ✅ Il benchmark viene riprodotto con un solo comando.
- **Commit:** `chore: healthchecks, resilience, CI pipeline and final documentation`
- **Tag:** `git tag v1.0.0`

---

## 5. Riepilogo dei commit

| # | Step | Commit |
| :--- | :--- | :--- |
| 1.0 | Scheletro + broker | `chore: repository skeleton and mosquitto broker` |
| 1.1 | Libreria fisica condivisa | `feat(core): shared physics, workload and power models with tests` |
| 1.2 | Plant + Slave | `feat(sim): plant loop and local slaves with probe/effector over MQTT` |
| 1.3 | Knowledge pipeline | `feat(knowledge): telegraf ingestion, influxdb buckets and provisioned grafana` |
| 1.4 | Disturbi e guasti | `feat(uncertainty): weather/traffic profiles and fan fault injection` |
| 1.5 | Master + baseline | `feat(master): MAPE loop skeleton, influx knowledge reader and reactive baseline strategy` |
| 1.6 | Analyze v1 | `feat(analyze): thermal trend regression, disaster horizon and fan coherence diagnostics` |
| 1.7 | Fallback + accettazione | `feat(plan): safety-first fallback decorator and iteration 1 acceptance tests` → **v0.1.0** |
| 2.1 | Predictor | `feat(plan): vectorized what-if predictor based on shared physics` |
| 2.2 | Action space | `feat(plan): configurable discrete action space with analysis-driven pruning` |
| 2.3 | Hard Goals | `feat(plan): vectorized hard-goal filter with safety-first fallback on empty set` |
| 2.4 | Utility planner | `feat(plan): utility function and utility-based planner strategy` |
| 2.5 | Analyze v2 | `feat(analyze): humidity drift/horizon, free-cooling convenience and RH hysteresis` |
| 2.6 | Load Balancer | `feat(lb): job migration effector, global queue metrics and service continuity goal` |
| 2.7 | Scenari avanzati | `feat(uncertainty): heatwave+peak and humidity-critical scenarios` |
| 2.8 | Dashboard completa | `feat(grafana): complete MAPE-K observability dashboard` → **v0.2.0** |
| 3.1 | Monitoraggio adattivo | `feat(sim): slave-side pre-aggregation and adaptive sampling rate` |
| 3.2 | Scenario runner | `feat(tools): reproducible scenario runner with run metadata` |
| 3.3 | KPI | `feat(kpi): evaluation of homeostasis, energy, reaction, stability and robustness KPIs` |
| 3.4 | Benchmark | `feat(benchmark): automated reactive-vs-utility comparison and report` |
| 3.5 | Tuning | `feat(tuning): utility weight sensitivity analysis and default policy` |
| 3.6 | Hardening + docs | `chore: healthchecks, resilience, CI pipeline and final documentation` → **v1.0.0** |

---

## 6. Punti aperti da decidere insieme

Ogni punto ha una **proposta**: se va bene la confermiamo, altrimenti ne discutiamo prima dello step indicato.

| ID | Step | Questione | Proposta |
| :--- | :--- | :--- | :--- |
| **P1** ✅ | 1.1 | Nella Spec §1.2 il termine CRAC $-\gamma_{crac} \cdot p_{comp} \cdot v_{crac}$ **non dipendeva dalla temperatura**: con il CRAC acceso a lungo $T_{in}$ scendeva senza limite. | **DECISO.** Termine $-\gamma_{crac} \cdot p_{comp} \cdot v_{crac} \cdot \max(0, T_{in,i} - T_{mandata})$, con $T_{mandata}$ **setpoint fisso** del CRAC (non funzione di $p_{comp}$, per non contare due volte la modulazione). Spec §1.2 aggiornata. |
| **P2** ✅ | 1.1 | La Spec non definiva le grandezze derivate: $T_{out,i}$, RPM, $T_{mandata}$, modello delle code e dei job, modello di potenza. | **DECISO.** Spec §1.3: code a fluido, $T_{out,i}$, $RPM_i$, modello di potenza e PUE. **Interblocco igrostatico**: $u^{eff}_{hum}$ e $u^{eff}_{dehum}$ sono nulli in banda morta 40–55 %, quindi in quella fascia umidificatore e deumidificatore hanno effetto e consumo nulli. |
| **P9** ✅ | 1.1 | Anche il termine ventola $-\beta_i \cdot v_{fan,i} \cdot F_{ok,i}$ **non dipendeva dalla temperatura**: un rack scarico ($U_i = 0$) con la ventola accesa si raffreddava senza limite, lo stesso difetto di P1. | **DECISO.** Termine $-\beta_i \cdot v_{fan,i} \cdot F_{ok,i} \cdot \max(0, T_{in,i} - T_{mandata})$: la ventola estrae calore solo convogliando l'aria fredda del CRAC. Spec §1.2 aggiornata. |
| **P3** ✅ | 1.2 | Gestione del tempo: un passo $\Delta t$ simulato vale quanto in tempo reale? | **DECISO.** $\Delta t = 5$ s simulati (`simulation.dt` in `physics.yaml`) e fattore di accelerazione `SIM_SPEEDUP` (1 in sviluppo, 10–60 nei benchmark): un passo ogni $\Delta t$/`SIM_SPEEDUP` secondi reali, con cadenza su orologio monotono. Timestamp InfluxDB in tempo reale; il campo `sim_time` $= k\Delta t$ in ogni messaggio è il riferimento per i KPI. Spec §6.2 aggiornata. |
| **P4** ✅ | 1.5 | Il Master legge lo stato da InfluxDB (come dice la Spec) o direttamente da MQTT? | **DECISO.** **Da InfluxDB** (bucket `telemetry`, filtro `run_id`), coerente con la Knowledge condivisa e con P5; latenza di circa 1 s accettata. Le decisioni sono scandite sul **tempo simulato osservato** (una ogni `period_s` simulati), quindi indipendenti da `SIM_SPEEDUP`. Con dati non aggiornati o incompleti il Master non decide e gli Slave mantengono l'ultimo comando. Spec §3 aggiornata. |
| **P5** ✅ | 1.3 | Come scrive il Master le metriche e i piani (Metrics & Scores, Adaptation)? | **DECISO.** Il Master **pubblica su MQTT** (`thermoshift/analysis/*`, `thermoshift/adaptation/*`) e **Telegraf è l'unico scrittore** di InfluxDB; il Master usa il DB solo in lettura. Instradamento: `telemetry/#` → bucket `telemetry`; `events/#`, `alerts/#`, `analysis/#` → `analysis`; `adaptation/#` → `adaptation`. Spec §2.2 aggiornata (topic, bucket, motivazioni). |
| **P6** | 2.2 | Dimensione di $\mathcal{A}$: il prodotto cartesiano completo di tutti i controlli per 3 rack esplode (milioni di piani). | Profili per rack predefiniti (es. {eco, normal, boost} per la coppia $f_{cpu}, v_{fan}$) e preset di routing, con potatura da Analyze. Obiettivo: circa 10⁴–10⁵ piani, valutabili in meno di 100 ms con NumPy. |
| **P7** | 2.1 | La Spec valuta solo $k+1$. Con inerzie termiche $\tau_i$ grandi, un passo può essere troppo poco per "vedere" l'effetto di un'azione. | Implementare il Predictor con orizzonte H configurabile (rollout a comando costante, H=1 di default come da Spec) e valutare H>1 nello step 3.5. |
| **P8** ✅ | 1.4 | Il guasto ventola è segnalato dal flag $F_{ok}=0$ oppure è "silenzioso"? Se il flag è sempre corretto, la diagnostica di coerenza diventa banale. | **DECISO.** Due modalità: `reported` (ventola bloccata, `fan_ok = 0` pubblicato) e `silent` (ventola bloccata, RPM a 0, ma `fan_ok` resta 1: rilevabile solo dalla diagnostica di coerenza). In entrambe la fisica usa $F_{ok}=0$. Evento `repair` per il ripristino. Spec §6.2 aggiornata, insieme alla sincronizzazione dei disturbi sul clock simulato e al bucket *ground truth* `simulation`. |

---

## 7. Evoluzioni future (fuori dalla roadmap)

* Separare `master-ap` nei container `analyzer` e `planner` (stile progetti di riferimento), comunicanti via `events/symptoms`. La separazione in package fatta nell'iterazione 1 rende il passaggio meccanico.
* Stima dei disturbi futuri (es. previsione di $T_{ext}$ e $\lambda_{in}$) invece dell'ipotesi "persistenza dell'ultimo valore" nel Predictor.
* Autenticazione su Mosquitto e TLS (per ora disabilitati, ambiente di sviluppo).
