# ThermoShift DC: Specifica Architetturale, Modellazione Formale e Infrastruttura di Simulazione

**ThermoShift DC** è un sistema autonomo *self-adaptive* per il raffreddamento ad aria, la gestione igrometrica e il bilanciamento dei carichi computazionali di un Data Center simulato a tre rack eterogenei.

---

## 1. Inquadramento del Sistema e Modellazione Formale dell'Ambiente

ThermoShift DC governa un Data Center simulato composto da tre rack computazionali eterogenei, un'unità centralizzata di condizionamento dell'aria (CRAC) dotata di controllo termico e igrometrico, un sistema di *free cooling* a serrande motorizzate e un *Load Balancer* per lo smistamento dei job.

L'obiettivo complessivo è preservare l'integrità dell'hardware mantenendo:
* la temperatura di ingresso di ciascun rack al di sotto della soglia critica di *thermal throttling* ($35\,^\circ\text{C}$);
* l'umidità relativa interna ($RH_{in}$) all'interno dei limiti critici ($20\% < RH_{in} < 80\%$, con fascia ottimale $40\% \le RH_{in} \le 55\%$);
* il consumo energetico complessivo (*Power Usage Effectiveness*, PUE) minimo, anche in presenza di picchi di traffico, variazioni climatiche esterne e guasti alle ventole.

### 1.1 Modello a Retroazione (Control Loop)

Il loop MAPE-K di ThermoShift DC realizza un controllore a retroazione (*feedback controller*) applicato all'impianto fisico simulato (*Plant*). L'ambiente esterno e il traffico computazionale in ingresso agiscono come disturbi esogeni non controllabili ($d$), mentre il controllore osserva le uscite misurate tramite sonde (*Probes*), calcola la deviazione rispetto ai riferimenti desiderati (*Setpoint*, $y^0$) e genera i segnali di controllo ($u$) verso gli attuatori (*Effectors*).

| Elemento Control Loop | Corrispondente in ThermoShift DC | Ruolo nel Ciclo Chiuso |
| :--- | :--- | :--- |
| **Reference Input ($y^0$)** | Setpoint di sicurezza ($T_{in} < 35\,^\circ\text{C}$, $20\% < RH_{in} < 80\%$) e target operativo ($40\% \le RH_{in} \le 55\%$) | Definisce i vincoli e la fascia desiderata rispetto ai quali viene valutato lo stato corrente |
| **Controller** | Autonomic Manager (nodo Master con fasi Analyze e Plan) | Calcola la deviazione dai target e seleziona il vettore di controllo $u(k)$ |
| **Plant (Managed System)** | Cluster (Rack 1, Rack 2, Rack 3), CRAC, Free Cooling e Load Balancer | Evolve nel tempo in risposta alle azioni di controllo e ai disturbi esterni |
| **Disturbances ($d$)** | Tasso di arrivo job ($\lambda_{in}$), temperatura esterna ($T_{ext}$), umidità esterna ($RH_{ext}$), guasti ventole | Perturbazioni esogene ed endogene non controllabili direttamente dal manager |
| **Sensors ($y_b$ / Probes)** | Telemetrie raccolte dagli Slave (temperature, $RH_{in}$, $RH_{ext}$, $T_{ext}$, CPU, code, RPM, kW) | Forniscono la stima dello stato osservato alla Knowledge condivisa |

### 1.2 Vettore di Stato, Vettore di Controllo e Dinamica Termo-Igrometrica Discreta

L'ambiente simulato evolve a passi temporali discreti di durata $\Delta t$.

All'istante discreto $k$, lo **stato interno osservabile** $x(k)$ del Data Center è descritto dai parametri dei tre rack $i \in \{1, 2, 3\}$ e dell'ambiente di sala:
* $T_{in,i}(k)$ e $T_{out,i}(k)$: temperature dell'aria in ingresso e in uscita dal rack $i$ ($^\circ\text{C}$);
* $U_i(k) \in [0, 1]$: utilizzo CPU del rack $i$ (frazione della capacità corrente; visualizzato in $\%$) e $Q_i(k)$: lunghezza della coda locale dei job attivi;
* $RPM_i(k)$ e $F_{ok,i}(k) \in \{0, 1\}$: velocità della ventola e stato di integrità funzionale del rack $i$;
* $RH_{in}(k)$: umidità relativa interna della sala server ($\%$);
* $P_{tot}(k)$: potenza elettrica complessiva assorbita da CRAC, ventole e server ($\text{kW}$).

Il **vettore delle variabili esogene (disturbi)** $d(k)$ raccoglie:
* $\lambda_{in}(k)$: tasso di arrivo job (job/secondo in ingresso);
* $T_{ext}(k)$: temperatura esterna ($^\circ\text{C}$);
* $RH_{ext}(k)$: umidità relativa esterna ($\%$).

Il **vettore di controllo** $u(k)$ gestito dagli attuatori comprende:
* pesi di routing $\{w_{r,1}, w_{r,2}, w_{r,3}\}$ (con $\sum w_{r,i} = 1$) ed eventuali migrazioni di task attivi;
* fattore di *CPU frequency scaling* $f_{cpu,i} \in (0, 1]$ per ciascun rack;
* velocità ventola $v_{fan,i} \in [0, 100\%]$ per ciascun rack;
* potenza frigorifera del compressore $p_{comp} \in [0, 100\%]$;
* velocità dei ventilatori CRAC $v_{crac} \in [0, 100\%]$;
* intensità di umidificazione $u_{hum} \in [0, 100\%]$ e di deumidificazione $u_{dehum} \in [0, 100\%]$;
* apertura delle serrande di *free cooling* $a_{fc} \in [0, 100\%]$.

**Convenzione sulle unità.** Nelle equazioni e nei payload MQTT tutti i comandi e gli utilizzi ($w_{r,i}, f_{cpu,i}, v_{fan,i}, p_{comp}, v_{crac}, u_{hum}, u_{dehum}, a_{fc}, U_i$) sono **normalizzati in $[0, 1]$**; la notazione $0\text{–}100\%$ indica solo come vengono visualizzati. Le grandezze fisiche restano nelle proprie unità: $^\circ\text{C}$, $\%RH$ (in $[0, 100]$), $\text{kW}$, job/s.

**Dinamica termica discreta** di ciascun rack $i$ al passo $k+1$. Tiene conto dell'inerzia termica $\tau_i$ distinta per i tre rack eterogenei, del calore generato dal carico computazionale, dell'estrazione d'aria della ventola e del raffreddamento fornito dal mix tra CRAC e *free cooling*:

$$T_{in,i}(k+1) = T_{in,i}(k) + \frac{\Delta t}{\tau_i} \Big( \alpha_i \cdot U_i(k) \cdot f_{cpu,i}(k) - \beta_i \cdot v_{fan,i}(k) \cdot F_{ok,i}(k) \cdot \max\big(0,\, T_{in,i}(k) - T_{mandata}\big) - \gamma_{crac} \cdot p_{comp}(k) \cdot v_{crac}(k) \cdot \max\big(0,\, T_{in,i}(k) - T_{mandata}\big) - \gamma_{fc} \cdot a_{fc}(k) \cdot \big(T_{in,i}(k) - T_{ext}(k)\big) \Big)$$

Il contributo del CRAC e quello della ventola del rack sono proporzionali al salto termico tra l'aria del rack e l'aria di mandata, e sono nulli quando $T_{in,i} \le T_{mandata}$. Un'unità di condizionamento non può portare l'aria sotto la propria temperatura di mandata, e la ventola del rack estrae calore solo convogliando il flusso d'aria fredda del CRAC: senza salto termico non c'è calore da estrarre. Senza questi limiti, mantenere CRAC o ventole accesi a lungo (anche su un rack scarico) farebbe scendere $T_{in,i}$ senza limite.

**Temperatura di mandata $T_{mandata}$: setpoint fisso.** $T_{mandata}$ è un **parametro costante** del CRAC (es. $18\,^\circ\text{C}$, memorizzato con gli altri coefficienti fisici) e **non** una funzione della potenza del compressore. Il compressore e i ventilatori modulano la *capacità* frigorifera attraverso il prodotto $p_{comp} \cdot v_{crac}$, mentre la *temperatura obiettivo* dell'aria trattata resta fissa. Farla dipendere anche da $p_{comp}$ conterebbe due volte lo stesso effetto (termine quadratico in $p_{comp}$) e renderebbe meno leggibile il modello usato dal *Planner*. La sonda `getCracStatus()` riporta $T_{mandata}$ quando $p_{comp} > 0$; quando il compressore è spento riporta la media delle $T_{in,i}$, perché l'aria viene solo ricircolata senza essere trattata.

**Dinamica igrometrica discreta** dell'umidità relativa interna $RH_{in}(k+1)$. Non dipende dal carico computazionale dei job, ma dal ricambio d'aria esterno introdotto dalle serrande di *free cooling* e dall'azione diretta di umidificazione o deumidificazione del CRAC:

$$RH_{in}(k+1) = RH_{in}(k) + \frac{\Delta t}{\tau_{rh}} \Big( \eta_{fc} \cdot a_{fc}(k) \cdot \big(RH_{ext}(k) - RH_{in}(k)\big) + \eta_{hum} \cdot u^{eff}_{hum}(k) - \eta_{dehum} \cdot u^{eff}_{dehum}(k) \Big)$$

dove $u^{eff}_{hum}$ e $u^{eff}_{dehum}$ sono le intensità *effettive* dopo l'interblocco igrostatico definito nella Sezione 1.3. Il risultato è limitato all'intervallo fisico $[0, 100]$.

I coefficienti fisici ($\tau_i, \tau_{rh}, \alpha_i, \beta_i, \gamma_{crac}, \gamma_{fc}, \eta_{fc}, \eta_{hum}, \eta_{dehum}$), il setpoint $T_{mandata}$ e i parametri della Sezione 1.3 costituiscono i parametri strutturali del simulatore. Sono memorizzati nella *Knowledge* (file di configurazione condiviso `config/physics.yaml`, letto dalla libreria `thermoshift_core`) per consentire al *Planner* di eseguire simulazioni *what-if* coerenti con la fisica dell'ambiente.

### 1.3 Grandezze Derivate, Modello di Carico e Modello di Potenza

Le equazioni della Sezione 1.2 descrivono l'evoluzione di $T_{in,i}$ e $RH_{in}$. Le restanti grandezze osservabili dello stato $x(k)$ sono calcolate dal modello seguente, implementato una sola volta nella libreria condivisa e quindi identico per simulatore e *Planner*.

**Interblocco igrostatico (banda morta).** Il CRAC integra un igrostato che inibisce fisicamente umidificazione e deumidificazione quando $RH_{in}$ è nella banda morta. I comandi ricevuti vengono trasformati nelle intensità effettive:

$$u^{eff}_{hum}(k) = u_{hum}(k) \cdot \mathbb{1}\big[RH_{in}(k) < 40\%\big] \qquad u^{eff}_{dehum}(k) = u_{dehum}(k) \cdot \mathbb{1}\big[RH_{in}(k) > 55\%\big]$$

Di conseguenza, quando $40\% \le RH_{in} \le 55\%$ umidificatore e deumidificatore non hanno né effetto sull'umidità né **consumo elettrico**, qualunque sia il comando ricevuto. L'interblocco è coerente con l'isteresi della Sezione 4.1: l'umidificatore attivato sotto la fascia $35\%\text{–}40\%$ si spegne al rientro sopra il $40\%$, e il deumidificatore attivato oltre la fascia $55\%\text{–}60\%$ si spegne al rientro sotto il $55\%$.

**Modello di carico (code a fluido).** Con capacità nominale $\mu_i$ (job/s a piena frequenza) e coda massima $Q_{max,i}$:
* arrivi instradati verso il rack: $\lambda_i(k) = w_{r,i}(k) \cdot \lambda_{in}(k)$;
* capacità effettiva: $\mu^{eff}_i(k) = \mu_i \cdot f_{cpu,i}(k)$;
* job serviti: $S_i(k) = \min\big(\mu^{eff}_i(k),\ \lambda_i(k) + Q_i(k)/\Delta t\big)$;
* utilizzo: $U_i(k) = S_i(k) / \mu^{eff}_i(k) \in [0, 1]$, quindi il calore generato $\alpha_i U_i f_{cpu,i}$ è proporzionale al lavoro effettivamente svolto $S_i/\mu_i$;
* coda: $Q_i(k+1) = \min\big(Q_{max,i},\ Q_i(k) + (\lambda_i(k) - S_i(k))\,\Delta t\big)$;
* job scartati: $D_i(k) = \max\big(0,\ Q_i(k) + (\lambda_i(k) - S_i(k))\,\Delta t - Q_{max,i}\big)$.

Vale la conservazione dei job a ogni passo (arrivati $=$ serviti $+$ variazione di coda $+$ scartati). Le migrazioni $N_{mig}$ spostano job dalla coda di $src$ a quella di $dst$ senza crearne né distruggerne.

**Grandezze derivate del rack.**
* Temperatura di uscita: $T_{out,i} = \min\Big(T_{out,max},\ T_{in,i} + \kappa_i \cdot \dfrac{U_i \cdot f_{cpu,i}}{\max(v_{fan,i} \cdot F_{ok,i},\ \epsilon)}\Big)$. Il salto termico cresce col carico e cala con il flusso d'aria della ventola; $\epsilon$ evita la divisione per zero quando la ventola è ferma.
* Velocità ventola: $RPM_i = RPM_{max,i} \cdot v_{fan,i} \cdot F_{ok,i}$.

**Modello di potenza** (in $\text{kW}$; i valori di targa $P_{\cdot,max}$ sono parametri):
* server: $P_{srv,i} = P_{idle,i} + (P_{peak,i} - P_{idle,i}) \cdot U_i \cdot f_{cpu,i}$;
* ventole dei rack (legge cubica dei ventilatori): $P_{fan,i} = P_{fan,max,i} \cdot v_{fan,i}^3 \cdot F_{ok,i}$;
* compressore: $P_{comp} = P_{comp,max} \cdot p_{comp}$;
* ventilatori CRAC: $P_{cfan} = P_{cfan,max} \cdot v_{crac}^3$;
* umidificazione e deumidificazione, calcolate sulle intensità **effettive** e quindi nulle nella banda morta: $P_{hum} = P_{hum,max} \cdot u^{eff}_{hum}$, $P_{dehum} = P_{dehum,max} \cdot u^{eff}_{dehum}$;
* serrande: $P_{fc} = P_{fc,max} \cdot a_{fc}$ (motore e ventilatore di immissione, trascurabile ma non nullo).

Potenza IT: $P_{IT} = \sum_i P_{srv,i}$. Potenza di raffreddamento e trattamento aria: $P_{cool} = \sum_i P_{fan,i} + P_{comp} + P_{cfan} + P_{hum} + P_{dehum} + P_{fc}$. Le ventole dei rack sono conteggiate in $P_{cool}$ perché sono attuatori di raffreddamento governati dal manager: così il loro costo è visibile nel PUE.

$$P_{tot} = P_{IT} + P_{cool} \qquad PUE = \frac{P_{tot}}{P_{IT}} \qquad P_{max} = \sum_i \big(P_{peak,i} + P_{fan,max,i}\big) + P_{comp,max} + P_{cfan,max} + \max(P_{hum,max}, P_{dehum,max}) + P_{fc,max}$$

$P_{max}$ è il consumo massimo di targa usato per normalizzare $E_{save}(a)$ nella Sezione 5.2. Il massimo tra umidificatore e deumidificatore riflette il fatto che non sono mai attivi insieme.

---

## 2. Risorse Gestite, Interfacce Probe/Effector e Modello dei Dati

Ogni risorsa gestita espone le proprie capacità di osservazione e attuazione attraverso interfacce standardizzate di tipo **Probe** ed **Effector**, disaccoppiate dal manager autonomo tramite broker MQTT.

| Risorsa Gestita | Sensori (Probe) | Attuatori (Effector) |
| :--- | :--- | :--- |
| **Load Balancer / Job Dispatcher** | Tasso di arrivo $\lambda_{in}$ (job/s), lunghezza coda globale | Pesi di routing $\{w_{r,1}, w_{r,2}, w_{r,3}\}$, migrazione task attivi |
| **Nodi Server (Rack 1, 2, 3)** | $T_{in,i}$, $T_{out,i}$ ($^\circ\text{C}$), CPU ($\%$), coda locale $Q_i$, RPM e stato ventola $F_{ok,i}$ | *CPU frequency scaling* $f_{cpu,i}$, velocità ventola $v_{fan,i}$ ($0\text{–}100\%$) |
| **Unità CRAC** | Potenza assorbita ($\text{kW}$), $T_{mandata}$ ($^\circ\text{C}$), $RH_{in}$ ($\%$), stato compressore | Potenza compressore ($0\text{–}100\%$), velocità ventilatori ($0\text{–}100\%$), umidificatore ($0\text{–}100\%$), deumidificatore ($0\text{–}100\%$) |
| **Sistema Free Cooling** | Temperatura esterna $T_{ext}$ ($^\circ\text{C}$), umidità esterna $RH_{ext}$ ($\%$), posizione serrande | Motore apertura proporzionale serrande $a_{fc}$ ($0\text{–}100\%$) |

### 2.1 Contratto delle Interfacce Probe ed Effector

Gli Slave locali incapsulano le operazioni di lettura (*Probe*) e scrittura (*Effector*), serializzate in payload JSON su MQTT.

**Interfacce Probe (Lettura):**

| Funzione Probe | Risorsa | Descrizione e Unità di Misura |
| :--- | :--- | :--- |
| `getWorkloadMetrics()` | Load Balancer | Restituisce il tasso di arrivo $\lambda_{in}$ (job/s) e la lunghezza della coda globale |
| `getRackTelemetry(rackId)` | Rack $1\dots 3$ | Restituisce $T_{in,i}$ ($^\circ\text{C}$), $T_{out,i}$ ($^\circ\text{C}$), CPU ($\%$), $Q_i$, RPM e flag $F_{ok,i}$ |
| `getCracStatus()` | CRAC | Restituisce potenza assorbita ($\text{kW}$), $T_{mandata}$ ($^\circ\text{C}$), $RH_{in}$ ($\%$) e stato compressore |
| `getOutdoorEnvironment()` | Free Cooling | Restituisce $T_{ext}$ ($^\circ\text{C}$), $RH_{ext}$ ($\%$) e apertura corrente serrande ($\%$) |

**Interfacce Effector (Attuazione):**

| Funzione Effector | Risorsa | Descrizione e Dominio dei Parametri |
| :--- | :--- | :--- |
| `setRoutingWeights(w1, w2, w3)` | Load Balancer | Imposta la ripartizione percentuale dei nuovi job verso i tre rack ($\sum w_{r,i} = 1$) |
| `migrateActiveJobs(src, dst, n)` | Load Balancer | Trasferisce $n$ task attivi da un rack sovraccarico a uno con margine termico |
| `setRackControls(rackId, f_cpu, v_fan)` | Rack $1\dots 3$ | Regola la frequenza CPU (throttling preventivo) e la velocità ventola ($0\text{–}100\%$) |
| `setCracActuators(p_comp, v_crac, u_hum, u_dehum)` | CRAC | Imposta compressore, ventilatori, umidificatore e deumidificatore ($0\text{–}100\%$) |
| `setFreeCoolingDamper(a_fc)` | Free Cooling | Imposta l'apertura proporzionale delle serrande ($0\text{–}100\%$) |

### 2.2 Gerarchia dei Topic MQTT e Modello Dati nella Knowledge

Ogni touchpoint pubblica e riceve messaggi su Eclipse Mosquitto secondo la seguente gerarchia di topic:
* **Telemetrie (Slave $\to$ Monitor/Knowledge):** `thermoshift/telemetry/loadbalancer`, `thermoshift/telemetry/rack/{id}`, `thermoshift/telemetry/crac`, `thermoshift/telemetry/freecooling`, `thermoshift/telemetry/facility`. L'ultimo è il contatore energetico di sala, una sonda di sola lettura senza attuatori: pubblica $P_{IT}$, $P_{cool}$, $P_{tot}$ e PUE (Sezione 1.3), grandezze che non appartengono a una singola risorsa;
* **Sintomi e Allarmi (Analyze $\to$ Plan):** `thermoshift/events/symptoms`, `thermoshift/alerts/safety`;
* **Comandi di Attuazione (Execute $\to$ Slave):** `thermoshift/commands/loadbalancer`, `thermoshift/commands/rack/{id}`, `thermoshift/commands/crac`, `thermoshift/commands/freecooling`;
* **Metriche derivate (Analyze $\to$ Knowledge):** `thermoshift/analysis/metrics`, con le caratteristiche indotte della Sezione 4.2;
* **Decisioni di adattamento (Plan $\to$ Knowledge):** `thermoshift/adaptation/plan`, con il piano scelto, la strategia, il punteggio e il flag di emergenza.

All'interno della *Knowledge* condivisa, i dati sono organizzati in tre livelli logici, ciascuno in un bucket InfluxDB dedicato:
1. **Measurements & Events Data Model** (bucket `telemetry`): serie temporali grezze raccolte dalle sonde (`Resource`, `Probe`, `Time`, `Value`);
2. **Metrics & Scores Data Model** (bucket `analysis`): indicatori derivati dalla fase *Analyze* (velocità di riscaldamento, *disaster horizon*, PUE istantaneo, punteggi normalizzati), insieme a sintomi e allarmi;
3. **Adaptation Data Model** (bucket `adaptation`): storico dei piani valutati, delle azioni inviate agli attuatori e dei relativi esiti, necessario per calcolare il termine di stabilità e prevenire oscillazioni.

**Percorso unico di scrittura.** Nessun componente scrive direttamente in InfluxDB. Slave e Master **pubblicano su MQTT**, e **Telegraf** è l'unico scrittore della *Knowledge*: instrada ogni topic verso il bucket del livello corrispondente.

| Topic | Bucket |
| :--- | :--- |
| `telemetry/#` | `telemetry` |
| `events/#`, `alerts/#`, `analysis/#` | `analysis` |
| `adaptation/#` | `adaptation` |
| `sim/disturbances`, `sim/faults` | `simulation` (*ground truth* per la valutazione; non letto dal Master, Sezione 6.2) |

Il Master usa InfluxDB **solo in lettura**. Questa scelta comporta tre vantaggi:
* tutti i componenti scrivono nello stesso modo e nessuno, a parte Telegraf, dipende dalle credenziali o dal formato del database;
* metriche e decisioni restano osservabili sul broker in tempo reale, anche da strumenti esterni come `mosquitto_sub`;
* sostituire o aggiungere un consumatore delle decisioni (un logger, un secondo Master) non richiede modifiche al Master.

Il prezzo è una latenza di ingestione di circa un secondo (intervallo di scrittura di Telegraf), trascurabile rispetto al periodo di controllo.

---

## 3. Architettura Autonoma External Master/Slave

ThermoShift DC adotta un'architettura MAPE-K **External** organizzata secondo il pattern ibrido **Master/Slave**:
* **Approccio External:** separa completamente la logica di adattamento MAPE-K dalle risorse gestite del Data Center tramite touchpoint MQTT.
* **Decentralizzazione Hybrid Master/Slave:**
  * **Componenti Slave (Monitor ed Execute decentralizzati):** ogni risorsa gestita (Load Balancer, Rack 1–3, CRAC, Free Cooling) dispone di un componente leggero locale che raccoglie le telemetrie (*Monitor*, con pre-aggregazione) e attua i comandi ricevuti (*Execute*).
  * **Componente Master (Analyze e Plan centralizzati):** un unico nodo coordinatore centrale legge i dati aggregati nella *Knowledge* condivisa per eseguire l'analisi globale (*Analyze*) e la pianificazione congiunta delle azioni (*Plan*).

La centralizzazione di *Analyze* e *Plan* gestisce il duplice accoppiamento fisico della sala: il calore generato sui tre rack condivide la capacità frigorifera del CRAC, mentre l'immissione di aria esterna tramite il *Free Cooling* altera simultaneamente sia $T_{in,i}$ sia $RH_{in}$, influenzando compressore, umidificatore e deumidificatore.

**Accesso del Master alla Knowledge.** Il Master legge lo stato del Data Center **esclusivamente da InfluxDB** (bucket `telemetry`, filtrato per `run_id`), mai direttamente dai topic MQTT di telemetria. È la *Knowledge* condivisa del pattern MAPE-K: le sonde scrivono, tramite Telegraf (Sezione 2.2), e il Master legge. Per ogni ciclo di controllo il Master interroga la Knowledge e costruisce un'**istantanea** tipizzata con due parti: l'ultimo valore di ciascuna sonda e le finestre storiche recenti che servono ad *Analyze*.
* **Ritmo delle decisioni sul tempo simulato.** Il Master interroga la Knowledge a intervalli brevi di tempo reale e prende una decisione solo quando il `sim_time` osservato è avanzato di almeno un **periodo di controllo** (in secondi simulati) rispetto alla decisione precedente. Così il comportamento non dipende da `SIM_SPEEDUP` (Sezione 6.2), e il Master conosce il tempo del mondo solo attraverso le sonde.
* **Dati non aggiornati.** Se la telemetria più recente è più vecchia di una soglia, oppure manca una risorsa, il Master **non decide**. Gli Slave mantengono l'ultimo comando valido, una scelta più sicura che agire su informazioni obsolete.
* **Costo:** circa un secondo di latenza di ingestione, trascurabile rispetto al periodo di controllo.

Il bucket `simulation` (*ground truth*, Sezione 6.2) non viene mai letto dal Master.

### Riepilogo Proprietà Architetturali

| Dimensione | Configurazione ThermoShift DC | Dettaglio Operativo |
| :--- | :--- | :--- |
| **Trigger di Adattamento** | *Context*, *Technical Resources*, *Workload* | Variazioni climatiche esterne, guasti alle ventole, picchi di richieste job |
| **Temporalità** | *Proactive* + *Reactive* | Anticipa la deriva termo-igrometrica tramite modello; reagisce immediatamente a guasti o violazioni |
| **Tecnica** | *Parameter Adaptation* | Modifica parametri continui/discreti (pesi routing, $f_{cpu}$, potenza CRAC, apertura serrande) |
| **Livello** | *Application* + *Technical Resources* | Agisce sia sullo smistamento dei job (Load Balancer) sia sugli impianti fisici (CRAC/FC) |
| **Approccio** | *External* | Logica MAPE-K disaccoppiata dal Data Center simulato tramite broker MQTT |
| **Decentralizzazione** | *Hybrid (Master/Slave)* | Monitor ed Execute locali sugli Slave; Analyze e Plan centralizzati nel Master |
| **Criteri Decisionali** | *Models* + *Goals* + *Utility* + *Rules* | Modello predittivo per simulare stati futuri, Hard Goals come filtro, Utility Function per il ranking, regole di emergenza |

---

## 4. Obiettivi di Adattamento, Gerarchia dei Goal e Pipeline di Analisi

Gli obiettivi del sistema sono suddivisi in vincoli inviolabili (**Hard Goals**), obiettivi di ottimizzazione (**Soft Goals**) e requisiti di **Robustezza**.

### 4.1 Gerarchia degli Obiettivi e Isteresi Igrometrica

1. **Obiettivo 1 (Hard Goal — Sicurezza Hardware Termo-Igrometrica):** Mantenere $T_{in,i} < 35\,^\circ\text{C}$ su tutti i rack, evitare l'invio di nuovi carichi a nodi prossimi alla saturazione o con ventola guasta ($F_{ok,i} = 0$) e mantenere $20\% < RH_{in} < 80\%$ (prevenendo scariche elettrostatiche sotto il $20\%$ e condensa sopra l'$80\%$).
2. **Obiettivo 2 (Hard Goal — Continuità di Servizio):** Smaltire tutto il traffico computazionale in ingresso ($\lambda_{in}$) senza scartare richieste, compatibilmente con la capacità residua complessiva del cluster.

   **Conciliazione tra Obiettivo 1 e Obiettivo 2.** Escludere *completamente* dal routing un rack con ventola guasta può ridurre la capacità del cluster sotto il traffico in ingresso. Con la calibrazione di riferimento, senza il rack 2 restano $40 + 30 = 70$ job/s per $\lambda_{in} \approx 70$ job/s, e i job verrebbero scartati, violando l'Obiettivo 2. La regola adottata è quindi: **un rack con ventola guasta è escluso nei limiti della capacità residua**.
   * I rack sani vengono riempiti fino a un'utilizzazione obiettivo $U_{max} = 0.9$, cioè $U_{max} \sum_{i \in sani} \mu_i$ job/s.
   * Solo l'eccedenza $\lambda_{in} - U_{max} \sum_{sani} \mu_i$ viene instradata sui rack guasti, ripartita in proporzione alla loro capacità.

   La quota residua è piccola (circa 6–10 % del traffico nello scenario di riferimento) e termicamente sostenibile grazie al CRAC. È comunque sorvegliata da *Analyze*: se il rack guasto si avvicina alla soglia scatta il *fallback* (Sezione 5.1). Nel *Planner* (Iterazione 2) la stessa conciliazione emerge dal filtro Hard Goals, che scarta sia i piani con $\hat{T}_{in,i} \ge 35\,^\circ\text{C}$ sia quelli con job scartati in presenza di capacità residua.
3. **Obiettivo 3 (Soft Goal — Minimizzazione Energetica):** Minimizzare il consumo elettrico complessivo ($\text{kW}$) di CRAC, ventole e server, mantenendo $RH_{in}$ nella banda morta ($40\% \le RH_{in} \le 55\%$) con umidificatore e deumidificatore spenti e soglie di isteresi per evitare commutazioni rapide (*chattering*):
   * Se $RH_{in} < 40\%$: ridurre prima l'apertura delle serrande se l'aria esterna è più secca ($RH_{ext} < RH_{in}$), attivando l'umidificatore sotto la fascia $35\%\text{–}40\%$ finché $RH_{in}$ non rientra sopra il $40\%$.
   * Se $RH_{in} > 55\%$: chiudere la serranda se l'aria esterna è più umida ($RH_{ext} > RH_{in}$), attivando il ciclo di deumidificazione oltre la fascia $55\%\text{–}60\%$ per restare lontani dal limite critico dell'$80\%$.

   **Soglie di isteresi adottate** (configurabili in `config/controller.yaml`, sezione `reactive.humidity`):

   | Attuatore | Accensione | Spegnimento | Intensità |
   | :--- | :--- | :--- | :--- |
   | Umidificatore | $RH_{in} < 37\%$ (dentro la fascia $35\text{–}40\%$) | $RH_{in} \ge 40\%$ (rientro in banda morta) | $0.5$; $1.0$ se $RH_{in} < 30\%$ |
   | Deumidificatore | $RH_{in} > 58\%$ (dentro la fascia $55\text{–}60\%$) | $RH_{in} \le 55\%$ (rientro in banda morta) | $0.5$; $1.0$ se $RH_{in} > 70\%$ |

   Tra accensione e spegnimento c'è una fascia di 3 punti in cui l'attuatore mantiene lo stato precedente. Questo è ciò che impedisce il *chattering*. Lo stato precedente è quello **osservato** dalla sonda del CRAC (`u_hum`, `u_dehum`), quindi la regola funziona anche dopo un riavvio del Master. La configurazione viene rifiutata se non vale $20 < \text{hum}_{on} < \text{hum}_{off} \le \text{dehum}_{off} < \text{dehum}_{on} < 80$.

   La stessa logica vale per la serranda. Se è chiusa per motivi igrometrici, si riapre solo quando $RH_{in}$ è rientrata di 2 punti nella banda morta (sotto il $53\%$ o sopra il $42\%$). Inoltre, variazioni dell'apertura inferiori a $0.1$ rispetto alla posizione attuale vengono ignorate.
4. **Obiettivo 4 (Soft Goal — Efficienza PUE e Bilanciamento Termico):** Minimizzare il PUE bilanciando le temperature operative tra i tre rack.
5. **Obiettivo 5 (Robustezza):** Rilevare tempestivamente guasti alle ventole, picchi termici improvvisi e variazioni repentine di $T_{ext}$ o $RH_{ext}$, riconfigurando il sistema per continuare a operare in sicurezza.

### 4.2 Monitoraggio Adattivo e Caratteristiche Indotte (Fase Analyze)

Gli Slave locali pre-processano e aggregano i dati grezzi su finestre brevi prima di pubblicarli su MQTT. Inoltre, la frequenza di campionamento è adattiva: passa dal periodo nominale $\delta_{nom}$ al periodo intensificato $\delta_{fast}$ quando un parametro si avvicina alle soglie critiche.

Il modulo **Analyze** del Master calcola nella *Knowledge* quattro **caratteristiche indotte**:
* **Velocità di riscaldamento e Disaster Horizon termico:** stima $\frac{dT_{in,i}}{dt}$ tramite regressione lineare su finestra mobile e calcola il *disaster horizon* termico (quando $\frac{dT_{in,i}}{dt} > 0$):
  $$DH_{T,i} = \frac{35 - T_{in,i}}{dT_{in,i}/dt}$$
* **Deriva igrometrica e Disaster Horizon dell'umidità:** stima $\frac{dRH_{in}}{dt}$ e il tempo residuo prima dell'uscita dalla banda morta ($40\%\text{–}55\%$) o del raggiungimento dei limiti critici ($20\%$ e $80\%$).
* **Convenienza termo-igrometrica del Free Cooling:** valuta congiuntamente il salto termico $\Delta T_{fc} = \min_i(T_{in,i}) - T_{ext}$ e il differenziale igrometrico $\Delta RH_{fc} = RH_{ext} - RH_{in}$, penalizzando o inibendo le serrande se l'aria esterna allontana $RH_{in}$ dalla banda morta.
* **Diagnostica di coerenza ventole (Anomaly Detection):** confronta carico CPU $U_i(k)$, incremento termico e RPM misurati per individuare tempestivamente ventole bloccate ($F_{ok,i} = 0$).

**Regole di calcolo adottate** (parametri in `config/controller.yaml`, sezione `analyze`):
* **Trend.** Regressione lineare ai minimi quadrati di $T_{in,i}$ sui campioni degli ultimi $W = 60$ s **simulati**. La finestra è selezionata sul `sim_time` dei campioni, quindi funziona anche con campionamento non uniforme. Servono almeno 4 campioni, altrimenti il trend è "non stimabile", che è diverso da "piatto".
* **Disaster horizon.** $DH_{T,i}$ è calcolato solo se $dT_{in,i}/dt \ge 0.001$ °C/s e la regressione ha $R^2 \ge 0.5$. Altrimenti $DH_{T,i} = \infty$: il trend non mostra un rischio affidabile. Se $T_{in,i} \ge 35$ °C, $DH_{T,i} = 0$.
* **Diagnostica ventole.** La confidenza di guasto del rack $i$ combina due evidenze indipendenti:
  $$c_i = w_{rpm} \cdot e^{rpm}_i + w_{th} \cdot e^{th}_i, \qquad w_{rpm} = 0.7,\ w_{th} = 0.3$$
  * $e^{rpm}_i$ è la frazione degli ultimi 3 campioni in cui gli RPM misurati sono inferiori al 50 % di quelli attesi, $RPM_{max,i} \cdot v_{fan,i}$, calcolati dal modello fisico condiviso. I campioni con $v_{fan,i} < 0.1$ non sono informativi.
  * $e^{th}_i = \min(1, (dT_{in,i}/dt)/0.01\ \text{°C/s})$ quando la ventola è comandata accesa.

  La ventola è considerata guasta se $c_i \ge 0.6$, oppure se la sonda riporta `fan_ok = 0` ($c_i = 1$). Poiché $w_{th} < 0.6$, **il solo riscaldamento non può mai segnalare un guasto**: un'ondata di calore scalda tutti i rack. L'evidenza termica serve solo ad anticipare il rilevamento quando gli RPM sono già incoerenti. La finestra degli ultimi campioni dà persistenza (servono più campioni incoerenti) e rilascio automatico dopo la riparazione.
* **Sintomi** (`thermoshift/events/symptoms`):
  * `THERMAL_RISE` se $DH_{T,i} < 900$ s (`critical` se $< 180$ s);
  * `FAN_ANOMALY` per una ventola guasta rilevata dalla diagnostica;
  * `FAN_FAILURE_REPORTED` per un guasto riportato dalla sonda.
* **Allarmi critici** (`thermoshift/alerts/safety`), destinati al *fallback* della Sezione 5.1:
  * `T_IN_HIGH` se $T_{in,i} \ge 33$ °C;
  * `DISASTER_HORIZON` se $DH_{T,i} < 180$ s;
  * `RH_CRITICAL` se $RH_{in}$ è entro 3 punti dai limiti critici del 20 % e dell'80 %.
* **Metriche** (`thermoshift/analysis/metrics`), un record per ciclo con, per ciascun rack: $dT/dt$ (°C/min), $R^2$, $DH_T$ (s, pubblicato con tetto a 3600 s perché InfluxDB non memorizza $\infty$), confidenza e stato di guasto della ventola.

---

## 5. Funzione di Decisione Ibrida (Fase Plan)

Il *Planner* integra pianificazione predittiva basata su modello, filtraggio su Hard Goals, ordinamento tramite funzione di utilità pesata e regole reattive di fallback.

### 5.1 Spazio delle Azioni, Filtro Hard Goals e Fallback Safety-First

A ogni ciclo di controllo, il *Planner*:
1. Genera un insieme discreto di piani candidati $a \in \mathcal{A}$ combinando pesi di routing $\{w_{r,i}\}$, eventuale migrazione di job $N_{mig}$, *CPU scaling* $f_{cpu,i}$, apertura serrande $a_{fc}$, potenza compressore $p_{comp}$, ventilatori $v_{crac}$ e attuatori igrometrici ($u_{hum}, u_{dehum}$).
2. Utilizza le equazioni della Sezione 1.2 per simulare lo stato previsto $\hat{x}(k+1 \mid a)$ per ogni piano candidato.
3. Scarta immediatamente tutti i piani che violano almeno uno degli **Hard Goals**:
   * $\exists i \in \{1, 2, 3\} : \hat{T}_{in,i}(k+1 \mid a) \ge 35\,^\circ\text{C}$;
   * $\widehat{RH}_{in}(k+1 \mid a) \le 20\%$ oppure $\widehat{RH}_{in}(k+1 \mid a) \ge 80\%$;
   * perdita o rifiuto non giustificato di job in presenza di capacità residua disponibile.

**Fallback Safety-First:** se l'insieme dei piani ammissibili $\mathcal{A}_{safe}$ risulta **vuoto** (es. guasto multiplo o picco improvviso), il *Planner* attiva la modalità reattiva di emergenza:
* imposta compressore CRAC e ventilatori al $100\%$;
* chiude le serrande di *free cooling* se $T_{ext}$ o $RH_{ext}$ sono sfavorevoli;
* attiva umidificatore o deumidificatore al $100\%$ se $RH_{in}$ è prossima ai limiti critici;
* applica *CPU frequency scaling* preventivo sui rack più caldi selezionando l'azione che minimizza il superamento delle soglie.

**Implementazione** (`master-ap/plan/fallback.py`, parametri in `config/controller.yaml`, sezione `fallback`):

* **Attivazione indipendente dalla strategia.** Il fallback è un *decorator* (`SafeStrategy`) che avvolge qualsiasi strategia: la baseline reattiva oggi, il *Planner* a utility nell'Iterazione 2. Entra in emergenza appena *Analyze* segnala un **allarme critico**:
  * $T_{in,i} \ge 33$ °C;
  * *disaster horizon* inferiore a 180 s;
  * $RH_{in}$ entro 3 punti dai limiti critici.

  Nell'Iterazione 2 si aggiunge il caso $\mathcal{A}_{safe} = \emptyset$.
* **Uscita con isteresi.** L'emergenza termina solo dopo **3 decisioni consecutive senza allarmi critici**; un nuovo allarme durante l'attesa azzera il conteggio. Si evita così di entrare e uscire di continuo dalla modalità di emergenza.
* **Serrande.** Restano aperte al 100 % solo se l'aria esterna è favorevole: $\min_i T_{in,i} - T_{ext} \ge 3$ °C, $RH_{ext}$ in 30–65 % e nessun peggioramento di $RH_{in}$ rispetto alla banda morta. Altrimenti sono chiuse.
* **Routing.** Restano i pesi della strategia interna, che già esclude i rack guasti nei limiti della capacità (Sezione 4.1) e scarica i rack caldi in base al margine termico.
* **Scelta del *throttling* tramite modello.** Un rack è "caldo" se ha un allarme o se $T_{in,i} \ge 33 - 1$ °C. Per ogni rack caldo:
  1. si valutano i livelli candidati $f_{cpu} \in \{1.0, 0.8, 0.6, 0.4, 0.2\}$, **simulando 30 s (6 passi) con il modello fisico condiviso** della Sezione 1.2. La simulazione è vettoriale su tutti i candidati e parte dallo stato osservato, con le ventole sospette considerate ferme;
  2. per ogni candidato si calcola il **superamento previsto** $\sum_{k=1}^{6} \max(0,\ \hat{T}_{in,i}(k) - 33)$;
  3. si sceglie il **livello più alto con superamento nullo**; se nessuno ne è privo, quello con superamento minimo (a parità, il più alto).

  Ridurre la frequenza riduce il calore solo quando il rack è saturo: nel modello a code, il calore è proporzionale al lavoro svolto $S_i/\mu_i$. Il modello evita quindi rallentamenti inutili. Se il raffreddamento di emergenza basta a riportare $T_{in,i}$ sotto 33 °C, il livello scelto resta $1.0$.

### 5.2 Equazione della Utility Function

Per tutti i piani ammissibili $a \in \mathcal{A}_{safe}$, il *Planner* normalizza i parametri nell'intervallo $[0, 1]$ e calcola il punteggio scalare di utilità globale $U(a)$:

$$U(a) = w_1 \cdot E_{save}(a) + w_2 \cdot M_{safe}(a) - w_3 \cdot C_{stab}(a)$$

dove i pesi positivi soddisfano $w_1 + w_2 + w_3 = 1$ e rappresentano la politica operativa configurabile.

1. **Risparmio Energetico ($E_{save}(a) \in [0, 1]$):** aggrega il risparmio di potenza elettrica stimata rispetto al consumo massimo di targa $P_{max}$ e il bonus igrometrico di banda morta $B_{rh}(a) \in \{0, 1\}$ (vale $1$ quando $\widehat{RH}_{in}(k+1 \mid a) \in [40\%, 55\%]$ e $u_{hum} = u_{dehum} = 0$):
   $$E_{save}(a) = \alpha_e \cdot \left(1 - \frac{\hat{P}_{tot}(k+1 \mid a)}{P_{max}}\right) + (1 - \alpha_e) \cdot B_{rh}(a)$$

2. **Margine di Sicurezza e Bilanciamento ($M_{safe}(a) \in [0, 1]$):** combina il margine termico minimo sui tre rack, l'uniformità termica tra i rack ($\sigma_T$) e il margine igrometrico rispetto ai limiti $20\%$ e $80\%$ (centrato su $50\%$ con semidispersione $30\%$):
   $$M_{safe}(a) = \alpha_m \cdot \min_{i \in \{1,2,3\}} \left(\frac{35 - \hat{T}_{in,i}(k+1 \mid a)}{35 - T_{amb,min}}\right) + \beta_m \cdot \left(1 - \frac{\sigma_T(k+1 \mid a)}{\sigma_{T,max}}\right) + \gamma_m \cdot \left(1 - \frac{|\widehat{RH}_{in}(k+1 \mid a) - 50|}{30}\right)$$

3. **Costo di Instabilità e Riconfigurazione ($C_{stab}(a) \in [0, 1]$):** penalizza le variazioni brusche tra il ciclo $k-1$ e il ciclo $k$ attraverso il rapporto tra task migrati $N_{mig}$ e massimo consentito $N_{max}$, sommato alla variazione normalizzata $\Delta u_{norm}$ dei comandi di serrande e CRAC:
   $$C_{stab}(a) = \alpha_s \cdot \frac{N_{mig}(a)}{N_{max}} + (1 - \alpha_s) \cdot \Delta u_{norm}(a)$$

---

## 6. Infrastruttura di Simulazione, Persistenza e Osservabilità

L'intera piattaforma è realizzata come sistema a microservizi containerizzati orchestrati tramite **Docker Compose** con pipeline `MQTT -> Telegraf -> InfluxDB -> Grafana`.

### 6.1 Architettura dei Container

| Servizio / Container | Tecnologia | Ruolo nell'Architettura |
| :--- | :--- | :--- |
| **Simulatore Ambiente (`sim-datacenter`)** | Python (NumPy) | Integra a passi $\Delta t$ le equazioni termo-igrometriche dei 3 rack, CRAC, Free Cooling e Load Balancer (importate dalla libreria condivisa `thermoshift_core`) e ospita gli Slave locali con i componenti *Probe* (Monitor) ed *Effector* (Execute) |
| **Iniettore di Incertezza (`sim-uncertainty`)** | Python | Genera tracce di traffico ($\lambda_{in}$), profili meteo ($T_{ext}, RH_{ext}$) e guasti alle ventole |
| **Message Broker (`mosquitto`)** | Eclipse Mosquitto (MQTT) | Canale asincrono di comunicazione tra Slave locali e nodo Master |
| **Ingestion Pipeline (`telegraf`)** | Telegraf | Sottoscrive i topic MQTT di telemetria ed eventi e li riversa automaticamente in InfluxDB |
| **Knowledge Base (`influxdb`)** | InfluxDB | Database *time-series* centralizzato per serie storiche, metriche derivate e log di adattamento |
| **Autonomic Master (`master-ap`)** | Python (NumPy/SciPy) | Esegue periodicamente i moduli *Analyze* (caratteristiche indotte, regressioni su finestra mobile) e *Plan* (modello predittivo vettoriale + utility function), con strategie di controllo intercambiabili |
| **Dashboard (`grafana`)** | Grafana | Visualizzazione in tempo reale di stato fisico, soglie, PUE, punteggio di utilità e interventi del Master |

Tutti i componenti applicativi sono implementati in **Python**. Le scelte trasversali sono le seguenti:
* **Single Source of Truth del modello fisico:** le equazioni della Sezione 1.2, il modello di potenza e i coefficienti fisici risiedono in un'unica libreria condivisa (`thermoshift_core`), installata sia in `sim-datacenter` (evoluzione reale dell'impianto) sia in `master-ap` (simulazioni *what-if* del *Planner*). In questo modo il simulatore e il modello predittivo non possono divergere.
* **Calcolo vettoriale:** le equazioni sono scritte con NumPy in forma *broadcastable*, così lo stesso codice fa avanzare il singolo stato del simulatore e valuta in un'unica operazione l'intero insieme dei piani candidati $\mathcal{A}$. SciPy fornisce le regressioni su finestra mobile usate in *Analyze*.
* **Struttura a oggetti di `master-ap`:** stato, disturbi e vettori di controllo sono modellati con `dataclasses` tipizzate. La decisione è incapsulata secondo lo **Strategy Pattern** (`ControlStrategy`), con due implementazioni intercambiabili da configurazione: la baseline reattiva a soglie fisse e il *Planner* predittivo basato su utility. Ciò consente il confronto della Sezione 7 a parità di infrastruttura.

### 6.2 Modulo di Simulazione e Scenari di Perturbazione

Il simulatore separa le proprietà fisiche (`NetworkProperties`), i parametri temporali (`SimulationProperties`: durata run, timestep $\Delta t$) e i profili di perturbazione (`UncertaintyScenario`):
* **Scenario Nominale (Baseline):** carico stazionario con lieve variabilità diurna di $T_{ext}$ e $RH_{ext}$ nella fascia mite; verifica l'uso prioritario del *free cooling* e il mantenimento della banda morta $40\%\text{–}55\%$.
* **Scenario Picco di Traffico + Ondata di Calore:** aumento a gradino di $\lambda_{in}$ combinato con $T_{ext}$ elevata; testa il bilanciamento proattivo dei job tra i rack e la modulazione del compressore CRAC.
* **Scenario Criticità Igrometrica Esterna:** aria esterna molto secca ($RH_{ext} < 25\%$) o molto umida ($RH_{ext} > 75\%$); verifica che il modulo *Analyze* inibisca il *free cooling* sfavorevole e che il CRAC mantenga $RH_{in}$ entro i limiti di sicurezza.
* **Scenario Guasto Ventola (Hardware Fault):** blocco improvviso della ventola su uno dei rack ($F_{ok,i} = 0$); verifica la diagnostica di coerenza in *Analyze*, il blocco dell'invio di nuovi job al rack guasto, la migrazione dei task attivi e l'eventuale *CPU throttling* preventivo.

**Modalità di guasto della ventola.** In entrambe le modalità la ventola si blocca *fisicamente*: nell'equazione termica (Sezione 1.2) $F_{ok,i} = 0$, il raffreddamento della ventola si annulla e $RPM_i = 0$. Le modalità differiscono per ciò che riporta la sonda `getRackTelemetry()`:

| Modalità | Flag `fan_ok` pubblicato | RPM pubblicati | Come lo rileva il Master |
| :--- | :--- | :--- | :--- |
| `reported` | $0$ (il guasto è autodiagnosticato dall'hardware) | $0$ | immediatamente dal flag |
| `silent` | **resta $1$** (sensore di stato guasto o non disponibile) | $0$ | solo tramite la **diagnostica di coerenza** (Sezione 4.2): RPM misurati incoerenti con la velocità comandata $v_{fan,i}$ e riscaldamento incoerente con il carico $U_i$ |

La modalità `silent` è quella che rende significativa la diagnostica di coerenza di *Analyze*: senza di essa il rilevamento si ridurrebbe alla lettura di un flag. Un evento di riparazione (`repair`) ripristina sia la ventola fisica sia il flag.

**Disturbi sincronizzati con il tempo simulato.** L'iniettore di incertezza non usa un proprio orologio. A ogni passo il simulatore pubblica il proprio tempo su `thermoshift/sim/clock`, e l'iniettore risponde su `thermoshift/sim/disturbances` con i disturbi del passo successivo; gli eventi di guasto vanno su `thermoshift/sim/faults`. In questo modo:
* gli eventi di uno scenario accadono esattamente all'istante simulato previsto, qualunque sia `SIM_SPEEDUP` o l'ordine di avvio dei container;
* il rumore dei profili è una funzione deterministica di (`seed`, passo $k$), quindi un run è riproducibile anche se l'iniettore viene riavviato.

I topic `thermoshift/sim/*` sono **interni alla simulazione**: il Master non li sottoscrive. Disturbi e guasti vengono comunque registrati come **verità di riferimento** (*ground truth*) nel bucket InfluxDB `simulation`, che il Master non legge. Servono solo alla valutazione: ad esempio, il tempo di rilevamento di un guasto (Sezione 7) si misura rispetto all'istante reale di iniezione.

**Gestione del tempo di simulazione.** Il tempo simulato e il tempo reale sono separati da due parametri:
* **passo simulato $\Delta t$** (`simulation.dt` in `config/physics.yaml`, default $5\,\text{s}$): è il $\Delta t$ delle equazioni della Sezione 1.2. Appartiene al modello fisico, quindi è lo stesso per simulatore e *Planner*;
* **fattore di accelerazione `SIM_SPEEDUP`** (variabile d'ambiente, default $1$): il simulatore esegue un passo ogni $\Delta t / \texttt{SIM\_SPEEDUP}$ secondi reali. Vale $1$ in sviluppo (tempo reale, comodo da osservare in Grafana) e $10\text{–}60$ nei benchmark, per simulare ore di esercizio in pochi minuti.

La cadenza è mantenuta su un orologio monotono, così i ritardi di un passo non si accumulano. Ogni messaggio di telemetria riporta due riferimenti temporali:
* `sim_time`: secondi simulati dall'inizio del run, $k \cdot \Delta t$. È il riferimento per i KPI della Sezione 7;
* il timestamp InfluxDB, in **tempo reale** (assegnato in ingestione), così Grafana mostra i dati "adesso" senza conversioni.

Con `SIM_SPEEDUP > 1` le durate lette in Grafana vanno moltiplicate per il fattore di accelerazione; le metriche di valutazione usano sempre `sim_time`.

### 6.3 Dashboard di Osservabilità (Grafana)

La dashboard connessa a InfluxDB è articolata in quattro pannelli:
1. **Termo-Igrometrico e Soglie di Sicurezza:** serie temporali di $T_{in,1..3}(t)$ e $T_{ext}(t)$ con linea di soglia a $35\,^\circ\text{C}$, affiancate da $RH_{in}(t)$ e $RH_{ext}(t)$ con bande evidenziate per la fascia morta ($40\%\text{–}55\%$) e i limiti critici ($20\%$ e $80\%$).
2. **Carichi e Risorse Computazionali:** utilizzo CPU ($\%$), lunghezza code locali $Q_i$, pesi di routing $\{w_{r,i}\}$ e marker sugli eventi di migrazione job o guasto ventola.
3. **Impianti e Consumi Energetici:** potenza elettrica assorbita ($\text{kW}$), PUE istantaneo e medio, apertura serrande ($a_{fc}$) e attività di compressore, umidificatore e deumidificatore.
4. **Decisionale MAPE-K (Utility & Control):** andamento temporale di $U(a)$, scomposizione nei tre contributi ($E_{save}, M_{safe}, C_{stab}$), *disaster horizon* stimato e log degli interventi di emergenza.

---

## 7. Metriche di Valutazione e Benchmarking

Per validare l'architettura tramite confronto tra il manager proattivo/ibrido e una baseline puramente reattiva a soglie fisse, il sistema espone in InfluxDB i seguenti KPI quantitativi:

| Metrica / Proprietà | Definizione Operativa e Calcolo |
| :--- | :--- |
| **Quality of Service (Homeostasis)** | Percentuale di tempo con $T_{in,i} < 35\,^\circ\text{C}$, $20\% < RH_{in} < 80\%$, $0$ job scartati e tempo trascorso nella banda morta $40\%\text{–}55\%$ |
| **Efficienza Energetica & Costo** | Consumo totale ($\text{kWh}$), PUE medio e confronto tra risparmio elettrico ottenuto e overhead computazionale/di rete del loop MAPE-K |
| **Time to Adapt & Reaction Time** | Latenza tra l'insorgere della perturbazione, la decisione del Master (*Reaction Time*) e il rientro in fascia operativa (*Time to Adapt*) tramite *disaster horizon* |
| **Sensitivity (Anti-Thrashing)** | Frequenza di commutazione degli attuatori e numero di migrazioni job, calibrati tramite il peso $w_3$ di $C_{stab}(a)$ e la banda morta igrometrica ($40\%\text{–}55\%$) |
| **Stabilisation** | *Settling Time* ($t_{s,\epsilon}$) e *Integrated Squared Error* (ISE) delle temperature dopo un cambio di carico o clima |
| **Failure Avoidance (Robustness)** | Tempo di rilevamento del guasto ventola ($F_{ok,i} = 0$) tramite diagnostica di coerenza e assenza di violazioni termiche tramite fallback *safety-first* |