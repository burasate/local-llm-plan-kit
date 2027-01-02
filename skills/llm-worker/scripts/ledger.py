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

PUBLIC = ("v", "plan", "run", "task", "kind", "style", "model", "manager_model", "mode", "attempt", "stage",
          "start", "end", "sec", "work_sec", "wait_sec", "model_sec", "check_sec", "probe_sec", "verify_sec",
          "task_count", "probes_reused", "probes_recorded", "exam_rounds",
          "in", "out", "result", "error_type", "error_id", "estimate", "timing_ok", "bench", "level")
NON_WORKER_MODES = ("bench", "plan_prep")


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


def read(folder, include_prep=False):
    path = Path(folder) / "ledger.jsonl"
    rows = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a line cut by a crash
            if isinstance(row, dict) and row.get("run"):
                if not include_prep and row.get("mode") == "plan_prep":
                    continue
                rows.append(row)
    return rows


def prep_runs(rows):
    return [row for row in rows if row.get("mode") == "plan_prep"]


def task_runs(rows):
    """Join the attempts of one task into one result. Bench and manager-prep rows are left out."""
    groups = {}
    for row in rows:
        if row.get("mode") not in NON_WORKER_MODES:
            groups.setdefault((row.get("plan"), row["run"], row.get("task")), []).append(row)
    runs = []
    for group in groups.values():
        first, last = group[0], group[-1]
        runs.append({
            **{key: last.get(key) for key in ("task", "kind", "style", "model", "manager_model", "mode", "estimate")},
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
    preps = prep_runs(rows)
    if not runs and not preps:
        return "no finished attempts yet"
    lines = []
    if preps:
        if per_task:
            lines.append("manager preparation: model, stage, active work (probe / verify), wait, tasks, KB reused, in/out tokens")
            for p in preps:
                mgr = p.get("manager_model") or "unknown"
                stg = p.get("stage") or "initial"
                lines.append(
                    f"  {mgr} [{stg}]  work {p.get('work_sec', 0):.0f}s "
                    f"(probe {p.get('probe_sec', 0):.0f}s, verify {p.get('verify_sec', 0):.0f}s)  "
                    f"wait {p.get('wait_sec', 0):.0f}s  total {p.get('sec', 0):.0f}s  "
                    f"tasks {p.get('task_count', '-')}  reused {p.get('probes_reused', 0)}  "
                    f"tokens {p.get('in', 0)}/{p.get('out', 0)}"
                )
            if runs:
                prep_total = sum(p.get("work_sec", 0) for p in preps)
                worker_total = sum(r["work"] or 0 for r in runs)
                lines.append(f"  prep vs worker active time: {prep_total:.0f}s prep / {worker_total:.0f}s worker")
            lines.append("")
        else:
            lines.append("manager preparation by model: seals, median work sec (probe / verify), median in/out tokens")
            for (mgr, stg), group in by(preps, "manager_model", "stage"):
                lines.append(
                    f"  {mgr} [{stg}]: {len(group)}, "
                    f"{median(p.get('work_sec', 0) for p in group):.0f}s "
                    f"({median(p.get('probe_sec', 0) for p in group):.0f}s / "
                    f"{median(p.get('verify_sec', 0) for p in group):.0f}s), "
                    f"{median(p.get('in', 0) for p in group):.0f}/{median(p.get('out', 0) for p in group):.0f}"
                )
            lines.append("")
    if runs:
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
    return "\n".join(lines).rstrip()


def lessons(rows, minimum):
    """Turn numbers into advice. Nothing is said with fewer than `minimum` runs."""
    out = []
    preps = [
        row for row in prep_runs(rows)
        if row.get("manager_model") and row.get("manager_model") != "unknown" and row.get("stage", "initial") == "initial"
    ]
    for (mgr,), group in by(preps, "manager_model"):
        if len(group) < minimum:
            continue
        med_work = median(p.get("work_sec", 0) for p in group)
        med_probe = median(p.get("probe_sec", 0) for p in group)
        med_verify = median(p.get("verify_sec", 0) for p in group)
        per_task = [p["work_sec"] / p["task_count"] for p in group if p.get("task_count")]
        per_task_txt = f", {median(per_task):.0f}s/task" if per_task else ""
        out.append(
            f"- Manager {mgr}: median prep {med_work:.0f}s{per_task_txt} "
            f"(probe {med_probe:.0f}s, verify {med_verify:.0f}s, n={len(group)})."
        )
    runs = task_runs(rows)
    attributed = [r for r in runs if r.get("manager_model") and r.get("manager_model") not in ("-", "unknown")]
    for (mgr, worker), group in by(attributed, "manager_model", "model"):
        if len(group) < minimum:
            continue
        first = sum(r["first_pass"] for r in group)
        timed = [r["work"] for r in group if r["work"] is not None and r["timing_ok"] and r["result"] == "pass"]
        med_sec = f", median worker {median(timed):.0f}s" if timed else ""
        out.append(
            f"- Hand-off {mgr} -> {worker}: passed first time {first}/{len(group)} "
            f"({100 * first / len(group):.0f}%){med_sec}."
        )
    for (kind, model), group in by(runs, "kind", "model"):
        if len(group) < minimum:
            continue
        first = sum(run["first_pass"] for run in group)
        if first < len(group):
            out.append(f"- {kind} on {model}: passed first time {first}/{len(group)}. "
                       "Add a hint, narrow the range or split the task before you hand over finished code.")
        timed = [run for run in group if run["work"] is not None and run["timing_ok"] and run["result"] == "pass"]
        if len(timed) >= minimum:
            out.append(f"- {kind} on {model}: estimate {median(r['work'] for r in timed):.0f}s per task "
                       f"(median of {len(timed)}).")
        ratios = [run["work"] / run["estimate"] for run in timed if run["estimate"]]
        if len(ratios) >= minimum and not 0.67 <= median(ratios) <= 1.5:
            out.append(f"- {kind} on {model}: real time was {median(ratios):.1f}x the estimate "
                       f"({len(ratios)} runs).")
    for (stage,), group in by([r for r in rows if r.get("attempt", 1) > 1 and r.get("mode") not in NON_WORKER_MODES], "stage"):
        if len(group) >= minimum:
            good = sum(row["result"] == "pass" for row in group)
            out.append(f"- Retry with '{stage}' help: worked {good}/{len(group)}.")
    # Recurring error types help decide what to put into playbook.json or preflight checks.
    failed_rows = [r for r in rows if r.get("result") != "pass" and r.get("error_type") and r.get("mode") not in NON_WORKER_MODES]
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


def choices(rows, limit=20):
    """The values that the model chose for each task, newest last, with the result and what the check measured."""
    groups, out = {}, []
    for row in rows:
        if isinstance(row.get("values"), dict) and row.get("mode") not in NON_WORKER_MODES:
            groups.setdefault(row.get("task") or "-", []).append(row)
    for task, group in sorted(groups.items()):
        good = sum(row.get("result") == "pass" for row in group)
        hidden = f", the last {limit} are shown" if len(group) > limit else ""
        out.append(f"- {task}: {len(group)} attempts, {good} passed{hidden}")
        for row in group[-limit:]:
            values = ", ".join(f"{name}={value!r}" for file in row["values"].values() if isinstance(file, dict)
                               for name, value in file.items())
            lines = [line.strip() for line in str(row.get("measured") or "").splitlines()]
            seen = next((line for line in lines if line and line not in ("stdout:", "stderr:")), "-")
            out.append(f"  {str(row.get('start', ''))[:16]} {row.get('result')}: {values or '-'} | check: {seen[:160]}")
    return out


def proposals(rows):
    """Failures that the model solved without a prepared fix: candidates for a playbook."""
    out = []
    worker_rows = [r for r in rows if r.get("mode") not in NON_WORKER_MODES]
    for previous, row in zip(worker_rows, worker_rows[1:]):
        if (row["run"] == previous["run"] and previous["result"] == "fail"
                and row["result"] == "pass" and row.get("stage") == "self"):
            out.append(f"- {row['task']}: error `{(previous.get('error') or '')[-200:]}`\n"
                       f"  model says (not verified): {(row.get('said') or '-')[-300:]}")
    return out
