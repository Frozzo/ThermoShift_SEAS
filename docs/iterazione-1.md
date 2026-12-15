# Iterazione 1 — Fondamenta e loop chiuso sicuro

> Documento di riferimento dell'Iterazione 1 (tag `v0.1.0`). Descrive **ogni componente**: che cosa fa nel sistema, che cosa esegue concretamente (processo, ciclo, input e output) e come lo si verifica.
> È un documento vivo: a ogni step completato si aggiorna lo **stato** del componente e si sostituiscono le parti "pianificate" con i dettagli effettivi dell'implementazione.

| Riferimenti | |
| :--- | :--- |
| Specifica | [../thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md](../thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md) |
| Roadmap | [../ROADMAP.md](../ROADMAP.md), Sezione 2 |

---

## 1. Obiettivo dell'iterazione

Alla fine dell'Iterazione 1 il sistema realizza un **loop MAPE-K completo e sicuro**, anche se ancora semplice:

* un Data Center simulato a 3 rack evolve secondo il modello fisico della Spec (§1.2–1.3);
* sul Data Center agiscono disturbi esterni: meteo, traffico e guasti alle ventole;
* gli Slave locali osservano (*Probe*) ed eseguono comandi (*Effector*) via MQTT;
* le telemetrie confluiscono nella Knowledge (InfluxDB) e sono visibili in Grafana;
* il Master legge la Knowledge, analizza i trend, rileva i guasti e decide con una **strategia reattiva a soglie**, protetta da un **fallback di emergenza**.

Il *Planner* predittivo con utility function **non** fa parte di questa iterazione (Iterazione 2). La strategia reattiva costruita qui resta nel progetto come baseline di confronto (Spec §7) e come base della modalità di emergenza.

### Stato di avanzamento

| Step | Contenuto | Stato |
| :--- | :--- | :--- |
| 1.0 | Scheletro del repository + broker MQTT | ✅ completato e verificato |
| 1.1 | Libreria condivisa `thermoshift_core` | ✅ completato e verificato (45 test) |
| 1.2 | `sim-datacenter`: Plant e Slave | ⏳ da fare |
| 1.3 | Knowledge: Telegraf → InfluxDB → Grafana | ⏳ da fare |
| 1.4 | `sim-uncertainty`: disturbi e guasti | ⏳ da fare |
| 1.5 | `master-ap`: loop MAPE e baseline reattiva | ⏳ da fare |
| 1.6 | Analyze v1: trend, disaster horizon, diagnostica ventole | ⏳ da fare |
| 1.7 | Fallback Safety-First + test di accettazione | ⏳ da fare |

---

## 2. Vista d'insieme

```mermaid
flowchart LR
    subgraph SIM["Ambiente simulato (Managed System + disturbi)"]
        UNC["sim-uncertainty<br/>meteo · traffico · guasti"]
        subgraph DC["sim-datacenter"]
            PLANT["Plant<br/>(thermoshift_core.physics)"]
            SLV["Slave locali<br/>LB · Rack1..3 · CRAC · FreeCooling<br/>Probe / Effector"]
            PLANT <--> SLV
        end
        UNC -- "thermoshift/sim/*" --> PLANT
    end

    MQ(("mosquitto<br/>broker MQTT"))
    SLV -- "telemetry/#" --> MQ
    MQ -- "commands/#" --> SLV

    subgraph K["Knowledge"]
        TG["telegraf"] --> IDB[("influxdb<br/>telemetry · analysis · adaptation")]
        IDB --> GF["grafana"]
    end
    MQ --> TG

    subgraph M["master-ap (Analyze + Plan)"]
        KR["Knowledge reader"] --> AN["Analyze"] --> PL["Plan<br/>Strategy + SafetyFallback"] --> DSP["Dispatcher"]
    end
    IDB -- "query Flux" --> KR
    AN -- "events/symptoms · alerts/safety · analysis/*" --> MQ
    PL -- "adaptation/*" --> MQ
    DSP -- "commands/#" --> MQ
```

**Come leggerlo:**
* **Monitor ed Execute sono decentralizzati** negli Slave. **Analyze e Plan sono centralizzati** nel Master. È il pattern Hybrid Master/Slave della Spec §3.
* Il Master **non comunica mai direttamente** con il simulatore: legge da InfluxDB e scrive comandi su MQTT. È l'approccio *External* della Spec §3.
* I topic `thermoshift/sim/*` servono solo a "far succedere le cose" nella simulazione. Il Master non li sottoscrive: conosce il mondo solo tramite le Probe, come in un Data Center reale.

---

## 3. Componenti

Per ogni componente sono indicati: **ruolo MAPE-K**, **che cosa fa**, **che cosa esegue**, **input/output**, **configurazione**, **come verificarlo** e **stato**.

### 3.1 `mosquitto` — Message Broker MQTT

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Canale di comunicazione (touchpoint) tra Managed System e Autonomic Manager |
| **Tecnologia** | Immagine ufficiale `eclipse-mosquitto:2.0.20` |
| **Stato** | ✅ Step 1.0 (verificato: container `healthy`, round-trip pub/sub su `thermoshift/test` riuscito) |

**Che cosa fa.** Riceve i messaggi pubblicati dai componenti e li consegna a chi è iscritto al topic corrispondente (*publish/subscribe*). Disaccoppia completamente mittenti e destinatari: uno Slave non sa chi leggerà la sua telemetria, il Master non sa quale processo eseguirà un comando. Grazie a questo disaccoppiamento ogni componente si può fermare, sostituire o riavviare senza toccare gli altri.

**Che cosa esegue.**
* Il processo `mosquitto -c /mosquitto/config/mosquitto.conf`, in ascolto sulla porta TCP **1883**, esposta anche sull'host.
* Configurazione [../mosquitto/config/mosquitto.conf](../mosquitto/config/mosquitto.conf):
  * accesso anonimo, solo per sviluppo;
  * **nessuna persistenza**: i messaggi sono stato "vivo" e lo storico sta in InfluxDB;
  * log su stdout, visibili con `docker compose logs mosquitto`.
* Un **healthcheck** ogni 10 s: si iscrive a `$SYS/broker/uptime` e attende un messaggio entro 3 s. Se ci riesce il container è `healthy`. Gli step successivi useranno questo stato per avviare gli altri servizi solo a broker pronto.

**Gerarchia dei topic** (Spec §2.2 più le estensioni decise in roadmap):

| Topic | Direzione | Contenuto | Introdotto in |
| :--- | :--- | :--- | :--- |
| `thermoshift/telemetry/loadbalancer` | Slave → Knowledge | $\lambda_{in}$, coda globale, pesi correnti | 1.2 |
| `thermoshift/telemetry/rack/{1,2,3}` | Slave → Knowledge | $T_{in}$, $T_{out}$, CPU, $Q_i$, RPM, $F_{ok}$, $f_{cpu}$, $v_{fan}$, kW | 1.2 |
| `thermoshift/telemetry/crac` | Slave → Knowledge | kW, $T_{mandata}$, $RH_{in}$, stato attuatori | 1.2 |
| `thermoshift/telemetry/freecooling` | Slave → Knowledge | $T_{ext}$, $RH_{ext}$, apertura serrande | 1.2 |
| `thermoshift/commands/{loadbalancer, rack/{id}, crac, freecooling}` | Master → Slave | comandi di attuazione (JSON) | 1.2 / 1.5 |
| `thermoshift/events/symptoms` | Analyze → Plan / Knowledge | sintomi (es. `THERMAL_RISE`, `FAN_ANOMALY`) | 1.6 |
| `thermoshift/alerts/safety` | Analyze → Plan / Knowledge | allarmi critici | 1.6 |
| `thermoshift/analysis/metrics` | Master → Knowledge | caratteristiche indotte ($dT/dt$, $DH_T$, ...) | 1.6 |
| `thermoshift/adaptation/plan` | Master → Knowledge | piano deciso, strategia, flag emergenza | 1.5 |
| `thermoshift/sim/disturbances`, `thermoshift/sim/faults` | sim-uncertainty → Plant | disturbi e guasti (**interni alla simulazione**) | 1.4 |

**Verifica.**
```powershell
docker compose up -d
docker compose ps                                                         # mosquitto: healthy
docker compose exec mosquitto mosquitto_sub -t 'thermoshift/#' -v         # terminale 1
docker compose exec mosquitto mosquitto_pub -t thermoshift/test -m hello  # terminale 2
```
Il terminale 1 deve stampare `thermoshift/test hello`.

---

### 3.2 `thermoshift_core` — Libreria condivisa (modello fisico)

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Modello del Managed System, parte della *Knowledge* statica |
| **Tecnologia** | Pacchetto Python `thermoshift-core` 0.1.0 ([../shared/thermoshift_core/](../shared/thermoshift_core/)), dipendenze NumPy, PyYAML, paho-mqtt. **Non è un container**: viene installato con `pip` dentro `tests` (e, dai prossimi step, in `sim-datacenter` e `master-ap`) |
| **Parametri** | [../config/physics.yaml](../config/physics.yaml) |
| **Stato** | ✅ Step 1.1 (45 test superati) |

**Che cosa fa.** È la **Single Source of Truth** della fisica del Data Center. Contiene le equazioni della Spec §1.2–1.3 e i loro parametri. Il simulatore la usa per far evolvere l'impianto "reale"; il *Planner* (Iterazione 2) la userà per prevedere l'effetto delle azioni. Avendo un solo modello, simulatore e Planner non possono divergere.

**Che cosa esegue.** Nulla da sola: è una libreria di funzioni pure (stesso input, stesso output, nessun effetto collaterale), chiamate dagli altri componenti.

| Modulo | Contenuto | Funzioni / classi principali |
| :--- | :--- | :--- |
| `models.py` | Modello dati tipizzato, in due forme: **oggetti** leggibili per i servizi e **array** NumPy per il calcolo | `PlantState`, `ControlVector`, `Disturbances` (immutabili, con `to_arrays()`); `PlantArrays`, `ControlArrays`, `DisturbanceArrays`; `ControlVector.sanitized()` = validazione dei comandi (clamp in [0, 1], `f_cpu ≥ 0.1`, pesi rinormalizzati mantenendo le proporzioni, hum e dehum mai insieme) |
| `params.py` | Legge `config/physics.yaml` e lo valida | `load_params()`, `PhysicsParams` (array per rack in sola lettura; proprietà `p_max`). Rifiuta parametri mancanti, negativi, `p_peak < p_idle`, banda morta incoerente e **passi instabili** ($\frac{\Delta t}{\tau_i}(\beta_i + \gamma_{crac} + \gamma_{fc}) \ge 1$) |
| `workload.py` | Code a fluido (Spec §1.3) | `workload_step()` → arrivi, job serviti, $U_i$, coda al passo successivo, job scartati |
| `power.py` | Modello di potenza (Spec §1.3) | `compute_power()` → `PowerBreakdown` (server, ventole, compressore, ventilatori CRAC, hum/dehum su intensità **effettive**, serrande, $P_{IT}$, $P_{cool}$, $P_{tot}$, PUE) |
| `physics.py` | Dinamica termo-igrometrica (Spec §1.2) e passo completo dell'impianto | `thermal_step()`, `humidity_step()`, `effective_humidity_actuation()` (interblocco igrostatico), `outlet_temperature()`, `fan_rpm()`, `supply_temperature_reading()`; **`step(state, control, dist, params) → StepResult(next_state, obs)`** |
| `topics.py` | Nomi dei topic MQTT (Spec §2.2 + estensioni) | costanti `TELEMETRY_*`, `COMMANDS_*`, `EVENTS_SYMPTOMS`, `ALERTS_SAFETY`, `ANALYSIS_METRICS`, `ADAPTATION_PLAN`, `SIM_*`; `telemetry_rack(id)`, `commands_rack(id)` |
| `messaging.py` | Supporto MQTT comune | `encode()`/`decode()` JSON (gestisce i tipi NumPy), `create_client()` (paho-mqtt v2 con riconnessione), `connect_with_retry()` (attende il broker all'avvio dei container) |

**Cosa succede in una chiamata a `step()`**, nell'ordine:
1. limita i comandi al loro dominio fisico (difesa da valori fuori range);
2. **workload:** distribuisce $\lambda_{in}$ secondo i pesi, calcola job serviti, $U_i$, coda e job scartati;
3. **interblocco igrostatico:** annulla umidificatore e deumidificatore se $RH_{in}$ è in banda morta;
4. **dinamica termica:** $T_{in,i}(k+1)$, con raffreddamento di CRAC e ventola proporzionale a $\max(0, T_{in,i} - T_{mandata})$;
5. **dinamica igrometrica:** $RH_{in}(k+1)$, limitata a [0, 100];
6. **osservabili al passo k:** $T_{out,i}$, RPM, $T_{mandata}$ letta dal CRAC, potenze e PUE.

**Scelta chiave: forma vettoriale.** Le funzioni lavorano su array con dimensioni di *batch* arbitrarie; le grandezze per rack hanno un ultimo asse di 3 elementi. Con uno stato singolo il batch è `()`; con N piani candidati è `(N,)`, e lo stato singolo viene combinato con gli N piani grazie al *broadcasting* NumPy. Misurato: **50 000 piani valutati in circa 51 ms** in un'unica chiamata. Questo rientra nell'obiettivo di P6 per il Planner dell'Iterazione 2.

**Calibrazione di `physics.yaml`** (valori misurati, non stimati):

| Condizione | Risultato |
| :--- | :--- |
| Punto nominale: $\lambda_{in} = 70$ job/s, ventole 0.6, compressore 0.5, CRAC 0.6, serrande chiuse, $T_{ext} = 20$ °C | $T_{in} = (22.9,\ 22.5,\ 24.5)$ °C; $U = (0.58,\ 0.47,\ 0.78)$; $P_{tot} = 17.7$ kW; **PUE = 1.60** |
| Rack 2 con ventola guasta, a pieno carico, CRAC al 100 % | $T_{in,2} \to 35.5$ °C: il CRAC da solo **non basta**, il Master dovrà ridurre il carico (routing o throttling). È voluto, per rendere significativo lo scenario di guasto |
| Consumo massimo di targa | $P_{max} = 34.6$ kW |

**Verifica.** 45 test pytest nel container `tests`, tutti superati:

| File | Cosa verifica |
| :--- | :--- |
| `test_physics.py` | equilibrio senza carico né attuatori; più carico → più caldo; più compressore → più freddo; free cooling che converge a $T_{ext}$ e $RH_{ext}$; ventola guasta = nessun raffreddamento e RPM a 0; **$T_{mandata}$ come limite inferiore** (P1, P9); **interblocco igrostatico** in banda morta (effetto e consumo nulli) e fuori banda (consumo proporzionale); RH limitata a [0, 100]; $T_{out}$ limitata; lettura di $T_{mandata}$; **step vettoriale = N step scalari**; calibrazione nominale; ventola guasta pericolosa a pieno carico; nessuna modifica degli input |
| `test_workload.py` | **conservazione dei job** su 500 casi casuali con sovraccarico; carico leggero servito tutto; sovraccarico → coda piena → job scartati; il throttling riduce la capacità; svuotamento della coda |
| `test_power.py` | coerenza dei totali e del PUE; server a vuoto = $P_{idle}$; legge cubica delle ventole; ventola guasta = consumo nullo; consumo massimo ≤ $P_{max}$ |
| `test_models_params.py` | validazione di `ControlVector`; andata e ritorno stato ↔ array; caricamento e validazione dei parametri (passo instabile, rack mancanti, coefficienti negativi, parametri mancanti); nomi dei topic; JSON con tipi NumPy |

```powershell
docker compose --profile test run --rm tests                      # tutti i test
docker compose --profile test run --rm tests pytest -v -k hygro   # solo i test sull'igrostato
```

---

### 3.3 `sim-datacenter` — Plant e Slave locali

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | **Managed System** (Plant) + **Monitor** ed **Execute** decentralizzati (Slave) |
| **Tecnologia** | Container Python 3.12 con `thermoshift_core` e `paho-mqtt` |
| **Stato** | ⏳ Step 1.2 |

**Che cosa fa.** Simula fisicamente il Data Center ed espone, per ciascuna risorsa, un componente Slave che la osserva e la comanda. Contiene due livelli distinti:

1. **Plant** (`plant.py`): lo "stato del mondo" (`PlantState`) con temperature, umidità, code, stato delle ventole e attuatori correnti. Non comunica con l'esterno.
2. **Slave** (`slaves/`): sei oggetti, uno per risorsa gestita, che fanno da interfaccia tra il Plant e MQTT.

| Slave | Probe (Monitor) → pubblica | Effector (Execute) ← riceve |
| :--- | :--- | :--- |
| `LoadBalancerSlave` | `getWorkloadMetrics()` → `telemetry/loadbalancer` | `setRoutingWeights(w1,w2,w3)` (migrazioni nell'Iterazione 2) |
| `RackSlave` ×3 | `getRackTelemetry(id)` → `telemetry/rack/{id}` | `setRackControls(id, f_cpu, v_fan)` |
| `CracSlave` | `getCracStatus()` → `telemetry/crac` | `setCracActuators(p_comp, v_crac, u_hum, u_dehum)` |
| `FreeCoolingSlave` | `getOutdoorEnvironment()` → `telemetry/freecooling` | `setFreeCoolingDamper(a_fc)` |

**Che cosa esegue.** Un processo Python (`python -m sim_datacenter.main`) con:
* **Ciclo di simulazione** a periodo fisso. A ogni tick:
  1. legge i disturbi correnti, cioè gli ultimi ricevuti da `sim-uncertainty` (in 1.2 sono costanti da configurazione);
  2. chiama `thermoshift_core` per calcolare lo stato al passo $k+1$;
  3. ogni Slave pubblica la propria telemetria JSON, con `run_id` e `sim_time`.
* **Thread MQTT** (loop di `paho-mqtt`) che riceve i comandi. Ogni Effector **valida** il comando: valori limitati a [0, 1], pesi rinormalizzati a somma 1, campi sconosciuti rifiutati. Poi aggiorna gli attuatori nel Plant, che li userà dal tick successivo. L'esito (`ack`/`rejected`) è visibile in telemetria e nei log.

**Perché la validazione sta negli Slave:** è l'ultimo punto prima dell'impianto. Anche un Master difettoso non può impostare valori fisicamente impossibili.

**Esempio di payload** (`thermoshift/telemetry/rack/2`):
```json
{"run_id": "dev", "sim_time": 1250.0, "rack_id": 2, "t_in": 24.8, "t_out": 37.1,
 "cpu_util": 0.63, "queue_len": 4.0, "fan_rpm": 4100, "fan_ok": 1,
 "f_cpu": 1.0, "v_fan": 0.6, "power_kw": 3.4}
```

**Verifica.** `mosquitto_sub -t 'thermoshift/telemetry/#' -v` mostra la telemetria dei 6 Slave. Dopo un `mosquitto_pub` su `thermoshift/commands/crac`, le $T_{in}$ scendono.

---

### 3.4 `sim-uncertainty` — Iniettore di incertezza

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Sorgente dei **disturbi** $d(k)$ (Spec §1.1), esterna al loop di controllo |
| **Tecnologia** | Container Python 3.12 con NumPy e `paho-mqtt` |
| **Stato** | ⏳ Step 1.4 |

**Che cosa fa.** Genera ciò che il sistema **non controlla**: il meteo esterno ($T_{ext}$, $RH_{ext}$), il traffico in ingresso ($\lambda_{in}$) e i guasti alle ventole. Lo fa seguendo uno **scenario** descritto in YAML (`config/scenarios/*.yaml`), così ogni esperimento è ripetibile.

**Che cosa esegue.** Un processo Python (`python -m sim_uncertainty.main`) che:
* carica lo scenario indicato da `SCENARIO` (in questa iterazione: `baseline`, `fan_fault`, `stress_test`) e inizializza il generatore casuale con `SEED`;
* a ogni periodo calcola i profili: meteo diurno sinusoidale con $T_{ext}$ e $RH_{ext}$ in controfase più rumore gaussiano, e traffico stazionario con rumore;
* pubblica i valori su `thermoshift/sim/disturbances`;
* agli istanti previsti dallo scenario pubblica gli eventi di guasto su `thermoshift/sim/faults`, in due modalità:
  * `reported`: la ventola si ferma e lo Slave pubblica $F_{ok}=0$;
  * `silent`: la ventola si ferma ma il flag resta 1. Solo la diagnostica di coerenza del Master (§3.8) può accorgersene.

**Verifica.** Unit test dei profili (periodicità, limiti fisici, stesso seed → stessa sequenza). In Grafana $T_{ext}$ e $RH_{ext}$ oscillano; con `SCENARIO=fan_fault` la temperatura del rack guasto sale.

---

### 3.5 `telegraf` — Pipeline di ingestione

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Parte della **Knowledge**: trasferisce le osservazioni dal broker al database |
| **Tecnologia** | Immagine ufficiale Telegraf, configurata da [../telegraf/telegraf.conf](../telegraf/telegraf.conf) |
| **Stato** | ⏳ Step 1.3 |

**Che cosa fa.** Ascolta i topic MQTT e scrive ogni messaggio in InfluxDB, senza che gli Slave o il Master debbano conoscere il database. È l'unico "scrittore" della Knowledge: tutti i dati passano da qui.

**Che cosa esegue.** L'agente `telegraf` con:
* input `mqtt_consumer` iscritto a `thermoshift/telemetry/#`, `events/#`, `alerts/#`, `analysis/#`, `adaptation/#`;
* parser `json_v2`, che trasforma i campi del JSON in *fields* InfluxDB, e `topic_parsing`, che ricava dal topic i *tag* `resource` e `rack_id`;
* output `influxdb_v2` che instrada verso il bucket corretto in base al topic. Scrive ogni secondo (`flush_interval = 1s`), così il Master legge dati freschi.

---

### 3.6 `influxdb` — Knowledge Base

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | **Knowledge** condivisa |
| **Tecnologia** | `influxdb:2.7` (database *time-series*, linguaggio di query Flux) |
| **Stato** | ⏳ Step 1.3 |

**Che cosa fa.** Conserva tutta la storia del sistema, organizzata nei tre livelli della Spec §2.2:

| Bucket | Livello dati (Spec §2.2) | Chi ci scrive (via Telegraf) | Chi lo legge |
| :--- | :--- | :--- | :--- |
| `telemetry` | Measurements & Events | Slave | Master, Grafana |
| `analysis` | Metrics & Scores | Master (Analyze) | Master, Grafana |
| `adaptation` | Adaptation Data Model | Master (Plan) | Master (memoria del ciclo precedente), Grafana |

**Che cosa esegue.**
* Il server `influxd` sulla porta **8086**, con interfaccia web e API.
* Al primo avvio:
  * il setup automatico (`DOCKER_INFLUXDB_INIT_*`) crea organizzazione, utente, token e bucket `telemetry`;
  * lo script in `influxdb/init/` crea `analysis` e `adaptation`.
* I dati sono su un volume Docker, quindi sopravvivono ai riavvii.

**Verifica.** UI su `http://localhost:8086`, *Data Explorer*: il bucket `telemetry` contiene il measurement `rack` con tag `rack_id=1..3`.

---

### 3.7 `grafana` — Dashboard di osservabilità

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Osservabilità per l'operatore umano (non fa parte del loop) |
| **Tecnologia** | Immagine ufficiale Grafana, con provisioning da `grafana/provisioning/` e `grafana/dashboards/` |
| **Stato** | ⏳ Step 1.3 (primo pannello), completato nello Step 2.8 |

**Che cosa fa.** Mostra in tempo reale l'andamento del sistema leggendo InfluxDB. In questa iterazione c'è il **pannello termo-igrometrico** (Spec §6.3, punto 1):
* $T_{in,1..3}$ e $T_{ext}$ con la soglia a 35 °C;
* $RH_{in}$ e $RH_{ext}$ con la banda morta 40–55 % e i limiti 20/80 %.

A questo si aggiungono i comandi del Master e gli eventi di emergenza.

**Che cosa esegue.**
* Il server Grafana sulla porta **3000**.
* All'avvio carica automaticamente datasource e dashboard dai file versionati nel repository (*provisioning as code*): nessuna configurazione manuale.

---

### 3.8 `master-ap` — Autonomic Master (Analyze + Plan)

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | **Analyze** e **Plan** centralizzati; avvio dell'**Execute** tramite comandi agli Slave |
| **Tecnologia** | Container Python 3.12 con `thermoshift_core`, NumPy/SciPy, `influxdb-client`, `paho-mqtt` |
| **Stato** | ⏳ Step 1.5 (scheletro + baseline), 1.6 (Analyze), 1.7 (fallback) |

**Che cosa fa.** È il "cervello" del sistema. A intervalli regolari guarda lo stato del Data Center, capisce se qualcosa sta andando storto o sta per farlo, decide i nuovi valori degli attuatori e li invia agli Slave.

**Che cosa esegue.** Un processo Python (`python -m master_ap.main`) con un **ciclo di controllo periodico**. Ogni ciclo esegue in sequenza:

```text
┌───────────────────────────────────────────────────────────────────────────┐
│ 1. Knowledge reader  query Flux su InfluxDB → KnowledgeSnapshot           │
│                      (ultimo stato di ogni risorsa + finestre storiche)   │
│ 2. Analyze           calcola le caratteristiche indotte → AnalysisResult  │
│                      pubblica sintomi, allarmi e metriche                 │
│ 3. Plan              strategy.decide(snapshot, analysis) → ControlPlan    │
│                      (SafeStrategy può scavalcare con il fallback)        │
│ 4. Dispatcher        ControlPlan → comandi per risorsa, solo quelli       │
│                      cambiati, su thermoshift/commands/...                │
│ 5. Log adattamento   piano, strategia, flag emergenza → adaptation/plan   │
└───────────────────────────────────────────────────────────────────────────┘
```

I sotto-componenti, uno per package Python:

**a) `knowledge/` — Knowledge reader**
* *Che cosa fa:* è l'unico punto in cui il Master legge dati. Trasforma le righe di InfluxDB in oggetti tipizzati.
* *Che cosa esegue:* query Flux per l'ultimo valore di ogni Probe e per le finestre mobili degli ultimi W campioni. Segnala i dati mancanti o troppo vecchi (*staleness*), perché decidere su dati vecchi è pericoloso.

**b) `analyze/` — Analyze v1** (step 1.6)
* *Che cosa fa:* trasforma i dati grezzi in **informazioni** utili a decidere (le "caratteristiche indotte" della Spec §4.2).
* *Che cosa esegue:*
  * `trends.py`: regressione lineare (`scipy.stats.linregress`) di $T_{in,i}$ sulla finestra mobile, che dà la velocità di riscaldamento $dT_{in,i}/dt$;
  * `horizon.py`: *disaster horizon* termico $DH_{T,i} = (35 - T_{in,i}) / (dT/dt)$, cioè **quanti secondi mancano** alla soglia critica se il trend continua;
  * `anomaly.py`: **diagnostica di coerenza delle ventole**. Confronta gli RPM attesi (dal comando $v_{fan}$) con quelli misurati e il riscaldamento con il carico. Rileva anche i guasti *silent*.
* *Output:* sintomi su `events/symptoms` (es. `{"type": "FAN_ANOMALY", "rack": 2, "confidence": 0.9}`), allarmi su `alerts/safety` (es. $DH_T$ sotto soglia, $T_{in} \ge 33$ °C), metriche su `analysis/metrics`.

**c) `plan/` — Strategie di decisione (Strategy Pattern)**
* *Che cosa fa:* decide il vettore di controllo $u(k)$. La logica è dietro un'interfaccia comune, `ControlStrategy.decide(snapshot, analysis) -> ControlPlan`, così si può cambiare strategia senza toccare il resto (`MASTER_STRATEGY=reactive` in questa iterazione).
* *Che cosa esegue:*
  * **`ReactiveThresholdStrategy`** (baseline, step 1.5), con regole a soglie fisse:
    * compressore, ventilatori CRAC e ventole a gradini in base alle temperature;
    * serrande aperte solo se l'aria esterna è più fresca e con umidità accettabile;
    * umidificatore e deumidificatore con l'isteresi della Spec §4.1;
    * pesi di routing proporzionali al margine termico $(35 - T_{in,i})$, nulli per i rack con ventola guasta o sospetta.
  * **`SafeStrategy` + `SafetyFirstFallback`** (step 1.7): un *decorator* che avvolge la strategia. Se Analyze segnala un allarme critico, ignora la strategia interna e applica la modalità di emergenza della Spec §5.1:
    * CRAC al 100 %;
    * serrande chiuse se l'esterno è sfavorevole;
    * hum/dehum al 100 % vicino ai limiti;
    * *CPU throttling* sui rack più caldi.

    Esce dall'emergenza solo dopo M cicli consecutivi senza allarmi, per evitare oscillazioni.

**d) `execute/` — Dispatcher**
* *Che cosa fa:* traduce la decisione astratta (`ControlPlan`) in messaggi concreti per ciascuno Slave. L'esecuzione fisica vera avviene negli Effector degli Slave: è l'Execute decentralizzato.
* *Che cosa esegue:* confronta il piano con l'ultimo inviato e pubblica **solo i comandi cambiati** su `thermoshift/commands/...`. Questo riduce il traffico e rende misurabile la stabilità degli attuatori (KPI *Sensitivity*, Spec §7).

---

### 3.9 `tests` — Servizio di test (profilo `test`)

| | |
| :--- | :--- |
| **Ruolo** | Supporto allo sviluppo (non fa parte del sistema in esecuzione) |
| **Tecnologia** | Immagine `python:3.12-slim` ([../tests/Dockerfile](../tests/Dockerfile)) con `thermoshift-core[test]` installato; configurazione in [../pytest.ini](../pytest.ini) |
| **Stato** | ✅ Step 1.1 |

**Che cosa fa.** Esegue i test automatici in un ambiente identico a quello dei container, senza bisogno di Python sulla macchina host.

**Che cosa esegue.**
* `docker compose --profile test run --rm tests` lancia `pytest` sui percorsi elencati in `pytest.ini`. Oggi sono i test di `shared/thermoshift_core`; negli step successivi si aggiungono quelli di `sim-datacenter/`, `sim-uncertainty/`, `master-ap/` e, nello step 1.7, il test di integrazione `tests/integration/test_iteration1.py`.
* **Codice sempre aggiornato senza ricostruire:** il repository è montato in `/workspace` e `PYTHONPATH` punta ai sorgenti montati, che hanno la precedenza sul pacchetto installato nell'immagine. L'immagine va ricostruita (`docker compose --profile test build tests`) solo quando cambiano le dipendenze nel `pyproject.toml`.
* `THERMOSHIFT_PHYSICS_CONFIG=/workspace/config/physics.yaml`: i test usano lo stesso file di parametri dei servizi.
* Grazie al profilo `test`, il servizio non parte con un normale `docker compose up`.

---

## 4. Un ciclo completo, passo per passo

Esempio con lo scenario `fan_fault`, guasto *silent* sul rack 2:

1. **`sim-uncertainty`** pubblica su `thermoshift/sim/faults` l'evento `{rack: 2, mode: silent}`.
2. **`sim-datacenter`** (Plant) pone la ventola del rack 2 a regime nullo. Il termine di raffreddamento $\beta_2 v_{fan,2} F_{ok,2} \cdot \max(0, T_{in,2} - T_{mandata})$ si annulla e $T_{in,2}$ inizia a salire. Lo Slave del rack 2 pubblica `fan_rpm: 0` ma `fan_ok: 1`.
3. **`telegraf`** scrive la telemetria nel bucket `telemetry` di **`influxdb`**.
4. **`master-ap` / Knowledge reader** legge la finestra recente del rack 2.
5. **Analyze** stima $dT_{in,2}/dt > 0$ e calcola $DH_{T,2}$. La diagnostica rileva l'incoerenza tra `v_fan = 0.6` (RPM attesi alti) e `fan_rpm = 0`, e pubblica `FAN_ANOMALY` sul rack 2.
6. **Plan**: la baseline porta a zero il peso di routing del rack 2 e alza ventole e CRAC per gli altri. Se $DH_{T,2}$ scende sotto la soglia critica scatta `SafetyFirstFallback`, che riduce anche $f_{cpu,2}$.
7. **Dispatcher** pubblica `commands/loadbalancer` e `commands/crac`.
8. **Slave** validano e applicano. Dal tick successivo il rack 2 non riceve nuovi job e la sua temperatura si stabilizza sotto i 35 °C.
9. **`grafana`** mostra l'intera sequenza: rialzo termico, sintomo, cambio dei pesi, rientro.

---

## 5. Test di accettazione dell'Iterazione 1

| Scenario | Criterio di successo |
| :--- | :--- |
| `baseline` | 0 campioni con $T_{in,i} \ge 35$ °C; 0 campioni con $RH_{in}$ fuori da 20–80 % |
| `fan_fault` | Guasto rilevato entro K cicli (valore da annotare); nessuna violazione termica; rack guasto escluso dal routing |
| `stress_test` | Almeno un'attivazione del fallback di emergenza, seguita dal rientro in modalità normale |

Comando (disponibile dallo step 1.7):
```powershell
docker compose --profile test run --rm tests pytest tests/integration/test_iteration1.py -v
```

---

## 6. Registro delle modifiche

| Step | Data | Note |
| :--- | :--- | :--- |
| 1.0 | 2026-12-15 | Scheletro del repository, `docker-compose.yml` con `mosquitto`, configurazione broker, `.env.example`, `.gitignore`, `.gitattributes`. Spec aggiornata con P1, P2, P9 (limite di mandata su CRAC e ventola, interblocco igrostatico, grandezze derivate). **Verifica:** Docker 29.10.1 + Compose v5.8.1; `mosquitto` *healthy* in ~10 s; messaggio `thermoshift/test hello` ricevuto dal subscriber. |
| 1.1 | 2026-12-15 | Libreria `thermoshift_core` (models, params, workload, power, physics, topics, messaging), `config/physics.yaml` calibrato, servizio compose `tests` (profilo `test`), `pytest.ini`, `.dockerignore`. **Verifica:** 45/45 test superati. Due difetti emersi dai test e corretti nel codice: (1) `sanitized()` ora conserva le proporzioni dei pesi di routing; (2) la coda è limitata a ≥ 0 per evitare residui negativi da arrotondamento. Nota ambiente: durante la prima build `containerd` di Docker Desktop si è chiuso con un *bus error*; dopo un riavvio pulito (`wsl --shutdown`) la build è andata a buon fine. |
