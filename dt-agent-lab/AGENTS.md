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

Il codice supporta tre architetture; la campagna corrente usa soltanto Direct:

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

## Orchestratore 1.0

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

I prompt sono alla revisione `orchestration_prompt_version: "1.0"`.
Non adattarli ai singoli modelli durante una raccolta. Registrare nei risultati
la revisione dei prompt e la configurazione effettivamente utilizzata.

## Configurazioni e task

Ogni esperimento è un JSON completo e indipendente: niente ereditarietà,
configurazioni implicite o lock file. `--config` è obbligatorio.
I percorsi dei cataloghi sono relativi alla root del laboratorio.

```text
config/experiment-building-<modello>.json
```

Sei esperimenti Direct completi e indipendenti: `qwen3-14b`,
`nemotron-nano-12b-v2`, `gemma4-12b`, `mistral-nemo-instruct-2407`, `qwen3.5-9b`,
`ministral3-14b-instruct`. Embedding e Ministral Reasoning esclusi.
DeepSeek R1 Distill escluso: reasoning attivo nonostante la richiesta `none`
e nessuna chiamata nativa nei pilot. Risultati storici invariati.
Gemma 3 escluso: definizioni tool assenti dal prompt renderizzato in LM Studio.
Qwen2.5 Coder escluso: tool esposti, ma formato delle chiamate non rispettato
nei controlli d'integrazione. Risultati storici invariati.
Ogni configurazione seleziona 10 famiglie / 24 condizioni, quattro esecutori,
scenario `configured` e **tre ripetizioni: 288 prove per modello, 1728 pianificate
in totale**. La compatibilità effettiva richiede verifica d'integrazione.
Formulazione `direct`, reasoning richiesto `none`, seed 42.
Il metadato `trained_for_tool_use` non blocca il
runner: la capacità va verificata sulle chiamate effettive, anche per Code
che usa `execute_python`. Restano i controlli su identità, reasoning e formato
delle chiamate native; non introdurre fallback testuali silenziosi.
Istruzioni dei task e budget sono identici fra i sei modelli; non sono stati aumentati
rispetto al test Gemma precedente. Parametri delle condizioni invariati.
Le configurazioni External e Self sono state rimosse: non fanno parte della
campagna corrente. Il codice e i relativi test offline restano disponibili;
i test usano fixture in memoria, senza richiedere cataloghi sperimentali aggiuntivi.
Preparare i file non autorizza la raccolta. Per i nuovi modelli verificare
inferenza, reasoning effettivo e tool calling prima di congelare il protocollo.

- `config/tasks_all.json`: unico catalogo eseguibile, **10 famiglie e 24 condizioni**.
- `TASKS.md`: contratti, motivazioni e requisiti di copertura fisica.
- `selection.conditions`: `"all"` oppure mappa task → lista di condizioni;
  una famiglia omessa dalla mappa usa tutte le sue condizioni.
- `config/scenarios.json`: profili fisici. `configured` non applica override;
  conserva giorno iniziale, warmup e storico scritti nell'esperimento.
- Soglie e formule sono anche in `lab/battery.py` e `lab/reference.py`:
  modificare un task richiede di allineare **prompt, oracle, riferimento e test**.
  Non cambiare solo il testo.

Task: signed_snapshot, history_statistics, exact_setpoint, temperature_condition,
conjunctive_condition, capability_without_action, preference_resolution,
range_guard, clamped_adjustment, history_conditioned_control.
Parametri fissi per condizione; non derivarli dal numero di ripetizione.
L'oracle legge BOPTEST, il riferimento risolve indipendentemente tramite API DT.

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

Ordine: ripetizione → task selezionato → condizione → esecutore, senza shuffle.
Ogni prova reinizializza lo scenario e crea una conversazione nuova.
Il runner carica una sola istanza LM Studio per raccolta e la scarica all'uscita,
anche in caso di errore o interruzione. Non azzera le cache interne del server.
La policy è registrata nel manifest; `model-load.json` e `model-unload.json`
sono nella root della raccolta, non nelle singole prove.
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
solo per import Ollama esplicitamente configurati come tali, con size pin,
oppure per `model_variant` con `allow_missing_variant: true`, null esplicito,
quantizzazione nota e size pin: l'API deve effettivamente omettere la variante.
Ministral Instruct e Nemotron usano questa seconda eccezione. Se la variante
diventa disponibile, aggiornare il pin: non ignorare un nuovo valore.
I Direct richiedono reasoning disattivato. Ministral Instruct e Mistral Nemo
non espongono metadati reasoning.
Verificare il comportamento effettivo, non soltanto il supporto.

Profili wire LM Studio espliciti in `models[].lmstudio_profile`:
`mistral_nemo` rimappa gli ID nativi a nove caratteri nella sola richiesta,
mantenendo coerenti chiamate e risultati; le risposte raw restano invariate.
Incorpora inoltre il testo system nel primo messaggio user, come nel rendering
iniziale del template, per conservarlo dopo i risultati tool.
`nemotron_v2` aggiunge `/no_think` all'ultimo messaggio utente quando il
reasoning richiesto è `none`: il template consuma questo controllo.
Nessun fallback da testo a tool. Configurazione e richieste archiviano il profilo
e le trasformazioni. Non mescolare raccolte precedenti e successive alla correzione.

## Risultati e valutazione

Protocollo di valutazione corrente: **3.0**. Formato trial: **`trace-raw-3`**.
Non confondere versione del valutatore, catalogo task e prompt orchestratore.

Ogni run contiene manifest, configurazioni/cataloghi archiviati, sorgenti/hash,
schedule, summary e report. Ogni prova:

```text
001-building-signed-snapshot-tools-c-current/
  trace.md
  raw/task.json
  raw/result.json
  raw/wldt.log
```

La schedule contiene oggetti espliciti con task_id, condition_id, variant,
repetition. Tutti gli esecutori dello stesso task condividono il numero. Le ripetizioni
successive aggiungono `-r2`, `-r3`, ecc. `trace.md` è il punto di lettura umano;
i dati tecnici rimangono in `raw/`.

Separare sempre formato, valori, comandi, effetti sugli input fisici, consegna
e tracciabilità. Un valore corretto non dimostra un comando eseguito.
La correttezza delle azioni include il non agire quando richiesto.
Contare separatamente tentativi emessi (anche rifiutati o non eseguiti),
comandi accettati ed effetti. Tolleranze numeriche per campo; conteggi
obbligatoriamente interi JSON. Comandi/input: tolleranza assoluta `1e-6`.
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

`tests/test_campaign.py` è l'unico controllo della matrice corrente; gli altri
test verificano comportamenti generici. La suite dedicata all'orchestratore,
fuori dalla campagna Direct, è separata in `tests/optional_orchestration.py`:

```bash
python3 -m unittest discover -s tests -p 'optional_*.py' -v
```

Eseguirla quando si modifica orchestrazione o interfacce condivise agente/budget.
Comandi e distinzione delle suite sono descritti in `tests/README.md`.

Solo su richiesta dell'utente, per preparazione o esecuzione reale:

```bash
python3 -m lab.setup --config config/experiment-building-gemma4-12b.json
python3 -m lab.runner preflight --config config/experiment-building-gemma4-12b.json --scenario configured
python3 -m lab.runner smoke --config config/experiment-building-gemma4-12b.json --scenario configured
python3 -m lab.runner pilot --config config/experiment-building-gemma4-12b.json --scenario configured
```

`preflight` contatta i servizi senza inferenza; `smoke` usa BOPTEST/WLDT e il
controllore deterministico senza LLM; `pilot` esegue vere inferenze.
Il controllore di riferimento serve all'integrazione: non è una prestazione LLM.

`python3 -m lab.coverage <smoke-run> [<smoke-run> ...] --output <nuova-cartella>`
verifica offline copertura e discriminazione dagli archivi smoke correnti.
Non considera i risultati esplorativi compatibili con la nuova batteria.
Il paper è fuori dallo scope: non modificarlo.
