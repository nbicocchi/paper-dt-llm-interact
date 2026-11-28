"""A single conservative resource budget across planning and all subtasks."""
import copy
import time


class Budget:
    def __init__(self, config, max_output_tokens):
        self.deadline = time.monotonic() + config["task_timeout_seconds"]
        self.max_turns = config["max_model_turns"]
        self.max_tools = config["max_tool_calls"]
        self.max_output_tokens = max_output_tokens
        self.turns = self.tools = self.output_tokens = 0
        self.unmetered_requests = 0

    def model_config(self, config):
        if (self.turns >= self.max_turns or self.output_tokens >= self.max_output_tokens
                or time.monotonic() >= self.deadline):
            raise RuntimeError("Aggregate model/time/output-token budget exhausted")
        result = copy.deepcopy(config)
        reserved = min(config["generation"]["num_predict"],
                       self.max_output_tokens - self.output_tokens)
        result["generation"]["num_predict"] = reserved
        self.turns += 1
        # Reserve even if the transport fails or usage is missing.
        self.output_tokens += reserved
        return result, reserved

    def settle(self, response, reserved):
        used = (response.get("usage") or {}).get("completion_tokens", response.get("eval_count"))
        if type(used) is int and 0 <= used <= reserved:
            self.output_tokens -= reserved - used
        else:
            self.unmetered_requests += 1

    def tool_call(self):
        if self.tools >= self.max_tools or time.monotonic() >= self.deadline:
            raise RuntimeError("Aggregate tool/time budget exhausted")
        self.tools += 1

    def snapshot(self):
        return {"model_turns": self.turns, "max_model_turns": self.max_turns,
                "tool_calls": self.tools, "max_tool_calls": self.max_tools,
                "output_tokens_charged": self.output_tokens,
                "max_output_tokens": self.max_output_tokens,
                "requests_without_valid_usage": self.unmetered_requests,
                "token_policy": "Reported completion tokens; full reservation when usage is unavailable."}
