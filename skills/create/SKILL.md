---
name: create
description: Define a configurable, bounded LoopTill improvement workflow.
disable-model-invocation: true
---
Ask for the improvement goal, steps, finish condition, optional progress metric, allowed permissions and limits. Read `${CLAUDE_PLUGIN_ROOT}/README.md` and examples. Create a TOML file under `.looptill/` using supported fields. Never run it automatically. Validate with `python3 "${CLAUDE_PLUGIN_ROOT}/run.py" validate <file>` and show the user the exact commands and agent permissions before they authorize execution.
