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
| 1.2 | `sim-datacenter`: Plant e Slave | ✅ completato e verificato (44 test + integrazione MQTT) |
| 1.3 | Knowledge: Telegraf → InfluxDB → Grafana | ✅ completato e verificato (7 test di coerenza + pipeline end-to-end) |
| 1.4 | `sim-uncertainty`: disturbi e guasti | ✅ completato e verificato (30 + 17 test, scenario `fan_fault` dal vivo) |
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
| `thermoshift/telemetry/facility` | Contatore di sala → Knowledge | $P_{IT}$, $P_{cool}$, $P_{tot}$, PUE (estensione della Spec §2.2) | 1.2 |
| `thermoshift/commands/{loadbalancer, rack/{id}, crac, freecooling}` | Master → Slave | comandi di attuazione (JSON) | 1.2 / 1.5 |
| `thermoshift/events/symptoms` | Analyze → Plan / Knowledge | sintomi (es. `THERMAL_RISE`, `FAN_ANOMALY`) | 1.6 |
| `thermoshift/alerts/safety` | Analyze → Plan / Knowledge | allarmi critici | 1.6 |
| `thermoshift/analysis/metrics` | Master → Knowledge | caratteristiche indotte ($dT/dt$, $DH_T$, ...) | 1.6 |
| `thermoshift/adaptation/plan` | Master → Knowledge | piano deciso, strategia, flag emergenza | 1.5 |
| `thermoshift/sim/clock` | sim-datacenter → sim-uncertainty | tempo simulato a fine passo (`step`, `sim_time`, `dt`), **interno alla simulazione** | 1.4 |
| `thermoshift/sim/disturbances`, `thermoshift/sim/faults` | sim-uncertainty → Plant | disturbi del passo successivo e guasti, **interni alla simulazione** (registrati come ground truth nel bucket `simulation`) | 1.4 |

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
| **Tecnologia** | Container `python:3.12-slim` ([../sim-datacenter/Dockerfile](../sim-datacenter/Dockerfile)), pacchetto `sim_datacenter` + `thermoshift_core`, eseguito come utente non privilegiato |
| **Configurazione** | variabili d'ambiente (`RUN_ID`, `SIM_SPEEDUP`, `SIM_LAMBDA_IN`, `SIM_T_EXT`, `SIM_RH_EXT`, `LOG_LEVEL`, vedi [../.env.example](../.env.example)) + `config/physics.yaml` montato in sola lettura |
| **Stato** | ✅ Step 1.2 (44 unit test + verifica di integrazione su MQTT) |

**Che cosa fa.** Simula fisicamente il Data Center ed espone, per ciascuna risorsa, un componente Slave che la osserva e la comanda. È organizzato su tre livelli, ognuno con un solo compito:

| Livello | File | Compito |
| :--- | :--- | :--- |
| **Plant** | [plant.py](../sim-datacenter/src/sim_datacenter/plant.py) | Custodisce lo "stato del mondo" (temperature, umidità, code, ventole, attuatori correnti, disturbi) e lo fa avanzare chiamando `thermoshift_core.step()`. **Non conosce MQTT.** È protetto da un lock: i comandi arrivano sul thread di rete, i passi di simulazione sul thread principale |
| **Slave** | [slaves/](../sim-datacenter/src/sim_datacenter/slaves/) | Un oggetto per touchpoint, che traduce tra Plant e JSON: la **Probe** costruisce la telemetria, l'**Effector** valida e applica i comandi. **Non decide nulla** |
| **Runner** | [runner.py](../sim-datacenter/src/sim_datacenter/runner.py) | Collante: a ogni passo fa pubblicare tutte le telemetrie e instrada ogni comando ricevuto allo Slave proprietario del topic. Riceve una funzione `publish` invece del client MQTT, quindi si testa senza broker |

**I 7 touchpoint** (i nomi dei metodi corrispondono alle interfacce della Spec §2.1):

| Slave | Probe → topic di telemetria | Effector ← topic di comando | Campi del comando |
| :--- | :--- | :--- | :--- |
| `LoadBalancerSlave` | `get_workload_metrics()` → `telemetry/loadbalancer` | `set_routing_weights(w1, w2, w3)` ← `commands/loadbalancer` | `{"weights": [w1, w2, w3]}` (la migrazione dei job arriva nello step 2.6) |
| `RackSlave` ×3 | `get_rack_telemetry()` → `telemetry/rack/{id}` | `set_rack_controls(f_cpu, v_fan)` ← `commands/rack/{id}` | `{"f_cpu": x, "v_fan": y}` (anche uno solo dei due) |
| `CracSlave` | `get_crac_status()` → `telemetry/crac` | `set_crac_actuators(...)` ← `commands/crac` | `{"p_comp", "v_crac", "u_hum", "u_dehum"}` (qualsiasi sottoinsieme) |
| `FreeCoolingSlave` | `get_outdoor_environment()` → `telemetry/freecooling` | `set_free_cooling_damper(a_fc)` ← `commands/freecooling` | `{"a_fc": x}` |
| `FacilityMeterSlave` | `get_facility_power()` → `telemetry/facility` | — (solo lettura) | — |

Il **contatore energetico di sala** (`facility`) è un'estensione della Spec §2.2. $P_{tot}$ e PUE sono grandezze dell'intera sala e non di una singola risorsa, e servono alla dashboard (§6.3) e ai KPI (§7).

**Che cosa esegue.** Il processo `python -m sim_datacenter.main`:
1. **avvio:** legge la configurazione e `physics.yaml`, crea Plant e Slave, si collega al broker riprovando finché non è raggiungibile e si iscrive ai 6 topic di comando (di nuovo a ogni riconnessione);
2. **ciclo di simulazione** a cadenza fissa, un passo ogni $\Delta t$/`SIM_SPEEDUP` secondi reali (Spec §6.2). A ogni passo $k$:
   1. il Plant esegue `step()` con gli attuatori e i disturbi correnti e produce l'**istantanea** del passo $k$ (stato, comandi, disturbi e osservabili dello stesso $k$, quindi coerenti tra loro);
   2. ogni Slave pubblica la propria telemetria (7 messaggi JSON con `run_id`, `sim_time`, `step`, `resource`);
   3. ogni 12 passi (1 minuto simulato) scrive nel log una riga di riepilogo: $T_{in}$, $RH_{in}$, $U$, $P_{tot}$, PUE;
3. **thread MQTT** (loop di `paho-mqtt`): ogni comando ricevuto viene instradato allo Slave del topic e **validato**:

| Caso | Esito | Effetto |
| :--- | :--- | :--- |
| Valori validi | `ack` | applicati dal passo successivo; log `INFO` |
| Valori fuori dominio (es. `p_comp: 7`) | `ack` con campi **corretti** | limitati al dominio fisico (`f_cpu ≥ 0.1`, gli altri in [0, 1]); pesi rinormalizzati **mantenendo le proporzioni**; log `WARNING` |
| JSON malformato, campo sconosciuto, valore non numerico/NaN/booleano, nessun campo di comando | `rejected` | **nulla** viene applicato; log `WARNING` |
| Umidificatore acceso mentre il deumidificatore è attivo (o viceversa) | `ack` | vince il **comando più recente**: l'altro attuatore viene spento |

I campi `run_id`, `issued_at`, `source`, `seq` e `sim_time` sono ammessi come metadati e ignorati. Ogni telemetria con un Effector include i contatori cumulativi `cmd_accepted`, `cmd_adjusted` e `cmd_rejected`, così gli esiti dei comandi finiscono anche in InfluxDB.

**Perché la validazione sta negli Slave:** è l'ultimo punto prima dell'impianto. Anche un Master difettoso non può impostare valori fisicamente impossibili.

**Payload reali** (dalla verifica, passo 8):
```text
thermoshift/telemetry/rack/2   {"run_id":"dev","sim_time":40.0,"step":8,"resource":"rack","rack_id":2,"t_in":23.868,
                                "t_out":30.401,"cpu_util":0.4667,"queue_len":0.0,"fan_rpm":3250.0,"fan_ok":1,"f_cpu":1.0,
                                "v_fan":0.5,"arrivals":23.3333,"served":23.3333,"jobs_dropped_total":0.0,"server_kw":4.1,
                                "fan_kw":0.0437,"power_kw":4.1437,"cmd_accepted":0,"cmd_rejected":0,"cmd_adjusted":0}
thermoshift/telemetry/crac     {..., "power_kw":6.25,"t_supply":18.0,"rh_in":47.0,"compressor_on":1,"p_comp":0.5,"v_crac":0.5,
                                "u_hum":0.0,"u_dehum":0.0,"u_hum_eff":0.0,"u_dehum_eff":0.0, ...}
thermoshift/telemetry/facility {..., "p_it_kw":11.0194,"p_cool_kw":6.3625,"p_tot_kw":17.3819,"pue":1.5774}
```
Tutti i payload sono **piatti**, senza liste né oggetti annidati, come richiesto dal parser `json_v2` di Telegraf (step 1.3).

**Comportamento iniziale.** Finché non c'è un Master (step 1.5), il simulatore usa i comandi di default: ventole 0.5, compressore 0.5, CRAC 0.5, serrande chiuse, routing uniforme. I disturbi sono costanti, presi dall'ambiente (step 1.4: da `sim-uncertainty`).

**Verifica.**
* Unit test: `docker compose --profile test run --rm tests pytest sim-datacenter -v` (44 test su Plant, Slave, Runner e configurazione).
* Integrazione (eseguita con `SIM_SPEEDUP=10`):
  ```powershell
  docker compose up -d
  docker compose exec mosquitto mosquitto_sub -t 'thermoshift/telemetry/#' -v       # 7 messaggi per passo
  docker compose exec mosquitto mosquitto_pub -t thermoshift/commands/crac -m '{\"p_comp\":1.0,\"v_crac\":1.0}'
  docker compose exec mosquitto mosquitto_pub -t thermoshift/commands/rack/2 -m '{\"v_fan\":1.0}'
  docker compose logs -f sim-datacenter
  ```
  Risultati osservati:
  * $T_{in,2}$ è sceso da 23.83 °C a 20.57 °C in 170 s simulati;
  * `{"p_comp": 7}` è stato limitato a 1.0 (`cmd_adjusted = 1`);
  * `{"a_fc": "open"}` e `not json` sono stati rifiutati, con una riga `WARNING` nel log e senza effetti sull'impianto.

---

### 3.4 `sim-uncertainty` — Iniettore di incertezza

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Sorgente dei **disturbi** $d(k)$ (Spec §1.1), esterna al loop di controllo |
| **Tecnologia** | Container `python:3.12-slim` ([../sim-uncertainty/Dockerfile](../sim-uncertainty/Dockerfile)), pacchetto `sim_uncertainty` + `thermoshift_core` |
| **Configurazione** | `SCENARIO` (nome in `config/scenarios/` o percorso di un YAML, default `baseline`), `SEED` (opzionale, sostituisce quello dello scenario), `RUN_ID`, `LOG_LEVEL` |
| **Stato** | ✅ Step 1.4 (30 unit test + verifica di integrazione) |

**Che cosa fa.** Genera ciò che il sistema **non controlla**: il meteo esterno ($T_{ext}$, $RH_{ext}$), il traffico in ingresso ($\lambda_{in}$) e i guasti alle ventole. Lo fa seguendo uno **scenario** descritto in YAML ([../config/scenarios/](../config/scenarios/)), così ogni esperimento è ripetibile.

**Sincronizzazione sul tempo simulato** (Spec §6.2). L'iniettore **non ha un proprio orologio**: è pilotato dal simulatore.

```text
sim-datacenter                      mosquitto                     sim-uncertainty
     │ fine passo k                     │                                │
     ├── thermoshift/sim/clock ────────►├───────────────────────────────►│ {step:k, sim_time:t_k, dt}
     │   (QoS 1)                        │                                │ calcola d(k+1) a t_k + dt
     │                                  │◄── thermoshift/sim/disturbances┤ {step:k+1, lambda_in, t_ext, rh_ext}
     │◄─────────────────────────────────┤◄── thermoshift/sim/faults ─────┤ solo se un evento scade a t_k + dt
     │ passo k+1 usa d(k+1)              │                                │
```

Un evento a `at_s: 600` accade quindi **esattamente** al passo con `sim_time = 600`, qualunque sia `SIM_SPEEDUP` e chiunque parta per primo. Se il simulatore riparte da zero (il tempo simulato torna indietro), l'iniettore ricomincia lo scenario dall'inizio e gli eventi vengono riapplicati.

**Che cosa esegue.** Il processo `python -m sim_uncertainty.main`:
1. carica e **valida** lo scenario. Il parsing è rigoroso: una chiave sconosciuta, per esempio un refuso come `amplitde`, è un errore e non un esperimento silenziosamente diverso;
2. si iscrive a `thermoshift/sim/clock` e a ogni messaggio ([injector.py](../sim-uncertainty/src/sim_uncertainty/injector.py)):
   * calcola e pubblica i disturbi del passo successivo;
   * pubblica gli eventi di guasto o riparazione il cui istante è arrivato.

**Modello dei segnali** ([profiles.py](../sim-uncertainty/src/sim_uncertainty/profiles.py)). Ogni segnale è la somma di componenti configurabili, poi limitata ai valori fisici:

| Componente | Parametri YAML | Uso tipico |
| :--- | :--- | :--- |
| media | `mean` | livello di base |
| ciclo giornaliero (coseno) | `amplitude`, `peak_hour`, `period_s` | $T_{ext}$ massima alle 15, $RH_{ext}$ massima all'alba |
| variazioni a gradino (con rampa) | `steps: [{at_s, delta, ramp_s}]` | picco di traffico, ondata di calore (step 2.7) |
| deriva lenta | `drift_std` | variazioni casuali e lisce (somma di 4 sinusoidi con periodi tra 20 min e 2 h) |
| rumore bianco | `noise_std` | fluttuazione a ogni passo |
| limiti | `min_value`, `max_value` | oltre ai limiti fisici (RH in [0, 100], $\lambda \ge 0$) |

**Riproducibilità:** deriva e rumore sono funzioni deterministiche di (`seed`, segnale, passo $k$). Lo stesso seed produce sempre gli stessi valori, anche dopo un riavvio dell'iniettore o valutando i passi in ordine diverso.

**Scenari disponibili** (step 1.4):

| Scenario | Clima e traffico | Eventi |
| :--- | :--- | :--- |
| [baseline](../config/scenarios/baseline.yaml) | $T_{ext}$ 11–21 °C (massimo alle 15), $RH_{ext}$ 43–67 % (massimo alle 4), $\lambda_{in} \approx 70$ job/s; il run inizia alle 8:00 | nessuno |
| [fan_fault](../config/scenarios/fan_fault.yaml) | come baseline | guasto **silent** della ventola del rack 2 a $t = 600$ s, riparazione a $t = 3600$ s |

**Modalità di guasto (P8):**
* `reported`: la ventola si blocca e la sonda pubblica `fan_ok = 0`;
* `silent`: la ventola si blocca (fisica con $F_{ok}=0$, RPM a 0) ma la sonda continua a pubblicare `fan_ok = 1`. Solo la diagnostica di coerenza del Master (§3.8, step 1.6) può accorgersene.

In `sim-datacenter` il Plant tiene separati l'integrità **fisica** della ventola (usata dall'equazione termica) e il flag **riportato** (pubblicato dalla sonda).

**Verità di riferimento.** Disturbi e guasti, che sono interni alla simulazione, vengono registrati anche nel bucket InfluxDB `simulation` (measurement `disturbances` e `faults`, con tag `run_id`, `scenario`, `action`, `mode`). Il Master **non** legge questo bucket: serve solo alla valutazione, per esempio a misurare il tempo di rilevamento di un guasto rispetto all'istante reale.

**Verifica.**
* Unit test: `docker compose --profile test run --rm tests pytest sim-uncertainty -v`. Sono 30 test:
  * ciclo giornaliero e periodicità;
  * gradini con rampa;
  * stesso seed → stessi valori, seed diverso → valori diversi;
  * indipendenza dall'ordine di valutazione;
  * statistiche del rumore;
  * deriva liscia (autocorrelazione > 0.98, pendenza entro il limite analitico);
  * limiti;
  * scenari forniti validi;
  * 8 casi di YAML non valido rifiutati;
  * eventi emessi una sola volta all'istante giusto e riemessi dopo un riavvio del simulatore.
* In `sim-datacenter`, 17 nuovi test:
  * modalità di guasto `silent` e `reported` (stessa fisica, flag diverso) e riparazione;
  * pubblicazione del clock;
  * applicazione di disturbi e guasti;
  * 8 casi di input non valido rifiutati senza effetti.
* Integrazione (`SCENARIO=fan_fault`, `SIM_SPEEDUP=20`, `RUN_ID=it-1.4`):
  * i disturbi variano a ogni passo con il `step` successivo a quello del clock;
  * il guasto arriva **a t = 600 s esatti**: la telemetria del rack 2 mostra `fan_ok = 1`, `fan_rpm = 0`;
  * senza controllore $T_{in,2}$ passa da 23.2 °C (t = 595 s) a 30.6 °C (900 s), **35.8 °C (1200 s)** e 41.9 °C (1800 s), mentre i rack 1 e 3 restano stabili (23–25 °C). È proprio la situazione che il Master dovrà gestire dagli step 1.5–1.7;
  * il guasto è registrato nel bucket `simulation` con `sim_time = 600`, `action = fail`, `mode = silent`.

---

### 3.5 `telegraf` — Pipeline di ingestione

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Parte della **Knowledge**: trasferisce le osservazioni dal broker al database |
| **Tecnologia** | Immagine ufficiale `telegraf:1.32.3`, configurata da [../telegraf/telegraf.conf](../telegraf/telegraf.conf) (montato in sola lettura) |
| **Stato** | ✅ Step 1.3 |

**Che cosa fa.** Ascolta i topic MQTT e scrive ogni messaggio in InfluxDB, senza che gli Slave o il Master debbano conoscere il database. Per la decisione **P5** è l'**unico scrittore** della Knowledge: tutti i dati passano da qui (Spec §2.2).

**Che cosa esegue.** L'agente `telegraf`, che scrive su InfluxDB ogni secondo (`flush_interval = 1s`) così il Master legge dati freschi. È configurato con **tre input `mqtt_consumer`**, uno per livello della Knowledge. Ognuno aggiunge il tag statico `bucket`; l'output `influxdb_v2` usa quel tag per scegliere il bucket e poi lo elimina (`bucket_tag` + `exclude_bucket_tag`).

| Input (client MQTT) | Topic | Bucket | Measurement (da `topic_parsing`) | Tag |
| :--- | :--- | :--- | :--- | :--- |
| `telegraf-telemetry` | `thermoshift/telemetry/#` | `telemetry` | ultimo livello del topic: `loadbalancer`, `crac`, `freecooling`, `facility`; per `telemetry/rack/{id}` il measurement è `rack` | `run_id`; per i rack anche `rack_id` (dal topic) |
| `telegraf-analysis` | `thermoshift/events/#`, `alerts/#`, `analysis/#` | `analysis` | `symptoms`, `safety`, `metrics` | `run_id` |
| `telegraf-adaptation` | `thermoshift/adaptation/#` | `adaptation` | `plan` | `run_id` |
| `telegraf-simulation` (step 1.4) | `thermoshift/sim/disturbances`, `sim/faults` | `simulation` | `disturbances`, `faults` | `run_id`, `scenario`, `action`, `mode` |

* **Parser `json_v2`:** ogni campo numerico del JSON diventa un *field* InfluxDB. `run_id` diventa un *tag*, così si possono filtrare e confrontare run diversi. `rack_id` e `resource` vengono scartati perché ripetono informazioni già presenti nel tag e nel measurement.
* **Timestamp:** tempo reale di ingestione (decisione P3). Il tempo simulato è nel field `sim_time`.
* **Niente tag `topic`** (`topic_tag = ""`): l'informazione è già in measurement e tag, e si evita di aumentare la cardinalità.

---

### 3.6 `influxdb` — Knowledge Base

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | **Knowledge** condivisa |
| **Tecnologia** | `influxdb:2.7.11` (database *time-series*, linguaggio di query Flux) |
| **Accesso (sviluppo)** | UI e API su `http://localhost:8086`, utente `admin` / password `thermoshift-dev`, org `thermoshift`, token `thermoshift-dev-token` (modificabili in `.env`) |
| **Stato** | ✅ Step 1.3 |

**Che cosa fa.** Conserva tutta la storia del sistema, organizzata nei tre livelli della Spec §2.2:

| Bucket | Livello dati (Spec §2.2) | Chi ci scrive (sempre via Telegraf) | Chi lo legge | Measurement |
| :--- | :--- | :--- | :--- | :--- |
| `telemetry` | Measurements & Events | Slave | Master, Grafana | `rack` (tag `rack_id`), `crac`, `freecooling`, `loadbalancer`, `facility` |
| `analysis` | Metrics & Scores (+ sintomi e allarmi) | Master (Analyze) | Master, Grafana | `metrics`, `symptoms`, `safety` (dallo step 1.6) |
| `adaptation` | Adaptation Data Model | Master (Plan) | Master (memoria del ciclo precedente), Grafana | `plan` (dallo step 1.5) |
| `simulation` (step 1.4) | *Ground truth* della simulazione (non è Knowledge del Master) | sim-uncertainty | solo valutazione (KPI), Grafana; **mai il Master** | `disturbances`, `faults` |

Tutti i bucket hanno retention infinita: i run vanno conservati per i benchmark (Sezione 7 della Spec).

**Che cosa esegue.**
* Il server `influxd` sulla porta **8086**, con interfaccia web e API.
* **Al primo avvio** (volume vuoto):
  * il setup automatico (`DOCKER_INFLUXDB_INIT_*`) crea organizzazione, utente, token admin e bucket `telemetry`;
  * lo script [../influxdb/init/01-create-buckets.sh](../influxdb/init/01-create-buckets.sh) crea `analysis` e `adaptation`.

  Ai riavvii successivi nulla viene ricreato. Per ripartire da zero: `docker compose down -v`, che **cancella i dati**.
* I dati stanno nei volumi Docker `influxdb-data` e `influxdb-config`, quindi sopravvivono ai riavvii.
* **Healthcheck** `influx ping`: Telegraf e Grafana partono solo quando il database risponde.

**Verifica.**
* UI su `http://localhost:8086` → *Data Explorer*, oppure da riga di comando:
  ```powershell
  docker compose exec influxdb influx bucket list --org thermoshift --token thermoshift-dev-token
  ```
* Risultato osservato: i 3 bucket esistono. Nel bucket `telemetry` ci sono i measurement `crac`, `facility`, `freecooling`, `loadbalancer` e `rack` con `rack_id` = 1, 2, 3, tutti con `run_id=dev` e un punto ogni 5 s (un passo simulato).

---

### 3.7 `grafana` — Dashboard di osservabilità

| | |
| :--- | :--- |
| **Ruolo MAPE-K** | Osservabilità per l'operatore umano (non fa parte del loop) |
| **Tecnologia** | `grafana/grafana:11.3.1`, con provisioning da [../grafana/provisioning/](../grafana/provisioning/) e dashboard JSON in [../grafana/dashboards/](../grafana/dashboards/) |
| **Accesso (sviluppo)** | `http://localhost:3000`: visibile **senza login** in sola lettura; amministrazione con `admin` / `thermoshift` |
| **Stato** | ✅ Step 1.3 (pannello 1); completato nello step 2.8 |

**Che cosa fa.** Mostra in tempo reale l'andamento del sistema leggendo InfluxDB. La dashboard **"ThermoShift DC"** (cartella *ThermoShift DC*, impostata come home) contiene, in questa fase, la riga **"1 · Termo-igrometrico e soglie di sicurezza"** (Spec §6.3, punto 1):

| Pannello | Contenuto | Soglie visualizzate |
| :--- | :--- | :--- |
| *T_in massima* (stat) | la più alta tra le $T_{in,i}$ correnti | verde < 30 °C, arancio 30–35 °C, rosso ≥ 35 °C |
| *RH_in sala* (stat) | $RH_{in}$ corrente | verde nella banda morta 40–55 %, arancio 20–40 % e 55–80 %, rosso fuori da 20–80 % |
| *Potenza totale* (stat) | $P_{tot}$ dal contatore `facility` | — |
| *PUE istantaneo* (stat) | PUE dal contatore `facility` | verde < 1.6, arancio 1.6–2.0, rosso ≥ 2.0 |
| *Temperature di ingresso rack e temperatura esterna* | $T_{in,1..3}$ (linee continue), $T_{ext}$ (tratteggiata) | linea e area rossa sopra **35 °C** (Hard Goal 1) |
| *Umidità relativa interna ed esterna* | $RH_{in}$, $RH_{ext}$ (tratteggiata) | fascia verde **40–55 %** (banda morta), fasce rosse **< 20 %** e **> 80 %** |

La variabile **Run** in alto (`run_id`, letta dai tag di InfluxDB) filtra tutti i pannelli. Servirà per confrontare run diversi nell'Iterazione 3. La dashboard si aggiorna ogni 5 s. Nei prossimi step arrivano i comandi del Master (1.5) e gli eventi di emergenza (1.7).

**Che cosa esegue.**
* Il server Grafana sulla porta **3000**.
* All'avvio carica automaticamente dai file versionati nel repository (*provisioning as code*: nessuna configurazione manuale):
  * la **datasource** `InfluxDB ThermoShift` (uid `influxdb-thermoshift`, linguaggio Flux, token da variabile d'ambiente);
  * la **dashboard**, ricaricata ogni 30 s dal file JSON.
* Le modifiche fatte dalla UI non vengono salvate (`allowUiUpdates: false`): **la fonte di verità è il JSON** nel repository, così la dashboard è versionata insieme al codice.

**Verifica.**
* `http://localhost:3000` → la home mostra la dashboard con le curve che si aggiornano.
* Risultato osservato via API:
  * `/api/health` → `database: ok`;
  * health della datasource → *"datasource is working. 5 buckets found"*;
  * tutte le query dei 6 pannelli restituiscono le serie attese (`T_in rack 1..3`, `T_ext`, `RH_in`, `RH_ext`, `P_tot`, `PUE`) senza errori.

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
* `docker compose --profile test run --rm tests` lancia `pytest` sui percorsi elencati in `pytest.ini`:
  * `shared/thermoshift_core/tests`, 45 test;
  * `sim-datacenter/tests`, 61 test (44 dello step 1.2 + 17 su guasti, clock e disturbi dello step 1.4);
  * `sim-uncertainty/tests`, 30 test;
  * `tests/test_infrastructure.py`, 7 test. Senza avviare lo stack, controllano che la configurazione resti coerente con il codice: l'instradamento topic → bucket di Telegraf coincide con `topics.BUCKET_ROUTING`; ogni topic di telemetria ha esattamente una regola di parsing; i bucket usati esistono; lo script di init ha fine riga LF; i pannelli Grafana usano la datasource provisionata; Telegraf e Grafana hanno lo stesso token di InfluxDB.

  Totale attuale: **143 test**. Nei prossimi step si aggiungono i test di `master-ap/` e, nello step 1.7, il test di integrazione `tests/integration/test_iteration1.py`.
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
| 1.2 | 2026-12-15 | **P3 deciso** (Spec §6.2: $\Delta t$ = 5 s simulati, `SIM_SPEEDUP`, `sim_time`). `sim-datacenter`: Plant thread-safe, 7 Slave (LB, Rack 1–3, CRAC, Free Cooling + contatore `facility`, nuovo topic `telemetry/facility` aggiunto alla Spec §2.2), Runner, `main.py` con cadenza su orologio monotono e arresto pulito su SIGTERM; servizio compose `sim-datacenter`. **Verifica:** 89/89 test (45 core + 44 sim). Integrazione: telemetria dei 7 touchpoint ricevuta; comando CRAC e ventola → $T_{in,2}$ da 23.83 a 20.57 °C; comando fuori range limitato, comandi malformati rifiutati senza effetti. |
| 1.3 | 2026-12-15 | **P5 deciso** (Spec §2.2: Telegraf unico scrittore, instradamento topic → bucket, topic `analysis/*` e `adaptation/*`). `influxdb` 2.7.11 con setup automatico e script per i bucket `analysis`/`adaptation`; `telegraf` 1.32.3 con 3 input MQTT e instradamento per tag `bucket`; `grafana` 11.3.1 con datasource e dashboard provisionate (riga 1 della Spec §6.3); `topics.BUCKET_ROUTING`; `tests/test_infrastructure.py`, 7 controlli di coerenza tra codice e configurazione. **Verifica:** 96/96 test; bucket creati; dati di 5 measurement con tag `rack_id` e `run_id` in InfluxDB; datasource Grafana OK; le query dei 6 pannelli restituiscono le serie attese. |
| 1.4 | 2026-12-15 | **P8 deciso** (Spec §6.2: guasti `reported`/`silent`, riparazione; disturbi sincronizzati sul clock simulato; bucket *ground truth* `simulation`, Spec §2.2). `sim-uncertainty`: profili (ciclo giornaliero, gradini, deriva, rumore deterministico da seed), scenari YAML con validazione rigorosa (`baseline`, `fan_fault`), iniettore guidato da `thermoshift/sim/clock`. `sim-datacenter`: integrità fisica e flag riportato separati, pubblicazione del clock, ricezione e validazione di disturbi e guasti. Telegraf: quarto input → bucket `simulation`. **Verifica:** 143/143 test. Un test sulla lisciatura della deriva aveva una soglia arbitraria: sostituita con autocorrelazione e limite analitico. Integrazione: guasto silent esattamente a t = 600 s, rack 2 oltre i 35 °C a t = 1200 s in assenza di controllo, ground truth in InfluxDB. |
