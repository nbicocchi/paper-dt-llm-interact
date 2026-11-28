# DT–LLM Interaction Lab

Laboratorio per confrontare LLM locali che leggono e controllano un edificio
**BOPTEST**, esposto attraverso un **Digital Twin WLDT**. Non usa un simulatore
fisico scritto a mano.

## Versione corrente

- **10 task**: lettura, differenza di temperature, media storica, comando diretto,
  condizione singola, condizione composta, domanda ipotetica, chiarimento,
  richiesta fuori intervallo e setpoint calcolato con limite.
- **Tre architetture**: diretta, Orchestrated–External (piano fornito),
  Orchestrated–Self (piano dello stesso LLM).
- **Quattro esecutori**: Code, Tools, Claims, Validated.
- **Sei modelli**: Gemma 4 12B, Qwen3.5 9B, Llama3.2 3B, Nemotron 3 Nano 4B,
  Ministral 3 3B e Ministral 3 14B Reasoning.

In `dt-agent-lab/config/` ci sono **18 esperimenti indipendenti**, tre per modello:

```text
experiment-building-<modello>.json
experiment-building-orchestrated-external-<modello>.json
experiment-building-orchestrated-self-<modello>.json
```

Ogni esperimento seleziona 10 task × 4 esecutori, una ripetizione, formulazione
diretta e scenario `configured`: **40 prove, 720 nell'intera matrice**.
`configured` usa i parametri fisici del file senza override; non è casuale.
Ministral 14B richiede reasoning attivo: non va confuso con i modelli reasoning-off.

## Uso

Requisiti: Python 3.10+, Java 17+, Maven, Docker, BOPTEST disponibile e LM Studio
con i modelli configurati. URL, identità e budget sono espliciti nei JSON.

```bash
cd dt-agent-lab

# Verifica software offline; non avvia modelli o simulatori
python3 -m unittest discover -s tests -v

# Piano offline: nessun esperimento avviato
python3 -m lab.benchmark --config config/experiment-building-gemma4-12b.json

# Preparazione: compila il DT e scarica l'immagine sandbox
python3 -m lab.setup --config config/experiment-building-gemma4-12b.json

# Esecuzione reale, solo quando desiderata
python3 -m lab.runner pilot --config config/experiment-building-gemma4-12b.json
```

`--config` è obbligatorio. Eseguire un esperimento alla volta sullo stesso worker.
Le prove seguono l'ordine di task/esecutori, senza shuffle, con conversazione
nuova e istanza LM Studio dedicata per ogni task originale.

## Orchestrazione e valutazione

L'orchestratore **0.3** gestisce sottotask, dipendenze e passaggio delle evidenze.
Self produce solo un piano `steps`, senza strumenti; External usa decomposizioni
scritte da noi. Pianificazione, sottotask e sintesi finale condividono il budget
del task originale. Il DT resta congelato durante l'inferenza e avanza una volta
dopo l'intera esecuzione.

Il successo è valutato sul **task originale**, non sul numero di sottotask conclusi.
Formato, valori, azioni, effetti sugli input fisici e tracciabilità sono distinti.
I report separano errori di piano, esecuzione dei sottotask e consegna finale.

Claims registra dichiarazioni e riferimenti; Validated aggiunge feedback,
retry e blocco. **Sono controlli strutturali, non verifiche semantiche delle
evidenze né autorizzazioni preventive dei comandi.** Un blocco non annulla azioni
già inviate. External è un riferimento con assistenza aggiuntiva, non un limite
superiore garantito.

## Risultati e codice

- `dt-agent-lab/lab/`: runner, agente, orchestratore, valutazione ed export.
- `dt-agent-lab/tests/`: test offline; quattro test Docker sono opzionali.
- `dt-agent-lab/dt/`: adattatore WLDT Java.
- `dt-agent-lab/results/`: ogni run ha manifest, configurazioni e report;
  ogni prova ha un **`trace.md`** leggibile e dati tecnici in **`raw/`**.

I risultati, le analisi generate, BOPTEST esterno e gli artefatti di compilazione
non vengono versionati. Export e rianalisi scrivono in cartelle nuove senza
modificare gli originali.
