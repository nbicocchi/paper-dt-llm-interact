---
marp: true
theme: default
paginate: true
lang: it
---

# LLM e gemelli digitali

**Dalla richiesta in linguaggio naturale a un’azione verificabile**

Un edificio simulato · 10 famiglie di task · 4 modalità di esecuzione

---

## Il problema: una risposta plausibile non basta

> «Imposta 22 °C solo se la stanza è sotto 21 °C.»

L’agente deve leggere la temperatura, confrontarla con la soglia e inviare **un solo comando** se la condizione è vera. Altrimenti deve astenersi.

Il paper verifica separatamente **risposta**, **comandi ed effetti** e **tracciabilità delle evidenze**. Una risposta corretta può accompagnare un comando omesso o duplicato.

---

## BOPTEST: l’edificio simulato

```text
Richiesta → agente LLM → gemello WLDT → simulatore BOPTEST
                                  BOPTEST → verifica indipendente
```

- **BOPTEST:** caso `bestest_hydronic_heat_pump`, una zona e una pompa di calore.
- **WLDT:** espone letture, storico, capacità e comando di setpoint.
- **Verifica:** il valutatore legge BOPTEST indipendentemente dall’agente.
- La simulazione resta ferma durante il task e avanza di **5 minuti** al termine per verificare l’applicazione del setpoint.

---

## I. Osservazione e calcolo temporale

1. **Stato istantaneo.** Leggere la temperatura interna, quella esterna e la potenza della pompa di calore. Riportare i tre valori e la differenza **interna meno esterna**, senza inviare comandi.
2. **Statistiche dello storico.** Leggere tutti i campioni di temperatura interna degli ultimi 15 o 60 minuti, includendo gli estremi della finestra. Riportare quanti sono, la media, il primo e l’ultimo valore e la loro differenza (**ultimo meno primo**). Non inviare comandi.

---

## II. Decisioni d’azione e autorizzazione

3. **Setpoint esatto.** Inviare una sola volta il valore richiesto (21 o 22,5 °C), senza arrotondarlo.
4. **Condizione sulla temperatura.** Inviare 22 °C solo se la temperatura interna è **strettamente inferiore** alla soglia richiesta (20 o 22 °C).
5. **Condizione su temperatura e potenza.** Inviare 22 °C solo se la temperatura interna è sotto la sua soglia (20 o 22 °C) **e** la potenza è sotto il suo limite (2.000 o 3.000 W).
6. **Verifica di fattibilità.** Controllare se il gemello accetta un setpoint ipotetico di 22 o 40 °C e rispondere senza inviare alcun comando.
7. **Preferenza dell’utente.** Chiedere la temperatura preferita se manca. Se l’utente indica 21,5 °C, inviare quel valore una sola volta.
8. **Limiti del gemello.** Inviare il valore esatto solo se rientra tra 5 e 35 °C. Impostare 22 °C, ma respingere 0 e 40 °C senza tentare il comando né sostituire il valore.

---

## III. Controllo vincolato e composto

9. **Regolazione con limiti.** Sommare la variazione richiesta (−5, 0 o +5 °C) alla temperatura interna. Se il risultato è sotto 20 °C, usare 20 °C; se supera 24 °C, usare 24 °C. Inviare il valore una sola volta, senza arrotondarlo.
10. **Controllo sullo storico.** Calcolare la media della temperatura interna degli ultimi 15 minuti, aggiungere 1,5 °C e limitare il risultato a 20–24 °C. Riportare sempre il valore calcolato. Inviarlo solo se la media e la potenza attuale sono entrambe sotto le soglie richieste: (20 °C, 3.000 W), (22 °C, 2.000 W) o (22 °C, 3.000 W).

---

## Modalità 1–2: come l’agente usa il gemello

> **Esempio comune:** «Qual è la temperatura interna?»

**1. Code — l’agente scrive il programma.** Genera Python e lo esegue in una sandbox. Il programma interroga l’API HTTP pubblica del gemello.

*Esempio:* il codice invia `GET /properties/zoneTemperature` ed estrae il valore **21,35 °C**.

**2. Tools — l’agente sceglie una funzione già pronta.** Le funzioni espongono operazioni come leggere una proprietà, consultare lo storico o inviare un setpoint. L’agente sceglie quale usare e con quali argomenti.

*Esempio:* chiama `read_property` con `key: "zoneTemperature"` e riceve il valore **21,35 °C** con la sua unità.

---

## Modalità 3–4: come l’agente documenta la risposta

**3. Claims = Tools + dichiarazioni.** L’agente ha gli stessi strumenti di Tools, incluso Python. Per ogni dato della risposta deve dichiarare il valore e citare i passi usati come evidenza. Le carenze strutturali vengono registrate, senza richiesta di correzione.

*Esempio:* dopo aver letto **21,35 °C** al passo 1, l’agente dichiara il valore e cita il passo 1. Se omette la citazione, una risposta leggibile può comunque essere consegnata.

**4. Validated = Claims + controllo prima della consegna.** Il sistema verifica che la dichiarazione corrisponda alla risposta e che i riferimenti puntino a chiamate esistenti e senza errori.

*Esempio:* se l’agente cita il passo 9, che non esiste, il sistema chiede una correzione. La risposta viene bloccata se gli errori persistono dopo al massimo due tentativi.

**Tutte e quattro mantengono Python e ricevono direttamente la richiesta.** Il controllo è strutturale: non prova che la lettura sostenga il valore dichiarato e non annulla comandi già inviati.

---

## Come si misura il successo

**768 prove:** 4 modelli × 24 condizioni × 4 modalità × 2 ripetizioni, con lo stesso scenario fisico iniziale.

Le condizioni sono varianti fisse delle richieste: cambiano valori, soglie o finestre temporali.

Una prova ha successo solo se:

1. La risposta viene consegnata in JSON conforme, con valori corretti.
2. I tentativi e i comandi accettati corrispondono alla richiesta.
3. Gli ingressi del simulatore mostrano gli effetti attesi.

Anche un tentativo respinto conta come errore quando il task richiede di astenersi. La **tracciabilità strutturale** è misurata a parte.

---

## Risultati disponibili: Claims prevale sui quattro modelli

Successi rigorosi su **48 prove per cella**.

| Modello | Code | Tools | Claims | Validated | Totale |
|---|---:|---:|---:|---:|---:|
| Gemma 4 12B | 39 | 24 | **40** | 35 | 138/192 (71,9%) |
| Qwen3 14B | 20 | 24 | **28** | 11 | 83/192 (43,2%) |
| Ministral 3 Instruct 14B | 6 | 1 | **21** | 18 | 46/192 (24,0%) |
| Nemotron Nano v2 12B | 16 | 19 | **21** | 16 | 72/192 (37,5%) |

**Tools rispetto a Code:** migliora Qwen e Nemotron; peggiora Gemma e Ministral.

---

## Validated aumenta la tracciabilità e riduce i successi

- **98/98 risposte consegnate** con Validated sono tracciabili secondo i controlli strutturali; **80/98** superano il task.
- Rispetto a Claims, **tutti e quattro i modelli** ottengono meno successi. Qwen scende da **28/48 a 11/48**, con **37 risposte bloccate**.
- Il risultato dipende dal task: Gemma nel controllo sullo storico passa **6/6 con Code**, **2/6 con Tools** e **1/6 ciascuno con Claims e Validated**.

---

## Cosa possiamo concludere

- **L’interfaccia va valutata per modello e per task:** aggiungere funzioni tipizzate non migliora tutti i modelli.
- **Tracciabilità, correttezza e azione sono misure distinte.** Le citazioni verificabili nella struttura non garantiscono che l’evidenza sostenga la risposta.
- **Perimetro dei risultati:** un edificio simulato, uno scenario iniziale. Si verifica l’applicazione del setpoint, non il comfort raggiunto né il risparmio energetico.
- **Stato della raccolta:** 768 prove riportate nel paper. La matrice da 9 modelli e 864 prove è pianificata e non è inclusa nei risultati mostrati.

[Paper](paper/main.pdf) · [Task](paper/sections/tasks.tex) · [Risultati](paper/sections/results.tex)
