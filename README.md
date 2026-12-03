# LoopTill

**Loop till it's done.** Define. Run. Improve. Repeat.

A lightweight local Claude Code plugin and CLI for configurable improvement loops. No external Python packages, no built-in reviewer, no Git or Forge integration. The runner makes no model calls except explicitly configured `agent` steps.

## Quick start

Requires Python 3.11+ on Linux/macOS/WSL. Agent steps require an installed, authenticated Claude Code or Oh My Pi CLI; command-only workflows do not. From a disposable directory:

```sh
python3 /path/to/looptill/run.py validate /path/to/looptill/examples/countdown.toml
python3 /path/to/looptill/run.py run /path/to/looptill/examples/countdown.toml --trust-workflow
```

The demo writes `remaining.txt` in the current directory, then decreases its value until zero. Start Claude Code with `claude --plugin-dir /path/to/looptill` to access `/looptill:create`, `/looptill:run`, `/looptill:validate`, `/looptill:status`, `/looptill:report`, `/looptill:resume`, `/looptill:stop`. Use the direct CLI for long runs and monitoring without AI overhead. `--project PATH` before the subcommand selects the working directory. Workflow paths are relative to the invoking shell; `prompt_file` is relative to the TOML file. Step `cwd` is relative to the project (or absolute).

## OMP execution (no Claude installation required)

Set the default executor in your workflow:

```toml
[execution]
provider = "omp"

[agents.reviewer]
prompt = "Review the changes and return the required verdict."
model = "@slow"
tools = ["read", "grep", "find"]
timeout_seconds = 600
```

Use your existing OMP authentication. LoopTill never requests credentials or changes provider configuration. The CLI also accepts `run workflow.toml --provider omp --trust-workflow` or `validate workflow.toml --provider omp`. Explicit per-agent provider settings win; provider-specific model/tool settings must match the chosen backend. Optional `executable` selects the binary at either level. Resume uses the original persisted configuration.

OMP uses fresh headless JSON event streams, a restricted built-in tool list, and validated final JSON text. It does not support Claude's `max_turns` or `allowed_tools`: remove these fields for OMP and use `timeout_seconds`, workflow invocation limits and `tools` instead. No native turn cap is claimed. OMP's `--max-cost` is an estimated cost gate, not a subscription allowance. Usage is collected from completed assistant messages; nested agent usage may not be visible. Missing telemetry is not treated as zero. OMP tool restrictions are not an OS sandbox. The adapter requires live qualification on your installed OMP version.

## Configuration

`name`, `[[steps]]`, and `[finish]` are required. Every step has a unique `id` and a `type`: `command`, `agent`, `condition`, or `approval`. Commands are argv arrays, not implicit shell strings. A successful step advances in declaration order; any other unhandled outcome suspends. `on = { failure = "repair", success = "finish" }` routes by outcome. Targets are IDs, `finish`, `suspend`, `failed`, `complete`, or `next_iteration`. Both latter iteration-boundary aliases route through the mandatory finish check. A finish condition that does not pass begins a new iteration. `consecutive_successes` optionally requires multiple successful finish evaluations. Each iteration clears previous results; persistent files and external state are not rolled back.

Commands return `success` or `failure` from their exit code. If stdout is a JSON object (at most 1 MB), it is available as `<step-id>.data.<key>`. Conditions read dotted paths from the current iteration's results: `field`, `operator` (`eq`, `ne`, `lt`, `lte`, `gt`, `gte`, `exists`), and `value` except for `exists`. Missing required fields produce an error, not success. Approval steps suspend until `resume --approve --trust-workflow`. `max_visits` bounds visits per iteration; `timeout_seconds` bounds a step. `[finish]` accepts command, condition or agent steps, and `expect` selects the required outcome (default `true` for condition, otherwise `success`).

`[agents.NAME]` accepts `prompt` or `prompt_file`, `model`, `effort`, `tools`, `allowed_tools`, `max_turns`, `timeout_seconds`, `max_estimated_cost_usd`, `context` (dotted result paths), `outcomes` (default success/failure), and `data_fields` (optional table mapping output names to `string`, `integer`, `number` or `boolean`). Agents run as fresh headless Claude processes with JSON-schema output: `outcome`, `summary`, `data`. For example `data_fields = { score = "number" }` makes `score` a required numeric result. Without declared fields, `data` is an empty object. Default tools are Read, Grep, Glob; edits and other capabilities require explicit configuration. Claude's existing settings, hooks, project instructions, and permissions may affect execution. Tool settings are not an OS sandbox. No permission bypass is used. The review example is optional, not a built-in role.

`[limits]` defaults: 20 iterations, 200 steps, 50 agent invocations, 7200 active seconds, 600 seconds per step. Optional `max_total_tokens` and `max_estimated_cost_usd` stop additional dispatch at reported limits; unknown agent usage fails closed when the corresponding budget is configured. These are not exact real-time caps and cannot account for AI invoked inside arbitrary commands. Estimated API cost is not subscription quota. Agent `max_turns` and process deadlines additionally bound execution.

`[progress]` optionally tracks a numeric `field`, `direction` (`minimize` or `maximize`), `min_delta` (default 0), and `max_stalled_iterations`. Stalls suspend after the configured number of iterations without a new best. No automatic rollback of worse iterations.

## Operations and recovery

Run `status`, `report`, `stop`, or `resume` with a run ID (default newest run). State is stored under `.looptill/runs/` with atomic JSON checkpoints, a process lock and per-step stdout/stderr logs. `stop` requests process-group termination; detached descendants may survive. On a crash or uncertain operation, inspect external effects and logs; only then explicitly use `resume --retry-uncertain --trust-workflow`. This retries rather than reconciles the operation. Budget exhaustion requires a new configured run in v0.1; no automatic reset or extension. Other suspensions may require human intervention. Do not use a live production environment for initial testing.

## Trust boundary

Only execute workflows and scripts you have inspected. Local command steps have the permissions of the invoking OS account. Agent tool restrictions are not isolation; agents or commands with filesystem access can tamper with project state, scripts and evidence. The configuration hash detects accidental snapshot changes, not a malicious actor who can rewrite the hash. Use a separate restricted account/container and external protected verification/credential storage for untrusted workloads. Logs can contain sensitive data; keep `.looptill/runs/` private and untracked. No telemetry is sent by the runner. The Claude CLI still communicates with its provider. The runner does not guarantee semantic correctness of agent verdicts; use independent deterministic checks for objective acceptance.

## Development

```sh
python3 -m unittest discover -s tests -v
```

Unit and integration tests use local commands and mocked agent responses, without consuming model tokens. Live Claude Code qualification is separate and requires your authenticated installation. This is an initial implementation, not a production security audit.

Claude CLI reference: https://code.claude.com/docs/en/cli-reference
Structured outputs: https://platform.claude.com/docs/en/build-with-claude/structured-outputs

No redistribution license has been selected; choose one before public release.
