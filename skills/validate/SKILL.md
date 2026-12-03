---
name: validate
description: LoopTill validate command.
disable-model-invocation: true
---
Use the local deterministic CLI: `python3 "${CLAUDE_PLUGIN_ROOT}/run.py" validate` with the user's arguments (workflow path for run/validate, optional run ID otherwise). Read the README for flags. Never invent authorization; for run/resume explain that trusted configuration can execute local commands, and pass --trust-workflow only after explicit user approval of the workflow. Do not automatically approve gates or retry uncertain operations. For long runs, show the exact terminal command so the user can execute it directly without keeping an AI coordinator active. Report only observed results.
