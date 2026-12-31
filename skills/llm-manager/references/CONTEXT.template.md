# CONTEXT — {{Job Name}}

> For the planner and reviewer. The executing model does not read this file; put anything it needs inside `steps/`.
> **[verified]** = checked against the real environment {{Date}} · **[untested]** = must pass a pilot task first

## 1. Goal
{{User prompt in 1–3 sentences}}
Deliverable: {{Files, format, numbers}}
Explicit user constraints: {{List}}

## 2. Machine and tools
| Item | Value or full path | Status |
|---|---|---|
| OS / shell | {{}} | [verified] |
| Free disk space | {{}} | [verified] |
| {{Tool}} | {{Path and version}} | {{}} |

## 3. Inputs
{{Location, count, size, actual format, unreadable/corrupt files and why}}

## 4. Pitfalls
1. **Do not {{…}}** because {{evidence found}}. Do {{alternative}} instead.

## 5. Tested commands
```text
{{Full command}}
```
Actual output: {{Output}}

## 6. Locked decisions
| Topic | Choice | Reason | Fallback |
|---|---|---|---|
| {{}} | {{}} | {{}} | {{}} |

## 7. Risks
| Risk | Mitigating task |
|---|---|
| {{}} | {{P?.?}} |

## 8. File layout
```text
{{Expected file tree when finished}}
```
