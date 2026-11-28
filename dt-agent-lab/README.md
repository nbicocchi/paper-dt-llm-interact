# DT Agent Lab

Laboratorio per confrontare LLM che interagiscono con un edificio simulato da
**BOPTEST**, esposto tramite un **Digital Twin WLDT**.
Varianti: `code`, `tools`, `claims`, `validated`.

## Struttura

- `config/experiment-quick-check.json`: tre prove con Nemotron e tool.
- `config/experiment-building-nemotron.json`: tutti i 24 task nelle quattro modalità, 96 prove.
- `config/experiment-building-comparison.json`: confronto esteso tra modelli e varianti.
- `config/tasks.json`: i 24 task, con formulazione diretta e discorsiva.
- `config/scenarios.json`: i quattro profili fisici BOPTEST.
- `dt/`: progetto Java del DT, dipendenze Maven e JAR generato in `dt/target/`.
- `lab/`: agente, runner, valutazione e strumenti Python. I casi attivi sono
  collegati al simulatore in `battery.py`; `tasks.py` contiene solo strutture e
  controlli comuni, non un secondo catalogo di test.
- `tests/`: test automatici del software, non risultati dei modelli.
- `results/`: risultati, tracce e copie della configurazione di ogni esecuzione.

Ogni esperimento è completo e indipendente, senza ereditarietà o lock file.
`--config` è obbligatorio: nessun esperimento viene scelto implicitamente.

## Requisiti e preparazione

Python 3.10+, Java 17+, Maven e Docker. BOPTEST deve essere disponibile
all'indirizzo configurato, con il caso `bestest_hydronic_heat_pump`.
Il backend attivo è LM Studio; il codice mantiene anche il supporto Ollama.
Il DT gira come processo Java sull'host; BOPTEST e il sandbox sono container.

Da questa cartella:

```bash
python3 -m lab.setup --config config/experiment-quick-check.json
python3 -m unittest discover -s tests -v
```

`setup` compila `dt/` e scarica l'immagine del sandbox. Solo compilazione:
`mvn -B -ntp -f dt/pom.xml package`.
Test opzionali dell'isolamento: `LAB_TEST_DOCKER=1 python3 -m unittest discover -s tests -v`.

## Vedere il piano senza eseguirlo

```bash
python3 -m lab.benchmark --config config/experiment-quick-check.json
```

Senza filtri usa `selection` nell'esperimento scelto. Il quick-check prevede tre
esecuzioni. Il confronto esteso include modelli con reasoning diverso:
scegliere un gruppo omogeneo con `--models` o consentire
esplicitamente la differenza con `--allow-reasoning-differences`.
`--output piano.json` salva il piano in un file nuovo. Il planner non esegue prove.

## Eseguire una selezione ridotta

Il runner esegue un modello, uno scenario e una formulazione per volta.
Gli altri parametri vengono dalla selezione; le opzioni CLI sono filtri/modifiche
esplicite, salvate nei risultati. Non avviare run concorrenti sullo stesso worker.

```bash
# Verifica dei servizi, senza inferenza
python3 -m lab.runner preflight --config config/experiment-quick-check.json

# Integrazione fisica con controllore deterministico, senza LLM
python3 -m lab.runner smoke --config config/experiment-quick-check.json

# Lettura, azione e chiarimento: tre prove reali
python3 -m lab.runner pilot --config config/experiment-quick-check.json
```

Per un esperimento con più modelli, scenari o formulazioni, il runner richiede
di sceglierne uno per volta con `--model`, `--scenario`, `--request-form`.
LM Studio carica/scarica solo l'istanza posseduta dal runner;
un modello già caricato dall'utente non viene sostituito.

## Leggere i risultati

Ogni run contiene `manifest.json`, `experiment.json`, i due cataloghi,
`effective-config.json`, `schedule.json`, `summary.json` e `report.md`.
Ogni prova ha `task.json`, `result.json`, traccia agente e log WLDT.
Sorgenti e FMU sono copiati nel run; non serve una cartella `artifacts/`.
La cartella riprende il nome dell'esperimento e un timestamp UTC:
`results/quick-check__20261128T133000000000Z/`.

Esportazione senza modificare gli originali:

```bash
python3 -m lab.export --output analysis/review-01
```

Produce indice, CSV/JSON delle prove e report descrittivo; la destinazione deve
essere nuova. Errori e prove incompiute restano visibili. Gli archivi precedenti
rimangono leggibili, anche se contengono vecchi percorsi.

La valutazione attuale è **2.1**: agente e valutatore rifiutano chiavi JSON
duplicate e numeri non finiti con lo stesso parser. Consegna, JSON valido,
correttezza del task e tracciabilità restano distinti. Le tolleranze non cambiano.
`lab.reanalyse <cartella-run>` rivaluta offline in una nuova cartella, mantenendo
gli esiti di consegna storici; non simula i retry del nuovo parser. L'export
separa protocolli e rianalisi, senza sommarli alle prove originali.

**Limiti:** risultati di sviluppo, non benchmark finale. Formato, contenuto,
azioni e tracciabilità sono metriche distinte. La validazione è strutturale:
non prova la verità delle citazioni. Applicare un setpoint non dimostra il
raggiungimento del comfort; testo libero ed episodi di controllo multi-step
non sono valutati automaticamente.
