# P{{n}} — {{Phase Name}}

Required beforehand: {{Files from previous phases}}
{{Knowledge needed, one bullet per line, max 5 lines}}

## P{{n}}.1 {{Verb + single action}}

Kind: {{setup, transform, code, check or creative}}
Style: {{script, params, skeleton, steps or solve}}
Estimate: {{seconds}}
Risk: {{write "irreversible" when it cannot be undone (needs Style: script), otherwise delete this line}}
Polish rounds: {{0, 1 or 2 (based on risk from learn)}}
session: fresh
May change: `{{path or glob}}`, `{{path}}`
on_fail_rewind: {{optional previous task ID for check tasks, e.g. P2.3}}

Preflight:
```text
{{Command that exits 0 when inputs and real state match the plan; include on every task with inputs to fail fast}}
```

Uses:
- Input files: {{path and fields read, plus the task that created them}}
- Pre-state required: {{e.g. 3 real lights exist in the Maya scene, not just a JSON file}}
- Prepared snippets / tools: {{path in tools/ and function(params), or none}}
- Verified API / flags: {{flags/signatures actually probed; do not let the small model guess}}
- Constants: {{name = value and source file}}

Do:
1. {{Single action with full path}}
2. {{Single action}}

Run:
```text
{{Full command}}
```

Check:
```text
{{Command that prints a value to compare}}
```

Expected: `{{value}}`

If it fails:
1. {{Symptom}}: {{Fix}}
2. {{Fallback}}

Double Check (after the small model claims the first pass succeeded):
- Check question: {{Specific question prepared in advance, e.g. "Do the 3 lights exist in the Maya scene, or only in JSON?"}}
- Detailed observation: {{Known pitfall or edge case to inspect closely}}
- If a fix is still needed: polish **one final time**, then re-run `Check:` to close the task.

<!--
The script runs the "Check" command from the project root (PowerShell on Windows, sh elsewhere), fail-fast per statement.
It passes when exit code is 0, declared non-helper deliverables in "May change" were freshly written/updated in this run, and "Expected" matches one of:
  `30721 517`     one line equals this exact string
  `500..520`      the last line is a number in this range
  `re:^OK \d+$`   matches this regular expression

Bad example:  "Test-Path out/clip.mp4" or trusting a model-written {"status": "PASS"} JSON
Good example: "python -X utf8 tools/verify_clip.py out/clip.mp4 --min-sec 8.0" Expected `OK`

Style: params   May change: `tools/params/p1_1.py` and the outputs, never the logic. "Do" says what to measure, not the value.
Style: solve    Replace "Do" and "Run" with:
                  Goal: {{result with a number}}
                  Limits: {{what must not happen}}
                  Options:
                  - {{way 1 and when it fits}}
                  - {{way 2 and when it fits}}
Both need 2 or more "hints" in playbook.json. See references/coaching.md.

The model never sees Kind, Style, Estimate, Risk, session, or the Preflight block; the script uses them.
May change: `*` matches nested paths, e.g. `out/*` includes out/a/b.txt. Unapproved extra files are quarantined before Check runs.

Long-running jobs: include both the background start command and a wait command that finishes within 2 minutes.
Code / Helpers:    import shared constants from tools/plan_constants.py and keep scene/node creation idempotent.
Check tasks:       Kind: check must write its own proof/report file (never put upstream deliverables in May change when using on_fail_rewind).
-->
