# Idea: variante Orchestrated

Stato: proposta, non implementata.

## Obiettivo

Un orchestratore esterno scompone il task iniziale in sottotask e li affida
al modello uno alla volta. Gestisce sequenza, dipendenze e condizioni di
prosecuzione, aiutando il modello a non perdere l'obiettivo.

È una variante architetturale distinta: nelle quattro modalità attuali il
modello riceve il task completo e decide come procedere; in Orchestrated
il controllo del flusso appartiene all'orchestratore.

## Collocazione negli esperimenti

Non mescolare inizialmente Orchestrated alle quattro modalità esistenti.
Usare esperimenti separati, con gli stessi task originali e la stessa
valutazione finale.

I sottotask possono essere eseguiti con uno dei supporti già disponibili:
Code, Tools, Claims o Validated. Distinguere quindi:

```text
Variante: Orchestrated
Esecutore: Tools
```

Primo confronto proposto: **Tools contro Orchestrated con esecutore Tools**.
La differenza da studiare è il controllo esterno del flusso, non il cambio
degli strumenti disponibili.

## Esempio

Task originale:

> Se la temperatura è sotto 22 °C e la potenza sotto 3000 W, imposta 22 °C.

Possibile sequenza gestita dall'orchestratore:

1. Chiedere al modello di leggere la temperatura.
2. Chiedere al modello di leggere la potenza.
3. Fornire le due osservazioni e chiedere di valutare la condizione.
4. Se soddisfatta, chiedere di inviare un solo comando a 22 °C.
5. Chiedere il riepilogo dell'esito reale.

Un task originale diventa così N esecuzioni di sottotask, ma rimane
**una sola unità di valutazione finale**.

## Scelte proposte e questioni aperte

- Per iniziare, piani deterministici scritti da noi, senza un secondo LLM
  pianificatore. Si misura il beneficio di una scomposizione fornita,
  non la capacità del modello di pianificare.
- Ogni sottotask riceve le istruzioni pertinenti e i risultati necessari
  dei precedenti, conservando la provenienza delle osservazioni.
- Definire come gestire errori, risultati mancanti e risposte bloccate:
  l'orchestratore non deve inventare risultati o dichiarare successo.
- Definire il contratto tra sottotask e le condizioni che autorizzano
  a procedere, specialmente prima di azioni fisiche.
- Stabilire budget confrontabili a livello del task originale. Assegnare
  a ciascun sottotask l'intero budget attuale darebbe più risorse alla
  variante orchestrata: l'eventuale differenza va dichiarata.
- Registrare chiamate, token, tempo, errori e tentativi dell'intero task,
  oltre alla traccia dei singoli sottotask.
- Mantenere BOPTEST + WLDT, scenario iniziale equivalente e stessa
  semantica di avanzamento della simulazione.
- Valutare risposta, comandi ed effetti rispetto al task originale:
  completare i singoli sottotask non basta.

## Ipotesi

Il controllo esterno del flusso può ridurre omissioni, loop e perdita
dell'obiettivo nei task composti, senza cambiare il modello.
