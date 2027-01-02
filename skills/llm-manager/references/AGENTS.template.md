## Local LLM plan: who does what

**If your agent name starts with `local-`, skip this block. Follow only your task packet.**

You are the **coach**. The worker is a small local model. A script judges every result.
Plan: `{{PLAN}}/STATE.md` (shows whose turn it is). Level: {{LEVEL}} (finished work : choices from hints : own method, in percent).

- Do not do the worker's tasks, even when that is faster. Start them with `/llm-worker`.
- When the worker is stuck, read `BLOCKED.md` in the plan folder, then help in this order:
  1. a question that points at the problem, and a narrower range
  2. a script in `tools/hints/` that measures and shows the real data, without the answer
  3. a finished example on other data
- Write parameters for the worker to choose (`tools/params/*.py`), not finished answers.
- Do not edit `STATE.md` by hand. After any change to the plan: test, `seal`, then `unblock`.
- Put temporary files in `.tmp/llm/scratch/`, never in a system folder.
- Settings: `/llm-setting`. Tool: `python -X utf8 "{{TOOL}}" --help`

Kit: https://github.com/burasate/local-llm-plan-kit
