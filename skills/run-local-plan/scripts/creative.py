"""Creative tasks: the planner fixes the direction, the model brings ideas, code decides.

The direction is steps/<task>.creative.json. See creative.example.json in plan-for-local.
"""
import json
import re

IDEA_LIMIT = 400  # characters


def text_list(value):
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def problems(data):
    """Return every mistake in a direction file."""
    if not isinstance(data, dict):
        return ["must be a JSON object"]
    out = []
    if not isinstance(data.get("brief"), str) or not data["brief"].strip():
        out.append("'brief' must be text")
    for key in ("locked", "banned"):
        if not text_list(data.get(key, [])):
            out.append(f"'{key}' must be a list of text")
    options = data.get("options")
    if not isinstance(options, dict) or not options or "idea" in options or not all(
            isinstance(values, dict) and values and all(isinstance(p, (int, float)) for p in values.values())
            for values in options.values()):
        return out + ["'options' must look like {\"layout\": {\"diagonal\": 2, \"centered\": 1}}"]
    rules = data.get("rules", [])
    if not isinstance(rules, list):
        return out + ["'rules' must be a list"]
    for number, rule in enumerate(rules, 1):
        when = rule.get("if") if isinstance(rule, dict) else None
        if not isinstance(when, dict) or not when or not isinstance(rule.get("then"), str):
            out.append(f"rule {number}: needs 'if' (object) and 'then' (text)")
        elif any(value not in options.get(key, {}) for key, value in when.items()):
            out.append(f"rule {number}: 'if' uses a value that is not in options")
    if not isinstance(data.get("refine", ""), str):
        out.append("'refine' must be text")
    if not out:
        for pattern in data.get("banned", []):
            try:
                re.compile(pattern)
            except re.error as exc:
                out.append(f"banned pattern {pattern!r}: {exc}")
    if not out:
        reason = reject(data, data.get("default"))
        if reason:
            out.append(f"'default' idea: {reason}")
    return out


def reject(data, idea):
    """Return why an idea is not allowed, or an empty string."""
    if not isinstance(idea, dict) or not isinstance(idea.get("idea"), str) or not idea["idea"].strip():
        return "no idea text"
    if len(idea["idea"]) > IDEA_LIMIT:
        return "too long"
    for key, values in data["options"].items():
        if idea.get(key) not in values:
            return f"{key} is not one of {list(values)}"
    for pattern in data.get("banned", []):
        if re.search(pattern, idea["idea"], re.I):
            return f"banned: {pattern}"
    return ""


def idea_sheet(data, count, note=""):
    lines = ["# BRIEF", data["brief"], ""]
    if data.get("locked"):
        lines += ["Fixed, do not change:", *[f"- {item}" for item in data["locked"]], ""]
    if data.get("banned"):
        lines += ["Do not use or mention:", *[f"- {item}" for item in data["banned"]], ""]
    if note:
        lines += ["The user rejected the last version:", note, ""]
    lines.append("Choose one value for each key:")
    lines += [f"- {key}: {json.dumps(list(values), ensure_ascii=False)}"
              for key, values in data["options"].items()]
    shape = {"idea": "one or two sentences", **{key: "value" for key in data["options"]}}
    lines += ["", f"Give {count} clearly different ideas, best first. Reply with this JSON only:",
              json.dumps({"ideas": [shape]}, ensure_ascii=False)]
    return "\n".join(lines) + "\n"


def choose(data, reply):
    """Return (idea, notes). Points decide, the model's own order breaks a tie."""
    ideas = reply.get("ideas")
    notes, good = [], []
    for idea in ideas if isinstance(ideas, list) else []:
        reason = reject(data, idea)
        if reason:
            notes.append(f"dropped: {reason}")
        else:
            good.append(idea)
    if not good:
        return data["default"], [*notes, "no usable idea, using the planner's default"]
    return max(good, key=lambda idea: sum(v[idea[k]] for k, v in data["options"].items())), notes


def brief_for_work(data, idea):
    """Only the rules that apply to the chosen idea reach the model."""
    values = {key: idea[key] for key in data["options"]}
    lines = ["## Chosen idea (final, do not replace it)", idea["idea"],
             *[f"- {key}: {value}" for key, value in values.items()],
             *[f"- {item}" for item in data.get("locked", [])],
             *[f"- {rule['then']}" for rule in data.get("rules", [])
               if all(values.get(key) == value for key, value in rule["if"].items())]]
    return "\n".join(lines) + "\n"


def diagram(data):
    """The same decisions as a Mermaid chart, for people."""
    def label(text):
        return '"' + str(text).replace('"', "'").replace("\n", " ")[:80] + '"'
    lines = ["flowchart TD", f"  B[{label(data['brief'])}] --> I[Ideas from the model]",
             "  I --> X{Breaks a fixed rule?}", "  X -- yes --> D[Drop it]",
             f"  D -- none left --> F[{label(data['default']['idea'])}]", "  X -- no --> S{Most points}"]
    for number, (key, values) in enumerate(data["options"].items()):
        points = ", ".join(f"{name}={score}" for name, score in values.items())
        lines.append(f"  S --- O{number}[{label(f'{key}: {points}')}]")
    lines += ["  S --> W[Make it]", "  F --> W"]
    for number, rule in enumerate(data.get("rules", [])):
        when = " and ".join(f"{key}={value}" for key, value in rule["if"].items())
        lines.append(f"  W -- {label(when)} --> R{number}[{label(rule['then'])}]")
    lines += ["  W --> C{Check passes?}", "  C -- yes --> P[Person reviews]", "  C -- no --> W"]
    return "\n".join(lines)
