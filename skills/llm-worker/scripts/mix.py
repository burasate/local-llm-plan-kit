"""How much the small model decides by itself. Pure functions, standard library only.

A level sets the target share of three tiers, written RUN:GUIDE:SOLVE in percent:
  run     the model runs something finished and reads the result
  guide   the model decides values or details from hints
  solve   the model picks the method itself
"""
import re

TIERS = ("run", "guide", "solve")
STYLE_TIER = {"script": "run", "params": "guide", "skeleton": "guide", "steps": "guide", "solve": "solve"}
LEVELS = {"auto": (80, 20, 0), "agentic": (35, 55, 10), "subagent": (10, 30, 60)}
DEFAULT_LEVEL = "agentic"
ADVISORY_LEVELS = ("subagent",)  # the workflow is not enforced, so neither is the share
MIN_TASKS = 5  # one task is more than 20% of a smaller plan, so a share means nothing there
TOLERANCE = 1.0  # tasks per tier
RATIO = re.compile(r"(\d{1,3}):(\d{1,3}):(\d{1,3})")
HEADER = re.compile(r"^\*\*(?:LEVEL|ระดับ):\*\*[ \t]*([^\n]*?)[ \t]*$", re.M)
HEADER_VALUE = re.compile(r"(\S+)(?:\s+(\d{1,3}:\d{1,3}:\d{1,3}))?(?:\s+(?:—|–|-)\s*(.+))?")

# What the model reads at the top of its task. Plans without a LEVEL line do not get it.
ROLES = {
    "script": "Run the prepared files exactly as written. Do not edit them. Read the result and report it.",
    "params": ("You decide the values. First look at the data, then fill in the parameter file inside the given "
               "ranges, run, compare the result with the goal, and adjust. Never edit the logic that reads them."),
    "skeleton": "The frame is given. You decide how to fill the TODO parts. Leave the rest as it is.",
    "steps": "Keep the order of the steps. You decide the details that the steps leave open.",
    "solve": ("You choose the method. First inspect the real data, pick one of the options (or a better one), say "
              "why in one sentence, then do it. Stay inside the limits. The check judges only the result."),
}


def format_ratio(target):
    return ":".join(str(int(part)) for part in target)


def parse_ratio(text):
    """'35:55:10' -> (35, 55, 10). ValueError when it is not three percentages that add up to 100."""
    found = RATIO.fullmatch(str(text).strip())
    if not found:
        raise ValueError(f"{text!r} is not RUN:GUIDE:SOLVE, for example 35:55:10")
    target = tuple(int(part) for part in found.groups())
    if sum(target) != 100:
        raise ValueError(f"{text} adds up to {sum(target)}, not 100")
    return target


def resolve(entry):
    """Turn one {'level', 'target'} setting into (level, target). Missing parts use the defaults."""
    entry = entry if isinstance(entry, dict) else {}
    level = entry.get("level") or DEFAULT_LEVEL
    if level not in LEVELS:
        raise ValueError(f"level {level!r} must be one of {', '.join(LEVELS)}")
    return level, parse_ratio(entry["target"]) if entry.get("target") else LEVELS[level]


def parse_header(state):
    """Read the LEVEL line of STATE.md. None when there is none, ValueError when it is wrong.

    Examples:  **LEVEL:** agentic          **LEVEL:** agentic 50:40:10 — the user asked for it
    """
    lines = HEADER.findall(state)
    if not lines:
        return None
    if len(lines) > 1:
        raise ValueError("more than one LEVEL line")
    found = HEADER_VALUE.fullmatch(lines[0])
    if not found:
        raise ValueError(f"cannot read the LEVEL line {lines[0]!r}")
    level, target = resolve({"level": found.group(1), "target": found.group(2)})
    return {"level": level, "target": target, "reason": (found.group(3) or "").strip()}


def format_header(level, target, reason=""):
    ratio = "" if tuple(target) == LEVELS[level] else f" {format_ratio(target)}"
    return f"**LEVEL:** {level}{ratio}" + (f" — {' '.join(reason.split())}" if reason.strip() else "")


def write_header(state, line):
    """Replace the LEVEL line, or add one under the title. `state` uses \\n line endings."""
    if HEADER.search(state):
        return HEADER.sub(lambda _: line, state, count=1)
    mode = re.search(r"^\*\*(?:MODE|โหมด):\*\*[^\n]*$", state, re.M) or re.search(r"^# [^\n]*$", state, re.M)
    if not mode:
        raise ValueError("STATE.md has no title line")
    gap = "\n" if mode.group(0).startswith("**") else "\n\n"
    return state[:mode.end()] + gap + line + state[mode.end():]


def tier(style):
    return STYLE_TIER.get(style, "guide")


def count(styles):
    """Tasks per tier, in the order of TIERS."""
    tiers = [tier(style) for style in styles]
    return tuple(tiers.count(name) for name in TIERS)


def gaps(counts, target):
    """Tasks above (+) or below (-) the target in each tier."""
    total = sum(counts)
    return tuple(have - total * want / 100 for have, want in zip(counts, target))


def fits(counts, target):
    return all(abs(gap) <= TOLERANCE + 1e-9 for gap in gaps(counts, target))


def percent(counts):
    total = sum(counts) or 1
    return tuple(round(100 * have / total) for have in counts)


def describe(counts, target):
    """Three lines that compare the plan with its target."""
    total = sum(counts)
    return [f"  {name:<6} {have:>3} of {total:<3} {share:>3}%   target {want:>3}%   {gap:+.1f} tasks"
            for name, have, share, want, gap in zip(TIERS, counts, percent(counts), target, gaps(counts, target))]
