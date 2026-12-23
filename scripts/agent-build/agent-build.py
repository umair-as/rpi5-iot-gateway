#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Run make in a logged tmux pane, independently of an agent's tool call.

Usage:
  agent-build.py start [--worktree PATH] <topic> -- <target>... [VAR=value]...
  agent-build.py status <run-dir>
  agent-build.py wait [--timeout SECONDS] [--first-failure] <run-dir>
  agent-build.py stop --reason TEXT [--by NAME] <run-dir>
  agent-build.py list [--worktree PATH] [--limit N] [--json]
  agent-build.py prune [--worktree PATH] [--dry-run]

Each run gets scratch/builds/<run-id>/ with run.json (command, build directory,
source commit and dirty files), started.json, result.json (make's exit code,
failure kind and log summary), stop-request.json (who stopped it and why) and
terminal.log. See docs/AGENT_BUILDS.md.

stop sends one Ctrl-C to that run's build pane; BitBake then finishes its
running tasks before it exits. It sends nothing once the run was interrupted:
a second Ctrl-C terminates the tasks, and that is the operator's decision.
"""

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from host_lock import HostBuildBusy, acquire_host_lock, host_lock_path

SELF = Path(__file__).resolve()
SOCKET = os.environ.get("IOTGW_AGENT_BUILD_TMUX_SOCKET") or "iotgw-builds"
# Makefile targets that end up running bitbake; keep in step with the Makefile.
BUILD_TARGETS = {
    "base",
    "dev",
    "prod",
    "desktop",
    "bundle",
    "parse",
    "layers",
    "sbom-cve",
    "cve-report",
    "sbom-report",
    "kernel-hardening-report",
}
RUNNING = r"bin/(bitbake|bitbake-server|kas|kas-container)( |$)"
# Session option naming the run directory: the tmux server is shared by every
# checkout, so prune cannot assume a session's run lives under its own root.
RUN_OPTION = "@agent_build_run"


def tmux(*args, socket=None):
    return subprocess.run(
        ["tmux", "-L", socket or SOCKET, *args],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def runs_dir(root):
    return Path(root).resolve() / "scratch" / "builds"


def wait_for(path, seconds=15):
    deadline = time.monotonic() + seconds
    while not path.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for {path}; inspect the run before retrying"
            )
        time.sleep(0.05)


def running_builds():
    out = subprocess.run(
        ["pgrep", "-af", RUNNING], capture_output=True, text=True
    ).stdout
    # Shell wrappers that merely mention a path in their command string are not builds.
    return [line for line in out.splitlines() if not re.match(r"\d+ \S*sh -c ", line)]


def git_state(root):
    def git(*args):
        result = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True
        )
        return result.stdout.strip() if result.returncode == 0 else None

    status = git("status", "--porcelain")
    return {
        "commit": git("rev-parse", "HEAD"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": status.splitlines() if status else [],
    }


def log_reached(log, marker, seconds=3.0):
    """Wait until the asynchronous pane capture has written the marker to the log."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with open(log, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 4096))
                if marker.encode() in fh.read():
                    return True
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def runner(run):
    meta = json.loads((run / "run.json").read_text())
    build = Path(meta["build_dir"])
    build.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as locks:
        # One BitBake build per host, across worktrees and build directories.
        # Taken before the runner reports ready and held for the whole build,
        # so two launches that both pass the process check cannot both start.
        host = None
        if meta.get("host_lock"):
            try:
                host = locks.enter_context(acquire_host_lock(meta["host_lock"]))
            except (HostBuildBusy, OSError) as exc:
                (run / "startup-error").write_text(f"{exc}\n")
                return 1
        lock = locks.enter_context((build / ".agent-build.lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            (run / "startup-error").write_text(
                "Another launcher build owns this build directory\n"
            )
            return 1
        (run / "ready").touch()
        try:
            wait_for(run / "start", 30)
        except RuntimeError as exc:
            (run / "startup-error").write_text(str(exc) + "\n")
            return 1
        # Preserve the pane's terminal settings, but never inherit stale build
        # settings from a previously started tmux server.
        env = meta["environment"] | {"TERM": os.environ.get("TERM", "screen")}
        write_json(run / "started.json", {"started": now()})
        began = time.monotonic()
        print("+ " + shlex.join(meta["command"]), flush=True)
        # Ctrl-C reaches make through the pane's foreground process group, and
        # this supervisor with it. The supervisor stays alive to record make's
        # status and notes the interrupt itself: make exits 2, not by signal,
        # when its interrupted child is reaped first (and bitbake always exits
        # cleanly on SIGINT), so the exit code alone cannot tell.
        interrupted = []

        def on_interrupt(*_):
            # First-hand record for stop: a Ctrl-C reached the build.
            if not interrupted:
                (run / "interrupt-seen").write_text(now() + "\n")
            interrupted.append(True)

        signal.signal(signal.SIGINT, on_interrupt)
        lock_fds = [fh.fileno() for fh in (lock, host) if fh is not None]
        process = subprocess.Popen(
            meta["command"], cwd=meta["worktree"], env=env, pass_fds=lock_fds
        )
        code = process.wait()
        result = {
            "finished": now(),
            "exit_code": code,
            "duration_seconds": round(time.monotonic() - began, 1),
        }
        if interrupted:
            result["interrupted"] = True
        stop_request = read_json(run / "stop-request.json")
        if stop_request:
            result["stop"] = stop_request
        marker = f"BUILD EXIT={code}"
        print("\n" + marker, flush=True)
        # The summary is an aid; make's exit code is recorded whatever it does.
        try:
            log_reached(run / "terminal.log", marker)
            result |= summarise(
                run / "terminal.log", code, bool(result.get("interrupted"))
            )
        except Exception as exc:  # noqa: BLE001 - a summary failure must not lose the exit code
            result["summary_error"] = f"{type(exc).__name__}: {exc}"
        write_json(run / "result.json", result)
        return code if code >= 0 else 128 - code


def start(args):
    root = Path(args.worktree).resolve()
    if not (root / "Makefile").is_file():
        raise ValueError(f"No Makefile in {root}")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.topic):
        raise ValueError(
            "Topic must contain only letters, digits, underscores or hyphens"
        )
    command = args.make_args
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise ValueError("Supply a make target")
    for arg in command:
        if arg.startswith("-") or arg.startswith("KAS_BUILD_DIR="):
            raise ValueError(
                "Use targets and VAR=value arguments only; set KAS_BUILD_DIR in the environment"
            )
        if arg.startswith("sign-"):
            raise ValueError(
                "HSM signing is operator-driven; run this target interactively"
            )
        if arg.startswith("PREFLIGHT_ARGS=") and "--bitbake" in arg:
            raise ValueError(
                "Run preflight's BitBake tier directly; it takes the build locks itself"
            )
        if arg in ("shell", "stack"):
            raise ValueError(
                f"`make {arg}` is interactive or instant; run it directly, not in the launcher"
            )
    if BUILD_TARGETS & set(command):
        busy = running_builds()
        if busy:
            raise RuntimeError(
                "A bitbake/kas build is already running on this host; one build "
                "at a time: " + "; ".join(line[:120] for line in busy[:3])
            )
    # Explicit, limited environment transfer. Do not persist credentials or a
    # wholesale environment dump. Host-local setup can be supplied by env.sh.
    names = {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TMPDIR",
        "KAS_WORK_DIR",
        "KAS_BUILD_DIR",
        "KAS_REPO_REF_DIR",
    }
    names.update(k for k in os.environ if k.startswith("IOTGW_ENABLE_"))
    env = {k: os.environ[k] for k in names if k in os.environ}
    if (root / ".git").is_file():
        # A linked worktree: directories inherited from a shell set up for
        # another checkout would build this source in that checkout's trees.
        env["KAS_WORK_DIR"] = str(root / ".kas")
        env["KAS_BUILD_DIR"] = str(root / "build")
    build = Path(env.get("KAS_BUILD_DIR", str(root / "build")))
    if not build.is_absolute():
        build = root / build
    build = build.resolve()
    env["KAS_BUILD_DIR"] = str(build)
    env.setdefault("KAS_WORK_DIR", str(root / ".kas"))
    run_id = (
        dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + args.topic
        + "-"
        + uuid.uuid4().hex[:8]
    )
    run = runs_dir(root) / run_id
    run.mkdir(parents=True, mode=0o700)
    session = "build-" + run_id
    meta = {
        "created": now(),
        "worktree": str(root),
        "build_dir": str(build),
        "host_lock": str(host_lock_path()) if BUILD_TARGETS & set(command) else None,
        "source": git_state(root),
        "session": session,
        "tmux_socket": SOCKET,
        "command": ["make", *command],
        "environment": env,
    }
    write_json(run / "run.json", meta)
    # Start a waiting runner, configure capture, then release it. No send-keys
    # and no race between initial make output and installing pipe-pane.
    # history-limit only applies to panes created after it is set, so a
    # placeholder holds the session open while the options are applied. Both
    # are scoped to this session; global and user tmux settings are untouched.
    # The first client's command line becomes the tmux server's, so the
    # placeholder avoids text a cleanup like `pkill -f 'sleep 60'` would match:
    # that once killed the server and every build on it. It still expires on
    # its own if the launcher dies before removing it.
    placeholder = tmux(
        "new-session",
        "-d",
        "-P",
        "-F",
        "#{pane_id}",
        "-s",
        session,
        sys.executable,
        "-c",
        "import time; time.sleep(60)",
    )
    try:
        tmux("set-option", "-t", session, "mouse", "on")
        tmux("set-option", "-t", session, "history-limit", "50000")
        tmux("set-option", "-t", session, RUN_OPTION, str(run))
        pane = tmux(
            "new-window",
            "-d",
            "-P",
            "-F",
            "#{pane_id}",
            "-t",
            session,
            "-c",
            str(root),
            sys.executable,
            str(SELF),
            "_run",
            str(run),
        )
        tmux("kill-pane", "-t", placeholder)
        meta["pane"] = pane
        write_json(run / "run.json", meta)
        tmux("set-option", "-w", "-t", pane, "remain-on-exit", "on")
        deadline = time.monotonic() + 15
        while not (run / "ready").exists():
            if (run / "startup-error").exists():
                raise RuntimeError((run / "startup-error").read_text().strip())
            if time.monotonic() >= deadline:
                raise RuntimeError("Runner did not become ready")
            time.sleep(0.05)
        capture = (
            "exec 3>> "
            + shlex.quote(str(run / "terminal.log"))
            + " && touch "
            + shlex.quote(str(run / "capture-ready"))
            + " && exec cat >&3"
        )
        tmux("pipe-pane", "-t", pane, capture)
        wait_for(run / "capture-ready")
        (run / "start").touch()
    except Exception:
        # The start gate was never released: no make process to interrupt.
        subprocess.run(
            ["tmux", "-L", SOCKET, "kill-session", "-t", session], capture_output=True
        )
        if (run / "startup-error").exists():
            raise RuntimeError((run / "startup-error").read_text().strip()) from None
        raise
    print(f"Run: {run}\nWatch: tmux -L {SOCKET} attach-session -r -t {session}")
    print(
        f"Detach: prefix d (prefix twice inside another tmux), "
        f"or tmux -L {SOCKET} detach-client -s {session}"
    )
    print(f"Status: python3 {SELF} status {shlex.quote(str(run))}")
    print(f"Log: {run / 'terminal.log'}")


# OSC 8 hyperlinks (BitBake wraps log paths in them), then colour/cursor codes.
ANSI = re.compile(r"\x1b\][^\x1b\x07]*(?:\x1b\\|\x07)|\x1b\[[0-9;?]*[a-zA-Z]")
# BitBake prints the first form while it schedules tasks and the second once
# it stops scheduling: after Ctrl-C, a failed task or a disk-monitor stop.
BLOCK = re.compile(
    r"Currently +(\d+) +running tasks? +\((\d+) of (\d+)\)"
    r"|Waiting for +(\d+) +running tasks? +to finish"
)
# A task line may end in its own progress bar.
TASK_LINE = re.compile(r"^\s*\d+: (\S.*?)(?:\s+\d+% \|.*)?\s*$")
# Exit codes of `wait`. Timeout is its own code: "still running, keep waiting"
# must never be confused with "gone without a result, investigate".
WAIT_EXIT = {
    "succeeded": 0,
    "failed": 1,
    "interrupted": 2,
    "startup-failed": 2,
    "unknown/interrupted": 2,
}
WAIT_TIMEOUT_EXIT = 3
# `wait --first-failure` only: a task failed and BitBake is still finishing others.
WAIT_FAILURE_EXIT = 4


def clean_lines(text):
    return [
        ln for ln in ANSI.sub("", text).replace("\r", "\n").split("\n") if ln.strip()
    ]


def read_log(log, tail_bytes=None):
    with open(log, "rb") as fh:
        if tail_bytes:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - tail_bytes))
        return clean_lines(fh.read().decode("utf-8", "replace"))


def progress(log, tail_bytes=262144):
    """Latest BitBake task block of a terminal log, and the phase it shows."""
    try:
        lines = read_log(log, tail_bytes)
    except OSError:
        return None
    latest, tries = None, 3
    for i in range(len(lines) - 1, -1, -1):
        m = BLOCK.search(lines[i])
        if not m:
            continue
        waiting = m.group(4) is not None
        count = int(m.group(4) if waiting else m.group(1))
        tasks = []
        for line in lines[i + 1 : i + 1 + count]:
            t = TASK_LINE.match(line)
            if not t:
                break
            tasks.append(t.group(1))
        block = {"phase": "shutting-down" if waiting else "running", "running": count}
        if not waiting:
            block |= {"task": int(m.group(2)), "of": int(m.group(3))}
        block["tasks"] = tasks
        if latest is None:
            if not waiting and any("Keyboard Interrupt" in ln for ln in lines[i + 1 :]):
                block["phase"] = "shutting-down"
            # A block cut short by another message, or still being written,
            # lists fewer tasks than it counts; the block before it is whole.
            if len(tasks) == count or i == 0:
                return block
            latest = block
            continue
        if len(tasks) == count and block["phase"] == latest["phase"]:
            return block
        tries -= 1
        if tries == 0:
            break
    return latest


TASKS_SUMMARY = re.compile(r"NOTE: (Tasks Summary: .*)")
FAILED_HEADER = re.compile(r"^Summary: \d+ tasks? failed:")
FAILED_TASK = re.compile(r"^\s+(\S+:do_\S+)\s*$")
FAILED_LOG = re.compile(r"^\s+log: (\S+)")
TASK_ERROR = re.compile(r"^ERROR: Task \((\S+)\) failed")
FAILURE_LOG = re.compile(r"^ERROR: Logfile of failure stored in: (\S+)")
DISK_STOP = re.compile(r"disk space monitor action is|No space left on device")
KAS_FAILED = re.compile(r'Command ".*" failed with error')
# Not anchored: the terminal echoes ^C in front of make's message.
MAKE_ERROR = re.compile(r"make(\[\d+\])?: \*\*\* .*")
ERROR_LINE = re.compile(r"^ERROR: |^\[[\w-]+\] ERROR")


def task_failures(log):
    """Tasks that already failed in a run that has not ended, with their logs.

    BitBake reports a failed task at once but exits only when the tasks beside
    it have finished, and prints its closing summary after that.
    """
    try:
        data = Path(log).read_bytes()
    except OSError:
        return []
    marks = (b"Logfile of failure stored in: ", b" failed with exit code ")
    raw = b"\n".join(ln for ln in data.split(b"\n") if any(m in ln for m in marks))
    logs, failed = [], {}
    for line in clean_lines(raw.decode("utf-8", "replace")):
        if m := FAILURE_LOG.match(line):
            logs.append(m.group(1))
        elif m := TASK_ERROR.match(line):
            recipe, _, task = m.group(1).rpartition(":")
            pn = Path(recipe).stem.split("_")[0]
            # The log line names no task, and failures can interleave: accept
            # only a log of the same task under a directory of the same recipe.
            own = [
                p
                for p in logs
                if Path(p).name.startswith(f"log.{task}.")
                and any(part.startswith(pn) for part in Path(p).parts)
            ]
            failed[m.group(1)] = own[-1] if own else None
    return [{"task": task, "log": path} for task, path in failed.items()]


def summarise_lines(lines, code, interrupted=False):
    """Failure kind and verdict-relevant excerpts of a finished run's log.

    BitBake's Tasks Summary is quoted, never trusted: it reads "all succeeded"
    after a disk-monitor stop, an interrupt, or a failing step outside BitBake.
    """
    summary, failed, errors, make_error = None, [], [], None
    for i, line in enumerate(lines):
        m = TASKS_SUMMARY.search(line)
        if m:
            summary = m.group(1)
        elif FAILED_HEADER.match(line):
            failed = []
            for entry in lines[i + 1 :]:
                task, log = FAILED_TASK.match(entry), FAILED_LOG.match(entry)
                if task:
                    failed.append({"task": task.group(1), "log": None})
                elif log and failed:
                    failed[-1]["log"] = log.group(1)
                else:
                    break
        elif found := MAKE_ERROR.search(line):
            make_error = found.group(0).strip()
        if ERROR_LINE.search(line) and line[:300] not in errors:
            errors.append(line[:300])
    if not failed:
        # No closing summary (a log cut short): fall back to the task errors.
        names = dict.fromkeys(m.group(1) for m in map(TASK_ERROR.match, lines) if m)
        failed = [{"task": name, "log": None} for name in names]
    if interrupted or code < 0:
        kind = "interrupted"
    elif code == 0:
        kind = "ok"
    elif any("Keyboard Interrupt" in ln for ln in lines):
        kind = "interrupted"
    elif any(DISK_STOP.search(ln) for ln in lines):
        kind = "disk-space"
    elif failed:
        kind = "task-failure"
    elif make_error and not any(KAS_FAILED.search(ln) for ln in lines):
        # make failed although no kas command did: a step outside BitBake.
        kind = "gate-failure"
    else:
        kind = "unknown"
    return {
        "kind": kind,
        "tasks_summary": summary,
        "failed_tasks": failed,
        "errors": errors[:5],
        "make_error": make_error,
    }


def summarise(log, code, interrupted=False):
    try:
        lines = read_log(log)
    except OSError:
        lines = []
    return summarise_lines(lines, code, interrupted)


def outcome(result):
    # A negative code is Popen's "killed by signal -code": an interrupted
    # build (Ctrl-C is -2), not a failing one. Any exit after the supervisor
    # saw Ctrl-C is an interruption too: a run that was cut short is never
    # reported as succeeded.
    if result["exit_code"] < 0 or result.get("interrupted"):
        return "interrupted"
    return "succeeded" if result["exit_code"] == 0 else "failed"


def result_state(run):
    result = json.loads((run / "result.json").read_text())
    if "kind" not in result and "summary_error" not in result:
        # A run recorded before the summary existed: derive it from the log.
        result |= summarise(
            run / "terminal.log", result["exit_code"], bool(result.get("interrupted"))
        )
    state = outcome(result)
    if state == "interrupted":
        code = result["exit_code"]
        return {
            "state": state,
            "signal": -code if code < 0 else signal.SIGINT.value,
            **result,
        }
    return {"state": state, **result}


def status_of(run):
    if not (run / "run.json").exists():
        return {"state": "unknown/interrupted", "error": f"no run.json in {run}"}
    meta = json.loads((run / "run.json").read_text())
    if (run / "result.json").exists():
        return result_state(run)
    if (run / "startup-error").exists():
        return {
            "state": "startup-failed",
            "error": (run / "startup-error").read_text().strip(),
        }
    # Always the socket the run was started on: a plain `tmux` talks to another
    # server and never finds the session.
    panes = session_panes(meta)
    if meta.get("pane"):
        # The build's own pane: a live split shell must not keep a dead run running.
        alive = panes.get(meta["pane"]) is False
    else:
        # Records without a pane id: any live pane in the session.
        alive = False in panes.values()
    if not alive:
        # The runner writes result.json before its pane dies; a result that
        # landed between the two checks above is the real outcome.
        if (run / "result.json").exists():
            return result_state(run)
        return {"state": "unknown/interrupted"}
    if not (run / "started.json").exists():
        return {"state": "starting"}
    state = {"state": "running", "progress": progress(run / "terminal.log")}
    failures = task_failures(run / "terminal.log")
    if failures:
        state["failed_tasks"] = failures
    stop = read_json(run / "stop-request.json")
    if stop:
        state["stop"] = stop
    return state


def session_panes(meta):
    """{pane id: dead} for the run's tmux session; empty when it is gone."""
    try:
        out = tmux(
            "list-panes",
            "-s",
            "-t",
            "=" + meta["session"],
            "-F",
            "#{pane_id} #{pane_dead}",
            socket=meta.get("tmux_socket"),
        )
    except subprocess.CalledProcessError:
        return {}
    rows = (line.split() for line in out.splitlines())
    return {row[0]: row[1] == "1" for row in rows if len(row) == 2}


def build_pane(meta):
    """The pane to interrupt: the recorded one, else the session's only pane."""
    if meta.get("pane"):
        return meta["pane"]
    panes = list(session_panes(meta))
    if len(panes) != 1:
        raise RuntimeError(
            f"Cannot identify the build pane of {meta['session']} (no pane id recorded, "
            f"{len(panes)} panes); interrupt it by hand in the attached session"
        )
    return panes[0]


def status(run):
    print(json.dumps(status_of(run)))


def wait(run, timeout, interval=5.0, first_failure=False):
    """Block until the run ends, or timeout. Prints status JSON; returns WAIT_EXIT.

    With first_failure, also return once a task has failed in a running build.
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        state = status_of(run)
        if state["state"] in WAIT_EXIT:
            print(json.dumps(state))
            return WAIT_EXIT[state["state"]]
        if first_failure and state.get("failed_tasks"):
            print(json.dumps(state))
            return WAIT_FAILURE_EXIT
        if deadline is not None and time.monotonic() >= deadline:
            print(json.dumps(state | {"timeout": True}))
            return WAIT_TIMEOUT_EXIT
        time.sleep(
            interval
            if deadline is None
            else max(0.0, min(interval, deadline - time.monotonic()))
        )


def stop(run, reason, by):
    """Record why, then send one Ctrl-C to the run's build pane, once per run."""
    if not reason.strip():
        raise ValueError("--reason must say why the run is stopped")
    state = status_of(run)
    if state["state"] != "running":
        raise RuntimeError(f"Run is {state['state']}, not running; nothing to stop")
    meta = json.loads((run / "run.json").read_text())
    # BitBake owns shutdown: the first Ctrl-C finishes the running tasks, a
    # second terminates them. Only the first is sent from here.
    if (run / "stop-request.json").exists() or (run / "interrupt-seen").exists():
        raise RuntimeError(
            "The run was already interrupted and BitBake is shutting down; follow it "
            "with `wait`. A further Ctrl-C terminates its tasks: type it in the "
            "attached session (without -r)"
        )
    target = build_pane(meta)
    # Recorded before it is sent: the runner copies it into result.json.
    request = {"interrupts": [{"sent": now(), "reason": reason, "by": by}]}
    write_json(run / "stop-request.json", request)
    tmux("send-keys", "-t", target, "C-c", socket=meta.get("tmux_socket"))
    state = status_of(run)
    print(json.dumps(state))
    if state["state"] == "running":
        print(
            "agent-build: interrupt sent; BitBake finishes its running tasks before it exits. "
            "Follow with `wait`.",
            file=sys.stderr,
        )
    return 0


def run_record(run):
    """One list row: identity from run.json, outcome without reading the log."""
    meta = read_json(run / "run.json") or {}
    started = (read_json(run / "started.json") or {}).get("started")
    result = read_json(run / "result.json")
    state = outcome(result) if result is not None else status_of(run)["state"]
    end = (result or {}).get("finished")
    duration = (result or {}).get("duration_seconds")
    if duration is None and started:
        finish = (
            dt.datetime.fromisoformat(end) if end else dt.datetime.now(dt.timezone.utc)
        )
        if end or state == "running":
            duration = round(
                (finish - dt.datetime.fromisoformat(started)).total_seconds(), 1
            )
    return {
        "run": run.name,
        "state": state,
        "kind": (result or {}).get("kind"),
        "target": " ".join(meta.get("command", [])[1:]),
        "started": started or meta.get("created"),
        "duration_seconds": duration,
    }


def span(seconds):
    if seconds is None:
        return "-"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m" if hours else f"{minutes}m{secs:02d}s"


def list_runs(root, limit, as_json):
    base = runs_dir(root)
    runs = (
        sorted(
            (p for p in base.iterdir() if p.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        if base.is_dir()
        else []
    )
    rows = [run_record(run) for run in (runs[:limit] if limit else runs)]
    if as_json:
        print(json.dumps(rows, indent=2))
        return
    table = [("RUN", "STATE", "KIND", "STARTED (UTC)", "DURATION", "TARGET")]
    for row in rows:
        when = row["started"]
        if when:
            when = (
                dt.datetime.fromisoformat(when)
                .astimezone(dt.timezone.utc)
                .strftime("%Y-%m-%d %H:%M:%SZ")
            )
        table.append(
            (
                row["run"],
                row["state"],
                row["kind"] or "-",
                when or "-",
                span(row["duration_seconds"]),
                row["target"],
            )
        )
    widths = [max(len(line[i]) for line in table) for i in range(len(table[0]) - 1)]
    for line in table:
        print(
            "  ".join(cell.ljust(width) for cell, width in zip(line, widths))
            + "  "
            + line[-1]
        )


def prune(root, dry_run):
    """Close the sessions of finished runs; report every other session."""
    try:
        listing = tmux("list-sessions", "-F", "#{session_name}\t#{" + RUN_OPTION + "}")
    except subprocess.CalledProcessError:
        listing = ""  # no server: no sessions
    closed, kept = [], []
    for line in filter(None, listing.splitlines()):
        session, _, recorded = line.partition("\t")
        if not session.startswith("build-"):
            kept.append({"session": session, "reason": "not a launcher session"})
            continue
        # Sessions older than the run option are looked up in this checkout.
        run = (
            Path(recorded)
            if recorded
            else runs_dir(root) / session.removeprefix("build-")
        )
        meta = read_json(run / "run.json")
        if meta is None or meta.get("session") != session:
            kept.append({"session": session, "reason": "no run record found"})
        elif not ((run / "result.json").exists() or (run / "startup-error").exists()):
            try:
                dead = (
                    "0"
                    not in tmux(
                        "list-panes", "-s", "-t", "=" + session, "-F", "#{pane_dead}"
                    ).split()
                )
            except subprocess.CalledProcessError:
                dead = False
            reason = (
                "pane ended without a result; inspect it before closing it by hand"
                if dead
                else "running"
            )
            kept.append({"session": session, "reason": reason, "run": str(run)})
        else:
            if not dry_run:
                tmux("kill-session", "-t", "=" + session)
            closed.append({"session": session, "run": str(run)})
    print(json.dumps({"dry_run": dry_run, "closed": closed, "kept": kept}, indent=2))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(
        dest="action", required=True, metavar="{start,status,wait,stop,list,prune}"
    )

    def worktree(command):
        command.add_argument(
            "--worktree",
            default=str(SELF.parents[2]),
            help="checkout root (default: this script's)",
        )

    launch = sub.add_parser(
        "start", help="Launch make targets in a dedicated tmux session"
    )
    worktree(launch)
    launch.add_argument("topic")
    launch.add_argument("make_args", nargs=argparse.REMAINDER)
    sub.add_parser(
        "status", help="Print the run's state, phase and task progress as JSON"
    ).add_argument("run", type=Path)
    sub.add_parser("_run").add_argument("run", type=Path)
    waiter = sub.add_parser(
        "wait",
        help="Block until the run ends: exit 0 succeeded, 1 failed, "
        "2 interrupted/unknown/startup-failed, 3 timeout (still running)",
    )
    waiter.add_argument(
        "--timeout", type=float, default=None, help="seconds; default: no limit"
    )
    waiter.add_argument(
        "--first-failure",
        action="store_true",
        help="also return, with exit 4, as soon as a task has failed while "
        "BitBake still finishes the others",
    )
    waiter.add_argument("--interval", type=float, default=5.0, help=argparse.SUPPRESS)
    waiter.add_argument("run", type=Path)
    stopper = sub.add_parser(
        "stop", help="Record a reason and send one Ctrl-C to the run's pane"
    )
    stopper.add_argument(
        "--reason",
        required=True,
        help="why the run is stopped; recorded in the run directory",
    )
    stopper.add_argument(
        "--by",
        default=os.environ.get("USER", "unknown"),
        help="who stops it (default: $USER)",
    )
    stopper.add_argument("run", type=Path)
    lister = sub.add_parser("list", help="Runs of a checkout, newest first")
    worktree(lister)
    lister.add_argument(
        "--limit", type=int, default=20, help="newest N runs (default 20; 0 for all)"
    )
    lister.add_argument("--json", action="store_true", help="JSON instead of a table")
    pruner = sub.add_parser("prune", help="Close the tmux sessions of finished runs")
    worktree(pruner)
    pruner.add_argument("--dry-run", action="store_true", help="report only")
    args = parser.parse_args()
    if args.action == "start":
        start(args)
    elif args.action == "status":
        status(args.run.resolve())
    elif args.action == "wait":
        return wait(args.run.resolve(), args.timeout, args.interval, args.first_failure)
    elif args.action == "stop":
        return stop(args.run.resolve(), args.reason, args.by)
    elif args.action == "list":
        list_runs(args.worktree, args.limit, args.json)
    elif args.action == "prune":
        prune(args.worktree, args.dry_run)
    else:
        return runner(args.run.resolve())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(f"agent-build: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr.strip(), file=sys.stderr)
        sys.exit(1)
