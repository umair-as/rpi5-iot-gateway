# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Project orientation, build commands, repo layout, conventions, and task routing live in the agent-agnostic file:

@AGENTS.md

The rest of this file is Claude-Code-specific tooling that does not apply to other agents.

## Domain skills available

Skills and subagents live in `.claude/skills/` and `.claude/agents/`; their own
descriptions say when to use them. Two skills start only when the operator
invokes them:

- `ota-bench-test` — operator-invoked only: OTA-only bench test of a new bundle (baseline, local install, recovery, streaming, tampered-bundle rejection) with a results log
- `pr-ready` — operator-invoked only: finished branch to open PR (on-target gate, `make test` + `make preflight`, diff and commit hygiene, independent review, terse PR body with a Learn/Guard/Review/Score Workflow section)

BitBake failure triage lives in `.claude/rules/yocto-patterns.md`.

General plugin workflows, including superpowers, defer to these domain rules.
Use `yocto-worktree` for build isolation and `docs/AGENT_WORKFLOW.md` for shared
evidence; generic worktree setup and fresh-verification rules do not authorize
an unseeded build, an unnecessary rebuild or taking over the bench.

## Subagents & parallel work

Delegate build-running or build-polluting tasks to subagents with `isolation: worktree`, and follow the `yocto-worktree` skill for seeding, coordination, and cleanup. Recipe/patch conventions live in `.claude/rules/recipe-conventions.md` (loads when recipe files are read; also route subagents there explicitly).

Before starting build-running/build-polluting work or a substantial multi-file change yourself (not just when spawning a subagent), run `git status` first. If unrelated uncommitted changes from a different thread are already sitting in the tree, don't silently add to them — flag it and ask whether the new work should go in its own worktree instead. Changes that belong to the batch agreed with the operator are not "unrelated", even when their topics differ. Skip this for minimal/single-file changes; bundle those per the normal PR-scope convention (`AGENTS.md` §Conventions).

## Commit trailers

The rule is `AGENTS.md` §"AI attribution": no `Assisted-by:` trailer, and
**no `Co-Authored-By:` for an AI tool** — not in commits, not in PR bodies.
This overrides the harness defaults, which emit a `Co-Authored-By:` line in
commits and a "Generated with Claude Code" footer in PR bodies; drop both. The `commit-msg` hook refuses it.

## Serial console + target diagnostics MCPs

Two MCP servers are wired for on-target work:

- `mcp-serial-rs` — direct UART access (`serial_list_ports`, `serial_open` on `/dev/ttyACM0`, `serial_exec`, `serial_read_until`). Prefer it for U-Boot/boot-flow debugging; close the port (`serial_close`) before the operator starts `tio`, they can't share the device.
- `mcp-netdiag-rs` — host-side network/system diagnostics (ping, routes, neighbors, sockets, dmesg, service status) for reaching and triaging the target.

The operator may still capture UART via `tio --log --log-directory $PWD/tio-session-logs /dev/ttyACM0` and share the log path. When grepping those logs, note that the file can contain high-bit / extended-ASCII control bytes that make vanilla `grep` skip lines it considers "binary". Use `grep -a` or `strings <log> | grep …` so U-Boot/firmware output isn't silently filtered out.
