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
Execute each task exactly as written.

- Do the numbered steps in order. Do not add, skip, or change steps.
- Use the exact paths, commands, and values from the task.
- If a command fails, read the error and follow the task's fallback list.
- If the task does not say what to do, stop and report it. Do not guess.
- Do not edit STATE.md, CONTEXT.md, or steps/. A script records progress.
- Do not ask questions. Report only what really happened.
