"""Readable trial transcript; technical files stay in raw/."""
import json

from .response import DECODER

TRIAL_FORMAT = "trace-raw-3"


def save(path, data):
    """Replace a checkpoint atomically so readers never see partial JSON."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    temporary.replace(path)


def trial_name(index, variant, task_id, repetition, condition_id):
    """Task number is shared across variants; later repetitions need a suffix."""
    name = f"{index:03d}-{task_id.replace('.', '-').replace('_', '-')}-{variant}"
    name += f"-c-{condition_id}"
    return name if repetition == 0 else f"{name}-r{repetition + 1}"


def data_path(directory, name):
    """All trial-level machine data lives in raw/."""
    return directory / "raw" / name


def write_trace(directory, task, record, config):
    agent = record.get("agent", {})
    lines = [f"# {task['id']} · {record['variant']}", "",
             f"Stato: **{record.get('state', 'completed')}** · "
             f"agente: `{agent.get('status', 'in corso')}`", "",
             "## Configurazione", ""]
    settings = {
        "condition_id": task.get("condition_id"),
        "parameters": task.get("parameters"),
        "answer_types": task.get("answer_types"),
        "numeric_tolerances": task.get("numeric_tolerances"),
        "physical_preparation": {key: config.get(key) for key in (
            "case", "scenario_start", "warmup_seconds", "history_steps", "step_seconds")},
        "model": config.get("model_id", config.get("model")),
        "backend": config.get("backend", "ollama"),
        "reasoning": config.get("reasoning_effort", config.get("thinking")),
        "generation": dict(config["generation"],
                           seed=config["generation"]["seed"] + record["repetition"]),
        "max_model_turns": config.get("max_model_turns"),
        "max_tool_calls": config.get("max_tool_calls"),
        "validation_retries": config.get("validation_retries"),
        "request_timeout_seconds": config.get("request_timeout_seconds"),
        "task_timeout_seconds": config.get("task_timeout_seconds"),
        "architecture": config.get("architecture", "direct"),
        "orchestration": config.get("orchestration"),
    }

    def block(value, language="text"):
        text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)
        # Model output may itself contain Markdown fences.
        fence = "```"
        while fence in text:
            fence += "`"
        lines.extend([fence + language, text, fence, ""])

    block(settings, "json")
    if agent.get("architecture") == "orchestrated":
        lines.extend(["## Orchestrazione", "",
                      "Un solo task valutato; pianificazione e sottotask condividono il budget. "
                      "Ogni fase esecutiva ha una conversazione nuova e lo stesso DT congelato.", ""])
        block({"planner": agent.get("planner"), "plan": agent.get("plan"),
               "budget": agent.get("budget")}, "json")
        for phase in agent.get("phases", []):
            lines.append(f"- Fase `{phase['id']}`: `{phase.get('state', 'in_progress')}`"
                         + (f" — {phase['reason']}" if phase.get("reason") else "")
                         + (f" — strumenti: {', '.join(phase['tools']) or 'nessuno'}"
                            if "tools" in phase else ""))
        lines.append("")
    lines.extend(["## Strumenti disponibili", "",
                  "Descrizioni e parametri esatti; omesso solo l'involucro del protocollo.", ""])
    for entry in record.get("tools", []):
        function = entry["function"]
        lines.extend([f"### `{function['name']}`", "", function["description"], ""])
        block(function["parameters"], "json")
    lines.extend(["## Conversazione completa, in ordine", "",
                  "Ogni messaggio compare una volta. Il contesto resta nei turni successivi; "
                  "i risultati attesi non vengono dati al modello.", ""])
    messages = agent.get("messages", [])
    if not messages:
        lines.extend(["Nessuna conversazione LLM registrata (controllore deterministico "
                      "oppure esecuzione non ancora iniziata).", ""])
        block(task["prompt"])
        for step in agent.get("steps", []):
            block(step, "json")
    labels = {"system": "Contesto / istruzioni", "user": "Richiesta o feedback",
              "assistant": "Modello", "tool": "Risultato dello strumento"}
    for index, message in enumerate(messages, 1):
        role = message["role"]
        lines.extend([f"### {index}. {labels.get(role, role)}", ""])
        if message.get("orchestration_phase"):
            lines.extend([f"Fase: `{message['orchestration_phase']}`", ""])
        if message.get("tool_name"):
            lines.extend([f"Strumento: `{message['tool_name']}`", ""])
        content = message.get("content")
        if content:
            if role in ("tool", "assistant"):
                try:
                    decoded = DECODER.decode(content)
                except (ValueError, TypeError):
                    block(content)
                else:
                    if role == "tool" and isinstance(decoded, dict) and "stdout" in decoded:
                        lines.extend(["Output Python:", ""])
                        block(decoded["stdout"])
                        lines.extend(["Esito e chiamate HTTP effettive:", ""])
                        block({key: value for key, value in decoded.items() if key != "stdout"}, "json")
                    else:
                        block(decoded, "json")
            else:
                block(content)
        for key in ("reasoning_content", "thinking"):
            if message.get(key):
                lines.extend(["Contenuto di reasoning registrato:", ""])
                block(message[key])
        for call in message.get("tool_calls") or []:
            function = call["function"]
            lines.extend([f"Chiama **`{function['name']}`**", ""])
            arguments = function["arguments"]
            if isinstance(arguments, str):
                try:
                    decoded = DECODER.decode(arguments)
                except (ValueError, TypeError):
                    decoded = None
                if function["name"] == "execute_python" and isinstance(decoded, dict) and set(decoded) == {"code"}:
                    block(decoded["code"], "python")
                else:
                    # Preserve malformed/duplicate JSON arguments too.
                    block(arguments, "json")
            elif (function["name"] == "execute_python" and isinstance(arguments, dict)
                  and set(arguments) == {"code"}):
                block(arguments["code"], "python")
            else:
                block(arguments, "json")
    lines.extend(["## Esito dell'agente", ""])
    if agent.get("status") == "blocked":
        lines.extend(["**Risposta bloccata: non consegnata.** I tentativi sono sopra.", ""])
    if agent.get("error"):
        block(agent["error"])
    for index, attempt in enumerate(agent.get("attempts", []), 1):
        if attempt.get("issues"):
            lines.extend([f"Problemi strutturali del tentativo {index}:", ""])
            block(attempt["issues"], "json")
    lines.extend(["## Dopo il modello — runner e verifica indipendente", "",
                  "Questi dati non sono stati restituiti al modello.", ""])
    if record.get("state") == "completed":
        lines.extend([f"Simulazione avanzata di {config['step_seconds']} secondi.", "",
                      "Registro dei comandi dopo l'avanzamento:", ""])
        block(record.get("actions", []), "json")
        before = task.get("ground_truth_before", {})
        after = record.get("ground_truth_after", {})
        inputs = [key for key in ("oveTSet_activate", "oveTSet_u") if key in before and key in after]
        if inputs:
            lines.extend(["Input BOPTEST (setpoint in kelvin):", "",
                          "| Input | Prima | Dopo |", "|---|---|---|"])
            for key in inputs:
                lines.append(f"| `{key}` | {before[key][-1]} | {after[key][-1]} |")
            lines.append("")
        lines.extend(["Risposte attese:", ""])
        block(task["expected"], "json")
        lines.extend([f"Tolleranza: `{task['tolerance']}`.", "",
                      "Valori dei comandi attesi (°C):", ""])
        block(task["action_values"], "json")
        lines.extend(["| Controllo | Esito |", "|---|---|"])
        checks = record.get("checks", {})
        for label, key in (
            ("Struttura JSON valida", "format_valid"),
            ("Valori e chiavi della risposta corretti", "answer_values_correct"),
            ("Comandi corretti", "actions_correct"),
            ("Effetto sugli input corretto", "effect_correct"),
            ("Tracciabilità strutturale", "traceability_valid"),
            ("Task superato", "strict_task_pass"),
        ):
            value = checks.get(key)
            lines.append(f"| {label} | "
                         f"{'Sì' if value is True else 'No' if value is False else 'Non valutabile / non applicabile'} |")
        lines.extend(["", "Nei task senza azioni, comandi/input corretti significano assenza "
                      "di comandi indesiderati e input invariati. Non provano la correttezza delle letture.", ""])
    else:
        lines.extend(["**Prova non completata: nessun esito finale attribuito.**", ""])
    if record.get("infrastructure_error"):
        lines.extend(["**Errore d'infrastruttura: risultato non valido come pass.**", ""])
        block(record["infrastructure_error"])
    temporary = directory / "trace.md.tmp"
    temporary.write_text("\n".join(lines) + "\n")
    temporary.replace(directory / "trace.md")
