---
description: What the local LLM kit is and how to use it
---

Explain the kit using only the text between the lines. Answer in the user's language, keep the commands exactly as written,
and keep it short. Do not run tools, plan, or start any work. If there is a question at the end, answer that question first.
If the text does not contain the answer, say so.

---

**What it is:** a large model plans, your small local model does the work, and a script checks every task.

| Command | What it does |
|---|---|
| `/llm-manager <job>` | The large model splits the job into tasks, examines the small model on the plan, locks the plan, then stops |
| `/llm-worker [plan folder]` | The small model carries out the locked plan, a script checks each task, then you get a report |
| `/llm-help [question]` | This help |

**How to use it**

1. Open your project in Build mode and choose a large model such as Claude, GPT or Gemini.
2. `/llm-manager Merge the CSV files in data/ into out/report.csv. Done when no shot appears twice. Do not change data/.`
3. `/llm-worker`

Say three things in the job: what to do, what counts as done, and what must not be touched.

**Options for `/llm-manager`**

- `แล้วรันเลย: <job>` or `and run it: <job>`: plan and carry out in one go.
- `เต็ม: <job>` or `full: <job>`: the full exam with several rounds, for important work. The default is one quick round.

**Good to know**

- Nothing starts by itself. Without these commands the session works as usual.
- Good first jobs have a result that a command can check: converting data, renaming files, short scripts.
- The small model runs real commands on this computer. Back up or commit the project first.
- If a task keeps failing, the reason is in `BLOCKED.md` in the plan folder.
- To change the model, update or uninstall, use `install.py` in the kit's repo, or ask an agent to follow `AGENT_INSTALL.md`.

---

Question (may be empty): $ARGUMENTS
