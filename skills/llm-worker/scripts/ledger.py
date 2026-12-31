"""Learning ledger: measured times and results of every attempt. Standard library only.

Two files get one line per attempt:
  <plan>/.local_llm/ledger.jsonl   everything, including error text and what the model said
  <ledger_dir>/ledger.jsonl        numbers and categories only (PUBLIC), shared by all plans
"""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from statistics import median

PUBLIC = ("v", "plan", "run", "task", "kind", "style", "model", "mode", "attempt", "stage",
          "start", "end", "sec", "work_sec", "wait_sec", "model_sec", "check_sec", "in", "out", "result", "error_type",
          "error_id", "estimate", "timing_ok", "bench")


def shared_dir(config):
    return Path(config.get("ledger_dir", "~/.local/share/local_llm")).expanduser()


def plan_id(folder):
    """A stable id that does not reveal the project name."""
    return hashlib.sha256(str(Path(folder).resolve()).casefold().encode("utf-8")).hexdigest()[:12]


def stamp(seconds):
    return datetime.fromtimestamp(seconds).astimezone().isoformat(timespec="seconds")


def append(config, meta, entry):
    """A ledger problem must not stop the work, so it is only reported."""
    shared = {key: entry[key] for key in PUBLIC if key in entry}
    for folder, data in ((meta, entry), (shared_dir(config), shared)):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "ledger.jsonl", "a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps(data, ensure_ascii=False) + "\n")
        except OSError as exc:
            print(f"WARN ledger not written: {exc}", file=sys.stderr)


def read(folder):
    path = folder / "ledger.jsonl"
    rows = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a line cut by a crash
            if isinstance(row, dict) and row.get("run"):
                rows.append(row)
    return rows


def task_runs(rows):
    """Join the attempts of one task into one result. Bench rows are left out."""
    groups = {}
    for row in rows:
        if row.get("mode") != "bench":
            groups.setdefault((row.get("plan"), row["run"], row.get("task")), []).append(row)
    runs = []
    for group in groups.values():
        first, last = group[0], group[-1]
        runs.append({
            **{key: last.get(key) for key in ("task", "kind", "style", "model", "mode", "estimate")},
            "start": first["start"], "end": last["end"], "attempts": last["attempt"],
            "sec": sum(row["sec"] for row in group),
            # Rows from before check-in timing have no work_sec and cannot be compared.
            "work": sum(row["work_sec"] for row in group) if all("work_sec" in row for row in group) else None,
            "wait": sum(row.get("wait_sec", 0) for row in group), "result": last["result"],
            "first_pass": last["attempt"] == 1 and last["result"] == "pass",
            "timing_ok": first["attempt"] == 1 and all(row.get("timing_ok", True) for row in group),
            "out": sum(row.get("out") or 0 for row in group),
            "in": max(row.get("in") or 0 for row in group)})
    return runs


def by(items, *keys):
    groups = {}
    for item in items:
        groups.setdefault(tuple(item.get(key) or "-" for key in keys), []).append(item)
    return sorted(groups.items())


def report(rows, per_task):
    runs = task_runs(rows)
    lines = []
    if per_task:
        lines.append("task   check-in             check-out   work   wait  total    est  tries  result")
        for run in runs:
            note = "" if run["timing_ok"] else "  (time not reliable: resumed)"
            lines.append(f"{run['task']:<6} {run['start'][:19]}  {run['end'][11:19]}  {run['work'] or 0:>6.0f} {run['wait']:>6.0f} {run['sec']:>6.0f}"
                         f" {run['estimate'] or '-':>6} {run['attempts']:>6}  {run['result']}{note}")
        lines.append("")
    lines.append("kind / style / model: runs, passed first time, median work sec, median in/out tokens")
    for (kind, style, model), group in by(runs, "kind", "style", "model"):
        timed = [run["work"] for run in group if run["work"] is not None and run["timing_ok"] and run["result"] == "pass"]
        first = sum(run["first_pass"] for run in group)
        lines.append(f"  {kind} / {style} / {model}: {len(group)}, {100 * first / len(group):.0f}%, "
                     f"{f'{median(timed):.0f}' if timed else '-'}, "
                     f"{median(run['in'] for run in group):.0f}/{median(run['out'] for run in group):.0f}")
    return "\n".join(lines) if runs else "no finished attempts yet"


def lessons(rows, minimum):
    """Turn numbers into advice. Nothing is said with fewer than `minimum` runs."""
    out = []
    runs = task_runs(rows)
    for (kind, model), group in by(runs, "kind", "model"):
        if len(group) < minimum:
            continue
        first = sum(run["first_pass"] for run in group)
        if first < len(group):
            out.append(f"- {kind} on {model}: passed first time {first}/{len(group)}. "
                       "Give more of the code, or split the task.")
        timed = [run for run in group if run["work"] is not None and run["timing_ok"] and run["result"] == "pass"]
        if len(timed) >= minimum:
            out.append(f"- {kind} on {model}: estimate {median(r['work'] for r in timed):.0f}s per task "
                       f"(median of {len(timed)}).")
        ratios = [run["work"] / run["estimate"] for run in timed if run["estimate"]]
        if len(ratios) >= minimum and not 0.67 <= median(ratios) <= 1.5:
            out.append(f"- {kind} on {model}: real time was {median(ratios):.1f}x the estimate "
                       f"({len(ratios)} runs).")
    for (stage,), group in by([r for r in rows if r.get("attempt", 1) > 1 and r.get("mode") != "bench"], "stage"):
        if len(group) >= minimum:
            good = sum(row["result"] == "pass" for row in group)
            out.append(f"- Retry with '{stage}' help: worked {good}/{len(group)}.")
    # Recurring error types help decide what to put into playbook.json or preflight checks.
    failed_rows = [r for r in rows if r.get("result") != "pass" and r.get("error_type") and r.get("mode") != "bench"]
    for (err,), group in by(failed_rows, "error_type"):
        if len(group) >= minimum:
            out.append(f"- Recurring error '{err}': {len(group)} times. Add a playbook fix or preflight check.")
    # Compare real-world styles when at least two styles have enough runs for the same (kind, model).
    for (kind, model), group in by(runs, "kind", "model"):
        stats = []
        for (style,), items in by(group, "style"):
            if len(items) < minimum:
                continue
            rate = 100 * sum(r["first_pass"] for r in items) / len(items)
            timed = [r["work"] for r in items if r["work"] is not None and r["timing_ok"] and r["result"] == "pass"]
            sec = f"{median(timed):.0f}s" if timed else "-"
            stats.append(f"{style} ({rate:.0f}% 1st-pass, {sec}, n={len(items)})")
        if len(stats) > 1:
            out.append(f"- Style comparison for {kind} on {model}: {', '.join(stats)}.")
    benches = [row for row in rows if row.get("mode") == "bench" and "work_sec" in row]
    for (kind, model, _), group in by(benches, "kind", "model", "bench"):
        good = [(median(r["work_sec"] for r in items), style, len(items))
                for (style,), items in by(group, "style")
                if len(items) >= minimum and all(r["result"] == "pass" for r in items)]
        if len(good) > 1:
            text = ", ".join(f"{style} {sec:.0f}s" for sec, style, _ in sorted(good))
            out.append(f"- Bench {kind} on {model}, all passed, {min(n for *_, n in good)}+ runs each: {text}.")
        bad = [style for (style,), items in by(group, "style") if any(r["result"] != "pass" for r in items)]
        if bad:
            out.append(f"- Bench {kind} on {model}: failed at least once with {', '.join(bad)}.")
    return out


def proposals(rows):
    """Failures that the model solved without a prepared fix: candidates for a playbook."""
    out = []
    for previous, row in zip(rows, rows[1:]):
        if (row["run"] == previous["run"] and previous["result"] == "fail"
                and row["result"] == "pass" and row.get("stage") == "self"):
            out.append(f"- {row['task']}: error `{(previous.get('error') or '')[-200:]}`\n"
                       f"  model says (not verified): {(row.get('said') or '-')[-300:]}")
    return out
