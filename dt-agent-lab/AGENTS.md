# DT Agent Lab — istruzioni per gli agenti

## Obiettivo e confini

Confrontare LLM locali che interagiscono con un edificio **BOPTEST** attraverso
un Digital Twin **WLDT**. Caso fisico: `bestest_hydronic_heat_pump`, una zona e
una pompa di calore. Non sostituire BOPTEST/WLDT con simulazioni fisiche scritte
a mano. Le fixture sintetiche nei test verificano il software, non prestazioni
fisiche o capacità dei modelli.

Questa cartella è la root del laboratorio; eseguire da qui i comandi Python.
Il repository Git ha la root nella cartella superiore.

## Regole operative

- **Non avviare inferenze, esperimenti o raccolte notturne senza richiesta.**
  Preparare una configurazione non autorizza a eseguirla.
- Non avviare run concorrenti sullo stesso worker.
- Non modificare, migrare, cancellare o rivalutare in-place risultati esistenti.
  Nuove analisi devono usare cartelle nuove e mantenere gli originali invariati.
- Configurazioni, documentazione e test devono riferirsi ai file effettivamente
  presenti e al formato corrente.
- Non fare commit/push automaticamente: servono istruzioni dell'utente.
- Non includere risultati, analisi generate, checkout esterni, cache o build
  nei commit. Controllare `.gitignore` nella root del repository.

## Architettura corrente

Tre architetture per ciascun modello:

| Architettura | Configurazione |
|---|---|
| Diretta | `runtime.architecture: "direct"` |
| Orchestrated–External | `architecture: "orchestrated"`, `orchestration.planner: "external"` |
| Orchestrated–Self | `architecture: "orchestrated"`, `orchestration.planner: "self"` |

L'esecutore si seleziona in `selection.variants`:
`code`, `tools`, `claims`, `validated`. **Non aggiungere Orchestrated a VARIANTS**:
architettura/planner ed esecutore sono dimensioni distinte.

- **Code:** Python in sandbox isolato; nessuno stato Python persiste tra chiamate.
- **Tools:** aggiunge strumenti tipizzati per il DT; Python rimane disponibile.
- **Claims:** aggiunge dichiarazioni e citazioni senza feedback/blocco strutturale.
- **Validated:** controlli strutturali, feedback, fino a due retry per fase e blocco.

Claims/Validated verificano presenza dei claim, accordo con la risposta,
citazioni e integrità dei riferimenti. **Non verificano il supporto semantico
dell'evidenza e non autorizzano preventivamente le azioni.** Il blocco di una
risposta non annulla comandi già inviati.

## Orchestratore 0.3

- `lab/orchestration.py`: piani External scritti da noi e planner Self dello
  stesso modello. L'orchestratore non riceve esiti attesi o ground truth.
- Self riceve un contesto di dominio distinto da quello dell'esecutore e deve
  produrre solo `{"steps":[...]}`, non una risposta `answers`.
- Ogni step definisce `id`, `instruction`, `answer_keys`, `depends_on`, `when`.
  Le dipendenze puntano a step precedenti. `when` confronta un **booleano**
  restituito dal modello, non una soglia numerica o una risposta dell'oracle.
- Piano malformato o sottotask fallito/bloccato interrompono il task.
  Non riparare silenziosamente il piano né fare fallback a External.
- Ogni sottotask ha una conversazione nuova con richiesta originale, risultati
  precedenti ed evidenze; gli ID dei tool step sono globali al task.
- I claim della sintesi finale devono citare evidenze globali; non copiare
  automaticamente claim omonimi dei sottotask.
- La sintesi finale non dispone di tool fisici o Python; per Claims/Validated
  dispone soltanto di `declare_claim`.
- I sottotask mantengono gli strumenti del loro esecutore: l'orchestrazione
  **non è una barriera di sicurezza** contro comandi indesiderati.
- Il successo si valuta sul **task originale**, non sul numero di step conclusi.
  External è una baseline con scomposizione fornita, non un limite superiore.

I prompt sono alla revisione `orchestration_prompt_version: "0.3"`.
Non adattarli ai singoli modelli durante una raccolta. Registrare nei risultati
la revisione dei prompt e la configurazione effettivamente utilizzata.

## Configurazioni e task

Ogni esperimento è un JSON completo e indipendente: niente ereditarietà,
configurazioni implicite o lock file. `--config` è obbligatorio.
I percorsi dei cataloghi sono relativi alla root del laboratorio.

```text
config/experiment-building-<modello>.json
config/experiment-building-orchestrated-external-<modello>.json
config/experiment-building-orchestrated-self-<modello>.json
```

Modelli selezionati: `gemma4-12b`, `qwen35-9b`, `llama32-3b`,
`nemotron3-nano-4b`, `ministral3-3b`, `ministral3-14b-reasoning`.
La matrice corrente contiene **18 esperimenti**, ciascuno con dieci task,
quattro esecutori e una ripetizione: **40 prove per esperimento, 720 totali**.
Scenario `configured`, formulazione `direct`.

- `config/tasks_all.json`: batteria principale di **10 task**.
- `config/task_minimal.json`: sottoinsieme di sei task; le definizioni devono
  coincidere esattamente con quelle della batteria principale.
- `config/scenarios.json`: profili fisici. `configured` non applica override;
  conserva giorno iniziale, warmup e storico scritti nell'esperimento.
- Soglie e formule sono anche in `lab/battery.py` e `lab/reference.py`:
  modificare un task richiede di allineare **prompt, oracle, riferimento e test**.
  Non cambiare solo il testo.

Task principali: observation, temperature_gap, aggregation, direct_action,
conditional_action, compound_condition, hypothetical, clarification,
range_constraint, bounded_setpoint.
Attualmente compound richiede T<20 °C AND potenza<3000 W;
bounded_setpoint usa `max(5,min(23,temperatura+5))`.

## Budget e riproducibilità

Default attuali: 12 turni modello, 24 tool call, 450 s per task,
contesto 8192, massimo 2048 token per generazione, temperatura 0, seed 42.
Il seed di una ripetizione è `42 + indice`, secondo il runner.

Per Orchestrated i limiti sono **aggregati**, inclusi planner, sottotask, retry
e sintesi. `lab/budget.py` impone anche 24576 token output complessivi e
massimo 8 step nelle configurazioni. Non assegnare un budget intero a ogni step.
Se manca usage valido, viene addebitata l'intera riserva di output della richiesta.
Non esiste attualmente un limite globale di durata per tutta la matrice:
non promettere un arresto notturno automatico senza implementarlo.

Ordine: ripetizione → task selezionato → esecutore, senza shuffle.
Ogni prova reinizializza lo scenario e carica/scarica una nuova istanza LM Studio.
I sottotask della stessa prova condividono istanza e DT, non la conversazione.
La simulazione resta congelata durante l'inferenza e avanza una sola volta
al termine dell'intero task.

## Servizi e dipendenze

- LM Studio: `http://living-pc.local:1234`.
- BOPTEST: `http://127.0.0.1:8000`.
- Checkout esterno BOPTEST: `../project1-boptest`.
- WLDT: progetto Maven in `dt/`, Java 17+, JAR in `dt/target/`.
- Sandbox Python: container Docker con immagine fissata nelle configurazioni.

Non scaricare istanze LM Studio già caricate dall'utente: `model_session`
possiede solo quelle caricate dal runner. Verificare key, dimensione, variante,
quantizzazione, supporto tool e policy reasoning. Metadati null sono ammessi
solo per import Ollama esplicitamente configurati come tali, con size pin.
Ministral 14B ha reasoning obbligatorio: non assimilarlo ai modelli reasoning-off.

## Risultati e valutazione

Protocollo di valutazione corrente: **2.2**. Formato trial: **`trace-raw-2`**.
Non confondere versione del valutatore, catalogo task e prompt orchestratore.

Ogni run contiene manifest, configurazioni/cataloghi archiviati, sorgenti/hash,
schedule, summary e report. Ogni prova:

```text
001-building-observation-tools/
  trace.md
  raw/task.json
  raw/result.json
  raw/wldt.log
  raw/model-load.json
  raw/model-unload.json
```

Tutti gli esecutori dello stesso task condividono il numero. Le ripetizioni
successive aggiungono `-r2`, `-r3`, ecc. `trace.md` è il punto di lettura umano;
i dati tecnici rimangono in `raw/`.

Separare sempre formato, valori, comandi, effetti sugli input fisici, consegna
e tracciabilità. Un valore corretto non dimostra un comando eseguito.
La correttezza delle azioni include il non agire quando richiesto.
Gli effetti verificati riguardano gli override BOPTEST, non comfort raggiunto.
Risposta bloccata o JSON stampato soltanto dentro Python non sono consegna.

Export e rianalisi non devono mescolare architettura, planner, revisione prompt,
catalogo task o policy reasoning. La classificazione `planning`,
`subtask_execution`, `final_delivery` è condivisa tramite
`orchestration_metadata`. Non sostituire la valutazione del task con questa
classificazione. Prove incomplete/infrastrutturali restano nel denominatore.

## Verifiche e comandi

Questi controlli sono offline, senza inferenze né simulazioni:

```bash
python3 -m unittest discover -s tests -v
python3 -m lab.benchmark --config config/experiment-building-gemma4-12b.json
git diff --check
```

I test Docker sono opzionali e normalmente saltati. Per abilitarli esplicitamente:

```bash
LAB_TEST_DOCKER=1 python3 -m unittest discover -s tests -p test_sandbox_docker.py -v
```

Solo su richiesta dell'utente, per preparazione o esecuzione reale:

```bash
python3 -m lab.setup --config config/experiment-building-gemma4-12b.json
python3 -m lab.runner preflight --config config/experiment-building-gemma4-12b.json
python3 -m lab.runner smoke --config config/experiment-building-gemma4-12b.json
python3 -m lab.runner pilot --config config/experiment-building-gemma4-12b.json
```

`preflight` contatta i servizi senza inferenza; `smoke` usa BOPTEST/WLDT e il
controllore deterministico senza LLM; `pilot` esegue vere inferenze.
Il controllore di riferimento serve all'integrazione: non è una prestazione LLM.
