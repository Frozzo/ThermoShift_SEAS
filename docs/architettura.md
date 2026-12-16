# Architettura di ThermoShift DC: chi fa cosa e come si parlano

> Questo documento spiega il sistema **in linea di principio**: quali parti esistono, che compito ha ciascuna, quali dati si scambiano e dove si trova ogni fase del ciclo MAPE-K. Le sezioni 1–9 non entrano nel codice; la [sezione 10](#10-mappa-dei-file-cosa-fa-ogni-file) è la mappa **file per file**, con i percorsi completi dei messaggi da un file all'altro.
> Il dettaglio componente per componente è in [iterazione-1.md](iterazione-1.md); le equazioni e le regole sono nella [Specifica](../thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md).

---

## 1. L'idea in breve

Il progetto contiene **un Data Center finto** e **un sistema che lo gestisce da solo**.

* Il Data Center finto è una piccola sala con 3 rack di server, un condizionatore (CRAC) con umidificatore e deumidificatore, una serranda di free cooling che fa entrare aria esterna e un bilanciatore che distribuisce i job tra i rack. Si scalda, si raffredda, consuma energia e riceve traffico come una sala vera.
* Il sistema di gestione (il **Master**) osserva la sala attraverso i sensori e decide ogni 15 secondi simulati come regolare raffreddamento, umidità e carico. L'obiettivo è tenere i rack sotto i 35 °C, l'umidità nei limiti e non perdere job, consumando il meno possibile.

Per rendere la prova realistica c'è un terzo attore, l'**ambiente**: meteo esterno che cambia, traffico che va e viene, guasti improvvisi. Il Master non lo controlla e non lo conosce in anticipo.

Il sistema si divide quindi in tre ruoli:

| Ruolo | Analogia nel mondo reale | Container |
| :--- | :--- | :--- |
| **La sala** (impianto + sensori + attuatori) | l'edificio con le sue macchine | `sim-datacenter` |
| **L'ambiente** (meteo, traffico, guasti) | il clima e gli imprevisti | `sim-uncertainty` |
| **Il cervello** (sistema autonomo) | il software di gestione dell'edificio | `master-ap` |

In mezzo c'è l'**infrastruttura**, che trasporta, salva e mostra i dati: `mosquitto` (posta), `telegraf` (archivista), `influxdb` (archivio), `grafana` (cruscotto).

---

## 2. La mappa completa

```mermaid
flowchart LR
    subgraph AMBIENTE["Ambiente simulato"]
        UNC["sim-uncertainty<br/>meteo · traffico · guasti"]
    end

    subgraph SALA["Sala simulata · sim-datacenter"]
        PLANT["Impianto<br/>stato fisico vero"]
        SLAVES["Slave<br/>sonde ed effettori"]
        PLANT <--> SLAVES
    end

    MQTT(("Mosquitto<br/>broker MQTT"))
    TEL["Telegraf"]
    DB[("InfluxDB<br/>Knowledge")]
    GRAF["Grafana"]

    subgraph MASTER["Cervello · master-ap"]
        AN["Analyze"]
        PL["Plan"]
        EX["Execute"]
        AN --> PL --> EX
    end

    CORE{{"thermoshift_core<br/>fisica condivisa"}}

    SLAVES -- "telemetria" --> MQTT
    MQTT -- "comandi" --> SLAVES
    PLANT -- "orologio" --> MQTT
    MQTT -- "orologio" --> UNC
    UNC -- "disturbi e guasti" --> MQTT
    MQTT -- "disturbi e guasti" --> PLANT

    MQTT --> TEL --> DB
    DB -- "lettura" --> AN
    EX -- "comandi" --> MQTT
    AN -- "sintomi, allarmi" --> MQTT
    PL -- "registro decisioni" --> MQTT
    DB --> GRAF

    CORE -. "usata per avanzare il mondo" .-> PLANT
    CORE -. "usata per prevedere" .-> PL
```

**Mosquitto è l'unico punto d'incontro.** Nessun container chiama direttamente un altro: ognuno pubblica messaggi su un *topic* (un indirizzo, ad esempio `thermoshift/telemetry/rack/2`) e riceve quelli dei topic a cui si è iscritto. Si può quindi sostituire o riavviare un pezzo senza toccare gli altri.

---

## 3. Chi fa cosa, container per container

### 3.1 `sim-datacenter`: la sala

Contiene due cose distinte.

**L'impianto (la "verità fisica").** Tiene lo stato vero della sala:

* temperatura dell'aria in ingresso a ciascun rack;
* umidità relativa della sala;
* coda di job in attesa su ciascun rack;
* job persi (quando una coda trabocca).

Ogni **5 secondi simulati** fa avanzare il mondo di un passo. Prende i comandi attualmente in vigore e i disturbi del momento (temperatura e umidità esterne, traffico in arrivo), calcola con le equazioni fisiche il nuovo stato e ricava le grandezze misurabili: potenza assorbita, PUE, giri delle ventole, temperatura in uscita.

**Gli Slave (sonde ed effettori).** Sono 7 "dispositivi" virtuali che fanno da interfaccia tra impianto e mondo esterno, come il firmware di una macchina vera:

| Slave | Cosa misura (sonda) | Cosa accetta (effettore) |
| :--- | :--- | :--- |
| `rack/1`, `rack/2`, `rack/3` | temperatura in ingresso e in uscita, utilizzo CPU, coda, giri ventola, stato ventola dichiarato, job persi, potenza | frequenza CPU, velocità ventola |
| `crac` | temperatura di mandata, umidità sala, potenza | potenza compressore, ventilatore CRAC, umidificatore, deumidificatore |
| `freecooling` | temperatura e umidità esterne, potenza | apertura serranda |
| `loadbalancer` | traffico in arrivo, coda globale, job serviti e persi | quota di traffico per ogni rack |
| `facility` | potenza IT, potenza raffreddamento, potenza totale, PUE | — (solo sonda, è il contatore di sala) |

Gli Slave **controllano i comandi** prima di applicarli: scartano quelli malformati e riportano nei limiti i valori fuori scala. Ad esempio umidificatore e deumidificatore non possono lavorare insieme, e le quote del bilanciatore devono sommare a 1.

> Perché impianto e Slave stanno nello stesso container? In una sala vera i sensori sono attaccati alle macchine. Qui basta che **verso il Master** gli Slave parlino solo via MQTT: il Master non vede mai l'impianto, vede solo ciò che le sonde pubblicano.

### 3.2 `sim-uncertainty`: l'ambiente e gli imprevisti

È il "regista" dello scenario. Non simula nulla della sala: decide **cosa succede fuori e cosa si rompe**. Legge uno scenario da `config/scenarios/` (ad esempio `stress_test.yaml`) e produce:

* **Disturbi** a ogni passo:
  * temperatura esterna e umidità esterna, con ciclo giornaliero, deriva lenta e rumore;
  * traffico in arrivo (job al secondo), con eventuali picchi a gradino.
* **Guasti** in istanti precisi, ad esempio "a 600 s la ventola del rack 2 si ferma in modo silenzioso" e "a 3600 s viene riparata".

Tre caratteristiche importanti:

1. **Segue l'orologio della sala.** Non ha un tempo suo. A ogni passo `sim-datacenter` pubblica "sono al passo k" e `sim-uncertainty` risponde con i disturbi del passo successivo. Se si accelera la simulazione (`SIM_SPEEDUP`), l'ambiente accelera insieme senza perdere sincronia.
2. **È riproducibile.** Il "caso" è generato da un *seed*: stesso scenario e stesso seed danno esattamente lo stesso meteo, lo stesso traffico e gli stessi guasti. Così si possono confrontare strategie diverse a parità di condizioni.
3. **Registra la verità.** Disturbi e guasti finiscono nell'archivio (bucket `simulation`) come **ground truth**: servono a noi per valutare il Master, ad esempio "quanto ha impiegato a scoprire il guasto?". Il Master **non li legge mai**.

> Perché separarlo dalla sala? Così l'impianto resta pura fisica e gli imprevisti si cambiano scrivendo un file YAML, senza toccare il simulatore. Inoltre è garantito che il Master non possa "sbirciare" il futuro.

### 3.3 `master-ap`: il cervello (Autonomic Manager)

È l'unico componente che **prende decisioni**. Contiene le fasi Analyze, Plan ed Execute del ciclo MAPE-K, più il proprio accesso alla Knowledge (sezione 4). Due regole fisse:

* **legge solo da InfluxDB**, mai direttamente dagli Slave;
* **scrive solo su MQTT**: comandi agli Slave, sintomi e allarmi, registro delle decisioni.

### 3.4 L'infrastruttura

| Container | Ruolo | Analogia |
| :--- | :--- | :--- |
| `mosquitto` | broker MQTT: riceve ogni messaggio e lo consegna a chi è iscritto a quel topic | l'ufficio postale |
| `telegraf` | ascolta i topic e scrive i messaggi nell'archivio giusto. **È l'unico che scrive in InfluxDB** | l'archivista |
| `influxdb` | database di serie temporali: ogni misura con il suo istante. È la **Knowledge** del MAPE-K | l'archivio |
| `grafana` | dashboard che legge InfluxDB e mostra grafici. Non decide nulla | il cruscotto |

---

## 4. Dove sta davvero il MAPE-K

MAPE-K = **M**onitor, **A**nalyze, **P**lan, **E**xecute sopra una **K**nowledge condivisa. Nel progetto **non sta tutto in un posto**: è distribuito secondo il pattern *Hybrid Master/Slave*. Le fasi a contatto con l'hardware (Monitor, Execute) sono vicine alle macchine, quelle "di ragionamento" (Analyze, Plan) sono centralizzate nel Master.

| Fase | Dove si trova | Cosa fa, in parole semplici |
| :--- | :--- | :--- |
| **Monitor** | **sonde degli Slave** in `sim-datacenter` → Mosquitto → Telegraf | misura la sala e consegna i dati all'archivio. Nel Master, il modulo `knowledge` raccoglie le ultime letture e lo storico recente in un'unica "fotografia" della sala |
| **Knowledge** | **InfluxDB** (4 bucket, sezione 6) + i file di configurazione `physics.yaml` e `controller.yaml` | la memoria del sistema: misure passate, sintomi, decisioni prese, modello fisico e regole |
| **Analyze** | `master-ap`, modulo `analyze` | trasforma i numeri in **diagnosi**: tendenza delle temperature, tempo stimato prima dei 35 °C, ventole incoerenti (giri molto più bassi di quelli attesi per la velocità comandata, rack che si scalda), soglie superate. Produce **sintomi** e **allarmi** |
| **Plan** | `master-ap`, modulo `plan` | decide il nuovo set di comandi. Oggi c'è la **strategia reattiva** (regole a soglie con isteresi), avvolta dal **Fallback Safety-First**, che prende il controllo quando arriva un allarme critico |
| **Execute** | `master-ap`, modulo `execute` (spedizione) → Mosquitto → **effettori degli Slave** in `sim-datacenter` | il Master spedisce solo i comandi che cambiano; ogni Slave li verifica e li applica all'impianto |

Il ciclo è **esterno** (*External MAPE-K*): il sistema gestito (la sala) non contiene logica di adattamento. Tutta l'intelligenza è nel Master, che potrebbe essere sostituito con un'altra strategia senza toccare la sala. È quello che faremo in Iterazione 2 con il Planner predittivo.

---

## 5. Dove sono le simulazioni fisiche

La fisica sta **in un solo posto**: la libreria condivisa `shared/thermoshift_core`. È la *Single Source of Truth*, cioè un'unica versione delle equazioni usata da due componenti con scopi diversi:

| Chi la usa | Perché |
| :--- | :--- |
| `sim-datacenter` | per **far avanzare il mondo**: è la "realtà" della simulazione |
| `master-ap` | per **prevedere** cosa succederebbe con certi comandi. Oggi la usa il Fallback per scegliere di quanto rallentare le CPU di un rack caldo. In Iterazione 2 la userà il Planner per valutare migliaia di piani alternativi |

Cosa descrivono le equazioni, a parole:

* **Temperatura di ogni rack.** Sale con il calore prodotto dai server, che cresce con l'utilizzo CPU. Scende grazie a ventole del rack, CRAC e free cooling, e ogni raffreddamento conta solo se l'aria che porta è più fredda del rack. Ogni rack ha una sua "inerzia termica", quindi reagisce con ritardo.
* **Umidità della sala.** Tende verso l'umidità esterna quando la serranda è aperta. Umidificatore e deumidificatore agiscono solo fuori dalla banda 40–55 %: dentro la banda sono spenti e non consumano (interblocco dell'igrostato).
* **Code di lavoro.** Ogni rack riceve la sua quota di traffico e lo serve in proporzione alla frequenza CPU. Se la coda supera la capacità, i job in eccesso vanno persi.
* **Energia.** Potenza dei server (da inattivi a pieno carico), delle ventole, del compressore, di umidificatore e deumidificatore, della serranda. Da queste si calcolano potenza totale e **PUE** (potenza totale / potenza IT; più vicino a 1 = più efficiente).

I numeri che caratterizzano la sala (inerzie, capacità, potenze massime dei 3 rack, setpoint di mandata 18 °C…) sono in `config/physics.yaml`, letto da entrambi.

> Il Master usa le stesse equazioni, ma **non lo stato vero**: parte da ciò che legge in archivio, cioè le misure delle sonde. Se una sonda mente (guasto silenzioso), il Master deve accorgersene ragionando, come in una sala reale.

---

## 6. I dati: cosa viaggia e dove finisce

### 6.1 Regole comuni a tutti i messaggi

* Ogni messaggio è un **JSON** e contiene `run_id` (quale esperimento) e `sim_time` (secondi simulati dall'inizio). Così più esperimenti convivono nello stesso archivio e si confrontano.
* I **comandi** sono normalizzati tra 0 e 1 (0 = spento, 1 = massimo). Le **misure** sono in unità fisiche (°C, %, kW, job/s, RPM).

### 6.2 I quattro flussi

| Flusso | Da → A | Topic | Contenuto | Bucket InfluxDB |
| :--- | :--- | :--- | :--- | :--- |
| **Telemetria** (Monitor) | Slave → Knowledge | `thermoshift/telemetry/...` (rack/1-3, crac, freecooling, loadbalancer, facility) | le misure delle sonde, a ogni passo da 5 s | `telemetry` |
| **Comandi** (Execute) | Master → Slave | `thermoshift/commands/...` (rack/1-3, crac, freecooling, loadbalancer) | i nuovi valori per gli attuatori, solo quando cambiano (e un re-invio completo periodico) | — (non archiviati; l'effetto si vede nella telemetria) |
| **Analisi e decisioni** | Master → Knowledge | `thermoshift/events/symptoms`, `thermoshift/alerts/safety`, `thermoshift/analysis/metrics`, `thermoshift/adaptation/plan` | sintomi, allarmi, metriche di analisi; per ogni decisione il **registro di adattamento**: strategia, emergenza sì/no, comandi scelti, motivazione, tempo di calcolo | `analysis`, `adaptation` |
| **Simulazione interna** | sala ↔ ambiente | `thermoshift/sim/clock`, `thermoshift/sim/disturbances`, `thermoshift/sim/faults` | orologio (passo, istante), disturbi del passo successivo, guasti e riparazioni | `simulation` (solo disturbi e guasti, come ground truth) |

### 6.3 L'archivio (InfluxDB)

| Bucket | Chi lo riempie | Chi lo legge |
| :--- | :--- | :--- |
| `telemetry` | sonde degli Slave (via Telegraf) | **Master** (unica fonte delle sue decisioni), Grafana |
| `analysis` | Analyze del Master (via Telegraf) | Grafana, test di accettazione |
| `adaptation` | Plan del Master (via Telegraf) | Grafana, test di accettazione |
| `simulation` | `sim-uncertainty` (via Telegraf) | solo Grafana e test: **mai il Master** |

---

## 7. Una decisione, passo per passo

Un esempio concreto: il guasto silenzioso della ventola del rack 2 nello scenario `stress_test`.

```mermaid
sequenceDiagram
    participant U as sim-uncertainty
    participant S as sim-datacenter<br/>(impianto + Slave)
    participant B as Mosquitto
    participant T as Telegraf + InfluxDB
    participant M as master-ap

    S->>B: orologio "passo k, t = 595 s"
    B->>U: orologio
    U->>B: disturbi del passo k+1 + guasto "ventola rack 2, silenzioso"
    B->>S: disturbi e guasto
    Note over S: la ventola del rack 2 si ferma:<br/>0 giri, ma dichiara ancora "ok"
    loop ogni 5 s simulati
        S->>B: telemetria (temperature, giri, potenze...)
        B->>T: archiviata nel bucket telemetry
    end
    Note over M: ogni 15 s simulati
    M->>T: legge ultime misure + storico recente
    Note over M: Analyze: "rack 2: giri 0% dell'atteso<br/>ma ventola dichiarata ok → anomalia"
    M->>B: sintomo FAN_ANOMALY
    Note over M: Plan: tolgo carico al rack 2,<br/>lo sposto sui rack sani (max 90%)
    M->>B: comandi (nuove quote al bilanciatore, CRAC...)
    B->>S: comandi → gli Slave li verificano e applicano
    M->>B: registro della decisione
    B->>T: sintomo e registro archiviati
```

In sintesi, ogni **15 secondi simulati** (cioè ogni 3 passi della sala):

1. **Monitor:** le sonde hanno già pubblicato 3 volte; Telegraf ha archiviato tutto.
2. Il Master **legge** dall'archivio l'ultima fotografia della sala e lo storico recente. Se i dati sono vecchi o incompleti, salta il turno invece di decidere alla cieca.
3. **Analyze:** calcola tendenze, tempo stimato al limite, coerenza delle ventole; pubblica sintomi e allarmi.
4. **Plan:** la strategia sceglie i comandi. Se c'è un allarme critico, il Fallback Safety-First prende il comando: raffreddamento al massimo e, se serve, CPU rallentate sul rack a rischio, con il livello scelto simulando i 30 s successivi con la fisica condivisa.
5. **Execute:** spedisce i comandi cambiati agli Slave, che li applicano dal passo successivo.
6. Pubblica il **registro della decisione** nella Knowledge.

---

## 8. Il tempo

* La sala avanza a passi di **5 s simulati**. `SIM_SPEEDUP` decide quanto in fretta: 1 = tempo reale, 10 = 10 volte più veloce.
* L'**orologio è uno solo** ed è quello della sala. L'ambiente lo segue (risponde a ogni passo) e il Master lo legge dai dati archiviati (`sim_time`), decidendo ogni 15 s **simulati**. Così il comportamento è identico a qualsiasi velocità.

---

## 9. I file di configurazione

| File | Cosa descrive | Chi lo legge |
| :--- | :--- | :--- |
| `config/physics.yaml` | la sala: passo di simulazione, caratteristiche dei 3 rack, CRAC, free cooling, banda di umidità | `sim-datacenter` e `master-ap` (stessa fisica) |
| `config/controller.yaml` | le regole del Master: periodo di decisione, limiti di sicurezza, soglie di analisi, bande della strategia reattiva, parametri del fallback | solo `master-ap` |
| `config/scenarios/*.yaml` | gli esperimenti: durata, seed, meteo, traffico, guasti (`baseline`, `fan_fault`, `stress_test`) | solo `sim-uncertainty` |
| `.env` / variabili d'ambiente | quale scenario, quale `run_id`, quale velocità, credenziali di sviluppo | `docker-compose.yml` |

---

## 10. Mappa dei file: cosa fa ogni file

Ogni file Python ha in testa un blocco di commento **"Ruolo nel sistema"** che ripete in breve quanto scritto qui. Nei punti chiave del codice ci sono commenti in italiano.

### 10.1 Le cartelle a colpo d'occhio

```text
ThermoShift_SEAS/
├── shared/thermoshift_core/   libreria comune: fisica, modelli dei dati, nomi dei topic, messaggistica MQTT
├── sim-datacenter/            la sala: impianto + 7 Slave
├── sim-uncertainty/           l'ambiente: profili di meteo e traffico, scenari, guasti
├── master-ap/                 il cervello: knowledge, analyze, plan, execute, ciclo principale
├── config/                    physics.yaml, controller.yaml, scenarios/
├── mosquitto/                 configurazione del broker MQTT
├── telegraf/                  regole "topic MQTT → bucket InfluxDB"
├── influxdb/                  script che crea i bucket al primo avvio
├── grafana/                   provisioning (datasource, dashboard) e la dashboard in JSON
├── tests/                     test dell'infrastruttura e test di accettazione end-to-end
├── tools/                     script che esegue l'accettazione (3 scenari + verifica)
├── docs/                      documentazione (questo file, iterazione-1.md)
└── docker-compose.yml         come si costruiscono, configurano e collegano tutti i container
```

### 10.2 La forma comune di un componente Python

I quattro componenti Python (`shared/thermoshift_core`, `sim-datacenter`, `sim-uncertainty`, `master-ap`) sono organizzati allo stesso modo:

| Elemento | Cosa fa |
| :--- | :--- |
| `pyproject.toml` | la "carta d'identità" del pacchetto: nome, versione, dipendenze (es. `master-ap` dipende da `thermoshift-core`, `influxdb-client`, `scipy`). Serve a `pip install` dentro il Dockerfile |
| `src/<nome_pacchetto>/` | il codice. `__init__.py` marca la cartella come pacchetto Python ed elenca cosa esporta |
| `src/<pacchetto>/main.py` | (solo nei 3 servizi) il punto di avvio del container: `python -m <pacchetto>.main` |
| `tests/` | i **test unitari** del componente. Verificano un pezzo alla volta, **senza** broker né database: i messaggi MQTT vengono intercettati da una finta funzione `publish`, i dati di InfluxDB sono sostituiti da fotografie costruite a mano |
| `tests/conftest.py` | file speciale di pytest: prepara gli oggetti comuni a tutti i test della cartella (le *fixture*), ad esempio i parametri fisici, un impianto già pronto, una fotografia della sala "nominale" |
| `Dockerfile` | (solo nei 3 servizi) la ricetta del container: parte da Python 3.12, installa `thermoshift_core` + il servizio, crea un utente senza privilegi, avvia `main.py`. Le cartelle `config/` non sono copiate: vengono montate da `docker-compose.yml` in sola lettura |

### 10.3 `shared/thermoshift_core`: la libreria comune

Non è un container: è installata dentro `sim-datacenter`, `master-ap` e `sim-uncertainty`.

| File | Cosa fa |
| :--- | :--- |
| [`models.py`](../shared/thermoshift_core/src/thermoshift_core/models.py) | il vocabolario dei dati: stato della sala, comandi, disturbi. Ogni concetto esiste in forma "leggibile" (per i messaggi) e in forma NumPy (per le equazioni, anche su N piani insieme). `ControlVector.sanitized()` rende fisicamente possibile un comando (usato dagli Slave) |
| [`params.py`](../shared/thermoshift_core/src/thermoshift_core/params.py) | legge `config/physics.yaml`, controlla i valori (anche la stabilità numerica) e li espone come parametri di sola lettura |
| [`physics.py`](../shared/thermoshift_core/src/thermoshift_core/physics.py) | **le equazioni della sala**: temperatura dei rack, umidità, igrostato, temperatura in uscita, giri delle ventole. `step()` fa avanzare l'intera sala di un passo |
| [`workload.py`](../shared/thermoshift_core/src/thermoshift_core/workload.py) | code di lavoro: traffico per rack, job serviti, utilizzo CPU, job persi |
| [`power.py`](../shared/thermoshift_core/src/thermoshift_core/power.py) | consumi di ogni componente, potenza IT, di raffreddamento, totale e PUE |
| [`topics.py`](../shared/thermoshift_core/src/thermoshift_core/topics.py) | elenco ufficiale dei topic MQTT e del bucket InfluxDB in cui finisce ciascun gruppo |
| [`messaging.py`](../shared/thermoshift_core/src/thermoshift_core/messaging.py) | codifica e decodifica JSON, creazione del client MQTT, connessione al broker con tentativi ripetuti |
| `tests/` | test delle proprietà fisiche (più carico → più caldo, ventola guasta → niente raffreddamento, igrostato, 1 sala = N piani), conservazione dei job, consumi, validazione dei parametri |

### 10.4 `sim-datacenter`: la sala

| File | Cosa fa |
| :--- | :--- |
| [`main.py`](../sim-datacenter/src/sim_datacenter/main.py) | avvio: crea impianto e Slave, si collega a Mosquitto, si iscrive a comandi e ingressi di simulazione, poi esegue un passo ogni `dt / SIM_SPEEDUP` secondi reali |
| [`config.py`](../sim-datacenter/src/sim_datacenter/config.py) | impostazioni del run dalle variabili d'ambiente: `RUN_ID`, `SIM_SPEEDUP`, disturbi iniziali, stato iniziale (24 °C, 47 %) |
| [`plant.py`](../sim-datacenter/src/sim_datacenter/plant.py) | **l'impianto**: custodisce lo stato vero e i comandi in vigore; `tick()` chiama `physics.step`. Gestisce i guasti alle ventole (vero stato fisico e stato *dichiarato* dalla sonda, diversi nel guasto silenzioso) |
| [`runner.py`](../sim-datacenter/src/sim_datacenter/runner.py) | il collante: a ogni passo fa avanzare l'impianto, pubblica la telemetria dei 7 Slave e l'orologio; smista i messaggi in arrivo (comandi → Slave, disturbi e guasti → impianto) |
| [`sim_inputs.py`](../sim-datacenter/src/sim_datacenter/sim_inputs.py) | controlla e interpreta i messaggi di `sim-uncertainty` (disturbi, guasto, riparazione) |
| [`slaves/base.py`](../sim-datacenter/src/sim_datacenter/slaves/base.py) | comportamento comune degli Slave: costruzione della telemetria (sonda), validazione e applicazione dei comandi (effettore), contatori di comandi accettati, rifiutati e corretti |
| [`slaves/rack.py`](../sim-datacenter/src/sim_datacenter/slaves/rack.py) | Slave di un rack (×3): temperature, utilizzo, coda, giri e stato ventola, potenze ↔ frequenza CPU e velocità ventola |
| [`slaves/crac.py`](../sim-datacenter/src/sim_datacenter/slaves/crac.py) | Slave del CRAC: mandata, umidità, potenza ↔ compressore, ventilatori, umidificatore, deumidificatore |
| [`slaves/freecooling.py`](../sim-datacenter/src/sim_datacenter/slaves/freecooling.py) | Slave della serranda: temperatura e umidità **esterne** ↔ apertura |
| [`slaves/loadbalancer.py`](../sim-datacenter/src/sim_datacenter/slaves/loadbalancer.py) | Slave del bilanciatore: traffico, code, job persi ↔ quote per rack |
| [`slaves/facility.py`](../sim-datacenter/src/sim_datacenter/slaves/facility.py) | contatore di energia (solo sonda): potenza IT, di raffreddamento, totale, PUE |
| [`slaves/__init__.py`](../sim-datacenter/src/sim_datacenter/slaves/__init__.py) | crea i 7 Slave |
| `tests/` | **pacchetto test della sala**: avanzamento del tempo e coerenza delle fotografie (`test_plant`), campi delle sonde e validazione dei comandi (`test_slaves`), collante MQTT e variabili d'ambiente (`test_runner_config`), disturbi e guasti reported/silent (`test_sim_inputs`). Nessun broker: `conftest.py` sostituisce `publish` con una lista che registra i messaggi |

### 10.5 `sim-uncertainty`: l'ambiente

| File | Cosa fa |
| :--- | :--- |
| [`main.py`](../sim-uncertainty/src/sim_uncertainty/main.py) | avvio: carica lo scenario, si iscrive all'orologio della sala e resta in ascolto (non ha un tempo proprio) |
| [`config.py`](../sim-uncertainty/src/sim_uncertainty/config.py) | `RUN_ID`, `SCENARIO`, cartella degli scenari, `SEED` opzionale |
| [`scenario.py`](../sim-uncertainty/src/sim_uncertainty/scenario.py) | legge e controlla gli scenari YAML (meteo, traffico, eventi). `DisturbanceModel` restituisce i 3 disturbi a un istante dato |
| [`profiles.py`](../sim-uncertainty/src/sim_uncertainty/profiles.py) | costruisce un segnale: media + ciclo giornaliero + gradini/rampe + deriva lenta + rumore, con casualità riproducibile dal seed |
| [`injector.py`](../sim-uncertainty/src/sim_uncertainty/injector.py) | a ogni battito d'orologio pubblica i disturbi del passo successivo e gli eventi (guasti/riparazioni) arrivati a scadenza |
| `tests/` | **pacchetto test dell'ambiente**: forma dei segnali e riproducibilità (`test_profiles`), lettura degli scenari veri di `config/scenarios/` e comportamento dell'injector (`test_scenario_injector`) |

### 10.6 `master-ap`: il cervello

| File | Fase MAPE-K | Cosa fa |
| :--- | :--- | :--- |
| [`main.py`](../master-ap/src/master_ap/main.py) | — | avvio: carica impostazioni, regole e fisica, monta il ciclo e lo interroga ogni secondo reale |
| [`config.py`](../master-ap/src/master_ap/config.py) | — | impostazioni da variabili d'ambiente (`RUN_ID`, strategia, InfluxDB) e da `controller.yaml`, con controlli di coerenza |
| [`loop.py`](../master-ap/src/master_ap/loop.py) | tutte | **il ciclo MAPE-K**: lettura → Analyze → Plan → Execute → registro della decisione, una volta ogni 15 s simulati |
| [`knowledge/influx_reader.py`](../master-ap/src/master_ap/knowledge/influx_reader.py) | Monitor / Knowledge | le query Flux al bucket `telemetry`: ultima misura di ogni sonda + storico recente. **Unico punto in cui il Master legge dati** |
| [`knowledge/snapshot.py`](../master-ap/src/master_ap/knowledge/snapshot.py) | Monitor / Knowledge | trasforma le righe lette nella "fotografia della sala"; se manca un dato, il Master salta il turno |
| [`analyze/trends.py`](../master-ap/src/master_ap/analyze/trends.py) | Analyze | velocità di riscaldamento con regressione lineare sugli ultimi 60 s |
| [`analyze/horizon.py`](../master-ap/src/master_ap/analyze/horizon.py) | Analyze | *disaster horizon*: secondi stimati prima dei 35 °C |
| [`analyze/anomaly.py`](../master-ap/src/master_ap/analyze/anomaly.py) | Analyze | diagnosi di coerenza delle ventole (giri attesi vs misurati + riscaldamento) |
| [`analyze/analyzer.py`](../master-ap/src/master_ap/analyze/analyzer.py) | Analyze | mette insieme le analisi e produce sintomi, allarmi e metriche |
| [`analyze/messages.py`](../master-ap/src/master_ap/analyze/messages.py) | Analyze → Knowledge | impacchetta i risultati in messaggi MQTT per Telegraf |
| [`plan/strategy.py`](../master-ap/src/master_ap/plan/strategy.py) | Plan | interfaccia comune delle strategie (Strategy Pattern) e scelta della strategia da `MASTER_STRATEGY` |
| [`plan/reactive.py`](../master-ap/src/master_ap/plan/reactive.py) | Plan | strategia reattiva a soglie: la baseline di confronto |
| [`plan/fallback.py`](../master-ap/src/master_ap/plan/fallback.py) | Plan | Fallback Safety-First (Decorator): emergenza al primo allarme critico, rallentamento CPU scelto con la fisica condivisa |
| [`execute/dispatcher.py`](../master-ap/src/master_ap/execute/dispatcher.py) | Execute | divide la decisione in 6 comandi MQTT e invia solo quelli cambiati (più un re-invio periodico completo) |
| `tests/` | — | **pacchetto test del Master**: fotografie della sala (`test_knowledge`), Analyze (`test_analyze`), regole reattive (`test_reactive`), Fallback (`test_fallback`), ritmo del ciclo e dispatcher (`test_loop_dispatch`). `conftest.py` costruisce fotografie finte ma realistiche, quindi niente InfluxDB |

### 10.7 L'infrastruttura (file di configurazione)

| File | Cosa fa |
| :--- | :--- |
| [`docker-compose.yml`](../docker-compose.yml) | descrive **tutti i container**: immagine o Dockerfile, porte esposte, variabili d'ambiente (`RUN_ID`, `SCENARIO`, `SIM_SPEEDUP`, token…), cartelle montate (`config/` in sola lettura), ordine di avvio (`depends_on` + controlli di salute). Il servizio `tests` parte solo con `--profile test` |
| [`.env.example`](../.env.example) | modello del file `.env` con le variabili modificabili (porte, credenziali di sviluppo). Il `.env` vero non va nel repository |
| [`mosquitto/config/mosquitto.conf`](../mosquitto/config/mosquitto.conf) | configurazione del broker: porta 1883, accesso anonimo (solo sviluppo), nessuna persistenza (lo storico è in InfluxDB) |
| [`telegraf/telegraf.conf`](../telegraf/telegraf.conf) | **le regole di archiviazione**: 4 "ascoltatori" MQTT (telemetria, analisi, decisioni, simulazione). Ognuno etichetta i messaggi col bucket di destinazione e decide quali campi diventano *tag* (es. `run_id`, `rack_id`, `strategy`), cioè chiavi di ricerca in InfluxDB. L'unica uscita scrive in InfluxDB |
| [`influxdb/init/01-create-buckets.sh`](../influxdb/init/01-create-buckets.sh) | eseguito **una sola volta**, al primo avvio di InfluxDB: crea i bucket `analysis`, `adaptation`, `simulation` (il bucket `telemetry` lo crea il setup iniziale configurato nel compose) |
| [`grafana/provisioning/`](../grafana/provisioning/) | **provisioning di Grafana**, cioè configurazione "come codice": all'avvio Grafana legge questi file e crea da solo ciò che altrimenti andrebbe impostato a mano con l'interfaccia. Così chiunque cloni il repository ottiene la stessa dashboard già collegata |
| ↳ [`datasources/influxdb.yml`](../grafana/provisioning/datasources/influxdb.yml) | crea la **sorgente dati** "InfluxDB ThermoShift": indirizzo, organizzazione, token, linguaggio Flux. Il suo identificativo (`influxdb-thermoshift`) è quello usato da tutti i pannelli |
| ↳ [`dashboards/dashboards.yml`](../grafana/provisioning/dashboards/dashboards.yml) | dice a Grafana di caricare le dashboard JSON dalla cartella `grafana/dashboards/` e di non permettere modifiche dall'interfaccia: la fonte di verità è il file nel repository |
| ↳ `plugins/`, `alerting/` | cartelle vuote (con `.gitkeep`), previste da Grafana per plugin e regole di allarme: per ora non usate |
| [`grafana/dashboards/thermoshift.json`](../grafana/dashboards/thermoshift.json) | **la dashboard** vera e propria: variabile *Run* (scelta del `run_id`) e le righe Termo-igrometrico, Decisioni del Master, Analyze, Fallback Safety-First, ciascuna con le sue query Flux |

### 10.8 Test, strumenti e documenti nella radice

| File | Cosa fa |
| :--- | :--- |
| [`pytest.ini`](../pytest.ini) | dice a pytest dove cercare i test (le 5 cartelle `tests/`) e definisce il marcatore `acceptance` |
| [`tests/Dockerfile`](../tests/Dockerfile) | container dei test: installa tutti e 4 i pacchetti. A runtime il repository è montato in `/workspace`, quindi le modifiche al codice si testano senza ricostruire l'immagine |
| [`tests/test_infrastructure.py`](../tests/test_infrastructure.py) | test di **coerenza** tra codice e configurazione, senza avviare lo stack: ogni topic arriva a Telegraf e al bucket giusto, i bucket esistono, i pannelli Grafana usano la datasource giusta, tutti i servizi usano lo stesso token |
| [`tests/integration/test_iteration1.py`](../tests/integration/test_iteration1.py) | **test di accettazione** dell'Iterazione 1: legge da InfluxDB i risultati dei 3 scenari realmente eseguiti e verifica i criteri. Senza `ACCEPTANCE_RUN_PREFIX` viene saltato |
| [`tools/run_acceptance.ps1`](../tools/run_acceptance.ps1) | esegue l'accettazione completa: avvia l'infrastruttura, lancia uno dopo l'altro `baseline`, `fan_fault`, `stress_test` (accelerati), poi i test di accettazione, infine riporta lo stack ai valori predefiniti |
| [`README.md`](../README.md) | come si installa, si avvia, si testa e si lancia uno scenario |
| [`ROADMAP.md`](../ROADMAP.md) | piano di implementazione a step e decisioni prese (P1–P9) |
| [`thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md`](../thermoshift_dc_specifica_tecnica_e_architetturale_NO_REFERENCES.md) | la Specifica: modello matematico, obiettivi, architettura |
| `.gitignore`, `.gitattributes`, `.dockerignore` | cosa non va in git (es. `.env`), fine riga uniformi (LF, CRLF per gli script PowerShell), cosa escludere dalla costruzione delle immagini |

**Come si eseguono i test**

| Tipo | Comando | Cosa serve |
| :--- | :--- | :--- |
| unitari + coerenza (236) | `docker compose --profile test run --rm tests` | solo Docker: nessun servizio deve essere avviato |
| accettazione (3) | `powershell -ExecutionPolicy Bypass -File tools\run_acceptance.ps1` | lo script avvia lo stack ed esegue davvero i 3 scenari (circa 7 minuti) |

### 10.9 Come si parlano i file: tre percorsi completi

**A. Una misura, dalla fisica al Master (Monitor → Knowledge)**

```text
sim-datacenter/main.py          ogni dt/SIM_SPEEDUP secondi chiama
  └─ runner.py  tick()
       ├─ plant.py  tick()  ──►  thermoshift_core/physics.py  step()   (+ workload.py, power.py)
       └─ per ogni Slave: slaves/rack.py, crac.py, ...  probe()  ──►  messaging.py encode()
            ──►  MQTT  thermoshift/telemetry/rack/2
                   ──►  telegraf.conf (ascoltatore 1)  ──►  InfluxDB, bucket "telemetry"
                          ──►  master-ap/knowledge/influx_reader.py  (query Flux)
                                 ──►  knowledge/snapshot.py  build_snapshot()  =  fotografia della sala
```

**B. Una decisione, dal Master all'attuatore (Analyze → Plan → Execute)**

```text
master-ap/loop.py  run_once()  (ogni 15 s simulati)
  ├─ analyze/analyzer.py  ──►  trends.py, horizon.py, anomaly.py
  │     └─ analyze/messages.py  ──►  MQTT events/ alerts/ analysis/  ──►  Telegraf  ──►  bucket "analysis"
  ├─ plan/fallback.py  SafeStrategy  ──►  plan/reactive.py  (o, in emergenza, SafetyFirstFallback
  │                                         che usa thermoshift_core/physics.py per prevedere)
  ├─ execute/dispatcher.py  ──►  MQTT  thermoshift/commands/crac
  │     ──►  sim-datacenter/runner.py  handle_message()
  │            ──►  slaves/base.py  handle_command()  (validazione)
  │                   ──►  slaves/crac.py  ──►  plant.py  update_control()  ──►  models.py  sanitized()
  └─ registro  ──►  MQTT  thermoshift/adaptation/plan  ──►  Telegraf  ──►  bucket "adaptation"
```

**C. Il mondo che cambia (simulazione interna)**

```text
sim-datacenter/runner.py  tick()  ──►  MQTT  thermoshift/sim/clock  ("fine del passo k")
  ──►  sim-uncertainty/main.py  ──►  injector.py  on_clock()
         ├─ scenario.py  DisturbanceModel  ──►  profiles.py   (meteo, traffico del passo k+1)
         │     ──►  MQTT  thermoshift/sim/disturbances  ──►  sim-datacenter/sim_inputs.py  ──►  plant.py
         └─ evento scaduto?  ──►  MQTT  thermoshift/sim/faults  ──►  sim_inputs.py  ──►  plant.py  inject_fan_fault()
  (entrambi i topic  ──►  Telegraf  ──►  bucket "simulation": ground truth, mai letto dal Master)
```

**D. Cosa vedi in Grafana**

```text
grafana/provisioning/datasources/influxdb.yml   crea la connessione a InfluxDB
grafana/provisioning/dashboards/dashboards.yml  carica grafana/dashboards/thermoshift.json
thermoshift.json                                ogni pannello = una query Flux su uno dei 4 bucket, filtrata per run_id
```

---

## 11. Domande frequenti

**Perché il Master non parla direttamente con il simulatore?**
Perché in un sistema vero il gestore non ha accesso alla "realtà", solo ai sensori. Passando per MQTT e InfluxDB il Master è sostituibile, e lo stesso Master potrebbe gestire una sala reale con Slave reali.

**Il Master sa quando si rompe una ventola?**
No. Il guasto lo decide `sim-uncertainty` e lo applica `sim-datacenter`; il Master riceve solo la telemetria. Nel guasto *silenzioso* la sonda continua perfino a dichiarare la ventola "ok": il Master lo scopre confrontando giri misurati, velocità comandata e andamento della temperatura.

**Chi scrive nel database?**
Solo Telegraf. Tutti gli altri pubblicano su MQTT e Telegraf smista per topic. C'è un solo percorso di scrittura, quindi formato e tag sono uniformi.

**Cosa vedo in Grafana?**
Il contenuto dei 4 bucket per il `run_id` scelto: lo stato della sala (telemetria), cosa ha pensato il Master (analisi), cosa ha deciso (adattamento) e cosa è successo davvero (simulazione).

**Cosa cambia nelle prossime iterazioni?**
La struttura resta la stessa. Nel modulo `plan` del Master arriva una nuova strategia, il **Planner predittivo a utilità**: usa la fisica condivisa per simulare in anticipo molti piani e scegliere il migliore tra comfort, sicurezza, job persi ed energia. Il Fallback continua a fare da rete di sicurezza.
