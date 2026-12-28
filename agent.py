"""A small tool-calling agent for any OpenAI-compatible endpoint (OpenRouter, Ollama, vLLM...).

Reuse it for other low-stakes jobs: give it a prompt, some tools and a check function.
The agent only finishes when its answer passes your check, and it stops at a step or dollar cap.

Environment: LLM_API_KEY (or OPENROUTER_API_KEY), LLM_BASE_URL (default: OpenRouter)
"""
import json, os, time, urllib.error, urllib.request

BASE = (os.environ.get("LLM_BASE_URL") or "https://openrouter.ai/api/v1").rstrip("/")
KEY = os.environ.get("LLM_API_KEY") or os.environ.get("OPENROUTER_API_KEY") or ""


class AgentError(Exception):
    pass


def _call(payload):
    req = urllib.request.Request(
        BASE + "/chat/completions", json.dumps(payload).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                out = json.load(r)
            if out.get("choices"):
                return out
            err = str(out.get("error", "empty reply"))[:300]
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}: {e.read()[:300].decode(errors='replace')}"
            if e.code in (400, 401, 402, 403, 404):
                break  # retrying will not help
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            err = str(e)
        time.sleep(5 * (attempt + 1))
    raise AgentError(err)


def run(models, system, task, tools, answer_schema, check, facts="", max_steps=14, max_usd=0.10, effort="low"):
    """tools: {name: (function, description, json_schema)}.
    check(answer, seen_text) -> list of problems; an empty list accepts the answer.
    seen_text is `facts` plus every tool result, so check() can spot invented numbers.
    Returns (answer, stats). Raises AgentError if no answer passes in time."""
    specs = [{"type": "function", "function": {"name": n, "description": d, "parameters": p}}
             for n, (_, d, p) in tools.items()]
    specs.append({"type": "function", "function": {
        "name": "submit", "description": "Hand in the finished answer.", "parameters": answer_schema}})
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    seen = facts                     # every fact the model was given; check() compares against it
    stats = {"usd": 0.0, "tokens": 0, "steps": 0, "rejected": 0, "model": models[0]}
    for step in range(max_steps):
        if stats["usd"] >= max_usd:
            raise AgentError(f"stopped at the ${max_usd} cap")
        payload = {"model": models[0], "messages": msgs, "tools": specs, "max_tokens": 6000}
        if "openrouter.ai" in BASE:
            payload |= {"models": models, "reasoning": {"effort": effort}}
        out = _call(payload)
        use = out.get("usage") or {}
        stats["usd"] += use.get("cost") or 0
        stats["tokens"] += use.get("total_tokens") or 0
        stats["steps"] = step + 1
        stats["model"] = out.get("model") or models[0]
        msg = out["choices"][0]["message"]
        msgs.append({k: v for k, v in msg.items()
                     if k in ("role", "content", "tool_calls", "reasoning_details") and v is not None})
        calls = msg.get("tool_calls") or []
        if not calls:
            msgs.append({"role": "user", "content": "Use a tool, or call submit with the finished answer."})
            continue
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
                if name == "submit":
                    problems = check(args, seen)
                    if not problems:
                        return args, stats
                    stats["rejected"] += 1
                    result = "REJECTED. Fix these and submit again:\n- " + "\n- ".join(problems)
                else:
                    result = json.dumps(tools[name][0](**args), ensure_ascii=False)
                    seen += "\n" + result
            except Exception as e:  # tell the model, so it can correct itself
                result = f"ERROR: {type(e).__name__}: {e}"
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": result})
    raise AgentError(f"no accepted answer in {max_steps} steps ({stats['rejected']} rejected)")
