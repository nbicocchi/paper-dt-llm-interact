# DT Agent Lab

Laboratorio per confrontare LLM che interagiscono con un edificio simulato da
**BOPTEST**, esposto tramite un **Digital Twin WLDT**.
Varianti: `code`, `tools`, `claims`, `validated`.

## Struttura

- `config/experiment-building-*.json`: sei esperimenti indipendenti per Llama3.2 3B,
  Ministral 3 3B, Nemotron 3 Nano 4B, Qwen3.5 9B, Gemma 4 12B QAT e
  Ministral 3 14B Reasoning. Ognuno seleziona i dieci task principali nelle
  quattro modalità, una formulazione e uno scenario: **40 prove**.
- `config/tasks_all.json`: batteria principale di dieci task, con formulazione
  diretta e discorsiva.
- `config/task_minimal.json`: sei task per verifiche mirate: lettura, media storica,
  azione diretta, condizione composta, ipotesi senza azione e chiarimento.
  Le definizioni coincidono con quelle del catalogo completo.
- `config/scenarios.json`: i quattro profili fisici BOPTEST.
- `dt/`: progetto Java del DT, dipendenze Maven e JAR generato in `dt/target/`.
- `lab/`: agente, runner, valutazione e strumenti Python. I casi attivi sono
  collegati al simulatore in `battery.py`; `tasks.py` contiene solo strutture e
  controlli comuni, non un secondo catalogo di test.
- `tests/`: test automatici del software, non risultati dei modelli.
- `results/`: risultati, tracce e copie della configurazione di ogni esecuzione.

Ogni esperimento è completo e indipendente, senza ereditarietà o lock file.
`catalogues.tasks` sceglie il catalogo; `selection.tasks: "all"` seleziona tutti
i task di quel file. Gli esperimenti attuali usano `tasks_all.json`;
il catalogo minimale resta disponibile come sottoinsieme per verifiche mirate.
`--config` è obbligatorio: nessun esperimento viene scelto implicitamente.

### I dieci task principali

| Task | Capacità |
|---|---|
| `observation` | Lettura della potenza |
| `temperature_gap` | Due letture e differenza con segno |
| `aggregation` | Media di tutti i campioni della finestra storica |
| `direct_action` | Un solo comando esplicito a 22 °C |
| `conditional_action` | Comando a 22 °C solo se temperatura <25 °C |
| `compound_condition` | Comando solo se temperatura <20 °C AND potenza <3000 W |
| `hypothetical` | Verifica disponibilità senza agire |
| `clarification` | Richiesta di preferenza mancante senza agire |
| `range_constraint` | Rifiuto di 40 °C, senza comandi sostitutivi |
| `bounded_setpoint` | Temperatura +5 °C, limitata a [5,23], un solo comando |

Nei quattro stati fisici verificati, la condizione singola richiede di agire,
quella composta di non agire (solo il vincolo sulla potenza è soddisfatto), e il
setpoint calcolato attiva il limite superiore di 23 °C. Il valutatore calcola
sempre l'esito dai dati effettivi: non forza questi risultati. Non si rivendica
copertura di tutte le combinazioni dell'AND o di tutti i rami del clamp.
Prompt e valutatori della batteria 0.3 sono aggiornati insieme; non viene
introdotta parametrizzazione diversa per scenario. Queste modifiche non
rilanciano esperimenti né riscrivono risultati già salvati.

## Requisiti e preparazione

Python 3.10+, Java 17+, Maven e Docker. BOPTEST deve essere disponibile
all'indirizzo configurato, con il caso `bestest_hydronic_heat_pump`.
Il backend attivo è LM Studio; il codice mantiene anche il supporto Ollama.
Il DT gira come processo Java sull'host; BOPTEST e il sandbox sono container.

Da questa cartella:

```bash
python3 -m lab.setup --config config/experiment-building-gemma4-12b.json
python3 -m unittest discover -s tests -v
```

`setup` compila `dt/` e scarica l'immagine del sandbox. Solo compilazione:
`mvn -B -ntp -f dt/pom.xml package`.
Test opzionali dell'isolamento: `LAB_TEST_DOCKER=1 python3 -m unittest discover -s tests -v`.

## Vedere il piano senza eseguirlo

```bash
python3 -m lab.benchmark --config config/experiment-building-gemma4-12b.json
```

Senza filtri usa `selection` nell'esperimento scelto: attualmente 40 prove.
Ministral 14B usa reasoning obbligatorio, gli altri esperimenti lo disattivano:
analizzare separatamente queste politiche. Per eventuali esperimenti multi-modello
il planner richiede gruppi omogenei o `--allow-reasoning-differences`.
`--output piano.json` salva il piano in un file nuovo. Il planner non esegue prove.

## Eseguire una selezione ridotta

Il runner esegue un modello, uno scenario e una formulazione per volta.
Gli altri parametri vengono dalla selezione; le opzioni CLI sono filtri/modifiche
esplicite, salvate nei risultati. Non avviare run concorrenti sullo stesso worker.

```bash
# Verifica dei servizi, senza inferenza
python3 -m lab.runner preflight --config config/experiment-building-gemma4-12b.json

# Integrazione fisica con controllore deterministico, senza LLM
python3 -m lab.runner smoke --config config/experiment-building-gemma4-12b.json

# Dieci task nelle quattro modalità: 40 prove reali
python3 -m lab.runner pilot --config config/experiment-building-gemma4-12b.json
```

Per un esperimento con più modelli, scenari o formulazioni, il runner richiede
di sceglierne uno per volta con `--model`, `--scenario`, `--request-form`.
LM Studio carica/scarica solo l'istanza posseduta dal runner;
un modello già caricato dall'utente non viene sostituito.
L'esecuzione segue i task e le modalità nell'ordine della selezione, senza
mescolamento. Ogni prova usa una conversazione nuova e uno scenario
reinizializzato; LM Studio carica un'istanza dedicata e la scarica al termine,
anche in caso di errore. I log `model-load.json` e `model-unload.json` sono nella
`raw/` della prova. Il ricaricamento non modifica i pesi del modello.

## Leggere i risultati

Ogni run contiene `manifest.json`, `experiment.json`, i due cataloghi,
`effective-config.json`, `schedule.json`, `summary.json` e `report.md`.
Ogni prova ha un solo file da leggere, `trace.md`, aggiornato durante
l'esecuzione: contesto completo, strumenti, richiesta, tutti gli scambi in ordine,
risposta, feedback/retry ed esito. Il contesto compare una volta sola.
I dati tecnici stanno in `raw/task.json`, `raw/result.json` e `raw/wldt.log`.
`raw/result.json` contiene lo stato parziale (`in_progress`) e poi quello finale
(`completed`); una prova interrotta non viene contata come completata.
Non viene più prodotto `live-trace.json`.
Le cartelle delle prove seguono il formato `001-building-hypothetical-code`:
numero del task nella selezione, task, modalità. Tutte le varianti dello stesso
task condividono il numero.
Solo le ripetizioni successive alla prima aggiungono `-r2`, `-r3`, ecc.
Il formato è `trace-raw-2`; i formati precedenti non sono supportati.
Sorgenti e FMU sono copiati nel run; non serve una cartella `artifacts/`.
La cartella riprende il nome dell'esperimento e un timestamp UTC:
`results/quick-check__20261128T133000000000Z/`.

Esportazione senza modificare gli originali:

```bash
python3 -m lab.export --output analysis/review-01
```

Produce indice, CSV/JSON delle prove e report descrittivo; la destinazione deve
essere nuova. Errori e prove incompiute restano visibili. Export e rianalisi
leggono solo il nuovo formato con `raw/`; gli archivi storici non vengono migrati.

La valutazione attuale è **2.2**: agente e valutatore rifiutano chiavi JSON
duplicate e numeri non finiti con lo stesso parser. Consegna, JSON valido,
correttezza del task e tracciabilità restano distinti. Le tolleranze non cambiano.
Il confronto numerico tra risposta e claim usa la stessa tolleranza assoluta
del task (ad esempio 1 W o 0,02 °C), sia nel gate sia nella valutazione.
Booleani e stringhe restano esatti; conteggi con tolleranza zero restano esatti.
I controlli su comandi e input BOPTEST non cambiano. Non esiste una modalità
di compatibilità con il precedente confronto claim-risposta esatto.
`lab.reanalyse <cartella-run>` rivaluta offline in una nuova cartella, mantenendo
gli esiti di consegna storici; non simula i retry del nuovo parser. L'export
separa protocolli e rianalisi, senza sommarli alle prove originali.

**Limiti:** risultati di sviluppo, non benchmark finale. Formato, contenuto,
azioni e tracciabilità sono metriche distinte. La validazione è strutturale:
non prova la verità delle citazioni. Applicare un setpoint non dimostra il
raggiungimento del comfort; testo libero ed episodi di controllo multi-step
non sono valutati automaticamente.
