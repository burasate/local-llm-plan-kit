# Installation guide for agents

You are an agent running in OpenCode. The user asked you to install, update or remove this kit.
Follow the steps in order. Talk to the user in their language. Run every command from the root of this repo.

## Rules

- Ask the user which model to use. Never choose for them: OpenCode does not say which models are local, and the
  contents of their work are sent to the model they pick.
- Do not open, print or copy `opencode.json`, `opencode.jsonc` or any API key.
- Do not edit `opencode.json(c)` unless the user agrees to that exact change.
- Do not copy files by hand. Use only `install.py`, which makes backups and undoes a failed install.
- Install only for OpenCode 2. Other tools are not supported.

`python` below means Python 3.10 or newer. Use `python3` if that is its name on this computer.
Every command prints one JSON object. `"ok": false` means nothing was changed, and `error` says why.

## Install

1. Look at the current state:
   ```text
   python install.py --status --json
   ```
   If `installed` is true, go to **Update**.
2. List the models:
   ```text
   python install.py --list-models --json
   ```
3. Show the list and ask one question: "Which of these is your small local model?"
   If the user already named a model that is in the list, do not ask.
   If the list has no local model, stop. Tell the user to connect one first: https://opencode.ai/docs/providers
4. Preview, then install:
   ```text
   python install.py --model PROVIDER/MODEL --dry-run --json
   python install.py --model PROVIDER/MODEL --json
   ```
   Existing files listed under `update` are backed up first. Mention them to the user in the report.
5. Run the command in the `doctor` field of the result. It is a list of words: program, then arguments.
   Every line must start with `PASS`.
6. Report: version, model, backup folder if there is one, and how to start:
   "Stay in Build. `/llm-manager <job>` plans and locks, then `/llm-worker` lets the small model do it."
   Both start only when the user calls them. The default help level is `agentic` (35:55:10). `/llm-setting` changes it.

## Update

Run `python install.py --json`. It keeps the model and all settings. Then run `doctor` as in step 5.
Coming from 0.4.0 or older: tell the user that new plans now let the small model decide more (level `agentic`), and that
`/llm-setting` with "use level auto" brings the old behaviour back. Sealed plans keep working as they are.
To change the model, use `--model` as in step 4.

## Uninstall

1. `python install.py --uninstall --dry-run --json`
2. `python install.py --uninstall --json`
3. Tell the user what is in `left`: statistics and backups stay. Use `--purge` only if the user asks to delete them.

Plans in the user's projects are never touched.

## If something fails

| Message | Do this |
|---|---|
| `opencode is not on PATH` | Ask the user to install OpenCode 2, or to open a new terminal |
| `is not in 'opencode models'` | Go back to step 2. Copy the name exactly |
| `a plan is running now` | Wait. Do not end the process |
| `Everything was put back` | Read the path in the message, tell the user, do not delete it yourself |
| `FAIL agents` | Run `python install.py --json` again. If a project file overrides the agent, show it to the user |
| `FAIL model` | The provider is missing or its name changed. Go back to step 2 |
| `FAIL answer` with a variant error | The part after `#` does not exist. Install again without it |
| `FAIL answer` with a timeout | The model server is slow or off. The installation itself is fine |

If `doctor` still fails after one repair, run the uninstall and report the exact message.

## Optional: less thinking, faster answers

Offer this only if the user says the model is slow. It needs their permission, because it edits `opencode.json(c)`.
Add a variant to their model, then install with `--model "PROVIDER/MODEL#low"`:

```jsonc
"variants": [{ "id": "low", "settings": { "reasoningEffort": "low" } }]
```
