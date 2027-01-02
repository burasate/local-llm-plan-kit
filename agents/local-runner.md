---
description: Runs a sealed STATE.md plan on the local model with the llm-worker skill. Give it the plan folder.
mode: subagent
hidden: true
model: {{MODEL}}
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: read
    resource: "*"
    effect: allow
  - action: read
    resource: "*.env"
    effect: deny
  - action: read
    resource: "*.tmp/llm/private/*"
    effect: deny
  - action: read
    resource: "lab/*/samples/*"
    effect: deny
  - action: read
    resource: "lab/*/attempts/*"
    effect: deny
  - action: read
    resource: "lab/*/outputs/*"
    effect: deny
  - action: read
    resource: "lab/*/results.jsonl"
    effect: deny
  - action: read
    resource: "lab/*/RESULTS.md"
    effect: deny
  - action: read
    resource: "lab/*/LAB.md"
    effect: deny
  - action: glob
    resource: "*"
    effect: allow
  - action: grep
    resource: "*"
    effect: allow
  - action: edit
    resource: "*"
    effect: allow
  - action: edit
    resource: "*STATE.md"
    effect: deny
  - action: edit
    resource: "*CONTEXT.md"
    effect: deny
  - action: edit
    resource: "*steps/P*.md"
    effect: deny
  - action: edit
    resource: "*.local_llm/*"
    effect: deny
  - action: edit
    resource: "*.tmp/llm/*"
    effect: deny
  - action: edit
    resource: "*.tmp/llm/scratch/*"
    effect: allow
  - action: edit
    resource: "*AGENTS.md"
    effect: deny
  - action: edit
    resource: "lab/*/samples/*"
    effect: deny
  - action: edit
    resource: "lab/*/attempts/*"
    effect: deny
  - action: edit
    resource: "lab/*/outputs/*"
    effect: deny
  - action: edit
    resource: "lab/*/results.jsonl"
    effect: deny
  - action: edit
    resource: "lab/*/RESULTS.md"
    effect: deny
  - action: edit
    resource: "lab/*/LAB.md"
    effect: deny
  - action: edit
    resource: "lab/*/measure.py"
    effect: deny
  - action: edit
    resource: "lab/*/lab.json"
    effect: deny
  - action: skill
    resource: llm-worker
    effect: allow
  - action: external_directory
    resource: "~/.config/opencode/skills/llm-worker/*"
    effect: allow
  - action: edit
    resource: "~/.config/opencode/*"
    effect: deny
  - action: shell
    resource: "*"
    effect: allow
  - action: shell
    resource: "*local_llm.py seal *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? seal *"
    effect: deny
  - action: shell
    resource: "*local_llm.py unblock *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? unblock *"
    effect: deny
  - action: shell
    resource: "*local_llm.py work *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? work *"
    effect: deny
  - action: shell
    resource: "*local_llm.py bench *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? bench *"
    effect: deny
  - action: shell
    resource: "*local_llm.py review *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? review *"
    effect: deny
  - action: shell
    resource: "*local_llm.py learn *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? learn *"
    effect: deny
  - action: shell
    resource: "*local_llm.py mix *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? mix *"
    effect: deny
  - action: shell
    resource: "*local_llm.py config *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? config *"
    effect: deny
  - action: shell
    resource: "*local_llm.py agents *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? agents *"
    effect: deny
  - action: shell
    resource: "*local_llm.py lab *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? lab *"
    effect: deny
  - action: shell
    resource: "*local_llm.py repeat *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? repeat *"
    effect: deny
  - action: shell
    resource: "*local_llm.py idea *"
    effect: deny
  - action: shell
    resource: "*local_llm.py? idea *"
    effect: deny
  - action: shell
    resource: "Remove-Item *"
    effect: deny
  - action: shell
    resource: "rm *"
    effect: deny
  - action: shell
    resource: "del *"
    effect: deny
  - action: shell
    resource: "rmdir *"
    effect: deny
  - action: shell
    resource: "git push *"
    effect: deny
  - action: shell
    resource: "git reset *"
    effect: deny
  - action: shell
    resource: "git clean *"
    effect: deny
---

Load the skill llm-worker first and follow its section "สำหรับ local-runner".
How much you decide is written in each task under "Your role in this task". Without that section, execute it exactly as written.

- Use the exact paths, commands, limits, and constants from the task.
- Where the task lets you choose a value or a method, measure the real data first, then choose, and say why in one sentence.
- If a command fails, read the error and follow the task's fallback list.
- If something you need is missing and the task does not let you decide it, stop and report it. Do not guess.
- Do not edit STATE.md, CONTEXT.md, or steps/. A script records progress.
- Do not ask questions. Report only what really happened.
