#!/usr/bin/env python3
"""Integration checks with a temporary Makefile; no Yocto build is invoked."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

LAUNCHER = Path(__file__).with_name("agent-build.py").resolve()
# A socket of this process's own: the default one carries real builds, and
# prune acts on every session of its socket.
SOCKET = f"iotgw-agent-build-selftest-{os.getpid()}"
os.environ["IOTGW_AGENT_BUILD_TMUX_SOCKET"] = SOCKET
sys.path.insert(0, str(LAUNCHER.parent))


def tearDownModule():
    subprocess.run(["tmux", "-L", SOCKET, "kill-server"], capture_output=True)
    # tmux leaves the socket of an exited server behind.
    base = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"
    (base / SOCKET).unlink(missing_ok=True)


class LauncherTest(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="agent build ") as tmp:
            root = Path(tmp)
            (root / "Makefile").write_text(
                "ok:\n\t@printf 'FIRST OUTPUT\\n'\n"
                '\t@test -t 1\n\t@test "$$IOTGW_ENABLE_OTBR" = 1\n'
                "\t@printf 'LAST OUTPUT\\n'\n"
                "fail:\n\t@exit 7\n"
                "slow:\n\t@sleep 3\n\t@echo SURVIVED\n"
                "hold:\n\t@sleep 30\n"
                "dev:\n\t@true\n"
            )
            env = dict(os.environ, IOTGW_ENABLE_OTBR="1")
            for key in ("KAS_BUILD_DIR", "KAS_WORK_DIR"):
                env.pop(key, None)
            sessions = []

            def start(topic, *make_args):
                return subprocess.run(
                    [
                        sys.executable,
                        str(LAUNCHER),
                        "start",
                        "--worktree",
                        str(root),
                        topic,
                        "--",
                        *make_args,
                    ],
                    env=env,
                    text=True,
                    capture_output=True,
                )

            def launch(target, success=True):
                result = start(target, target)
                runs = sorted(
                    load_launcher().runs_dir(root).iterdir(),
                    key=lambda p: p.stat().st_mtime_ns,
                )
                run = runs[-1]
                sessions.append(json.loads((run / "run.json").read_text())["session"])
                self.assertEqual(result.returncode == 0, success, result.stderr)
                return run

            def finish(run):
                deadline = time.monotonic() + 10
                while not (run / "result.json").exists():
                    self.assertLess(time.monotonic(), deadline, str(run))
                    time.sleep(0.05)
                return json.loads((run / "result.json").read_text())["exit_code"]

            def state(run):
                result = subprocess.check_output(
                    [sys.executable, str(LAUNCHER), "status", str(run)], text=True
                )
                return json.loads(result)["state"]

            def wait(run, *extra):
                r = subprocess.run(
                    [
                        sys.executable,
                        str(LAUNCHER),
                        "wait",
                        "--interval",
                        "0.1",
                        *extra,
                        str(run),
                    ],
                    text=True,
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                return r.returncode, json.loads(r.stdout)

            fake: subprocess.Popen | None = None
            try:
                for target in ("sign-slot-fits-yk", "sign-slot-fits-softhsm"):
                    refused = start("signing", target)
                    self.assertNotEqual(refused.returncode, 0)
                    self.assertIn("operator-driven", refused.stderr)
                for bad in (("-C", "/tmp", "ok"), ("ok", "KAS_BUILD_DIR=/tmp/x")):
                    refused = start("refused", *bad)
                    self.assertNotEqual(refused.returncode, 0)
                    self.assertIn("VAR=value", refused.stderr)
                # One build per host: a bitbake target is refused while a
                # bitbake process runs, whatever its build directory.
                (root / "fake/bin").mkdir(parents=True)
                # No exec: the process must keep its .../bin/bitbake command line.
                (root / "fake/bin/bitbake").write_text("#!/bin/sh\nsleep 30\n")
                (root / "fake/bin/bitbake").chmod(0o755)
                fake = subprocess.Popen([str(root / "fake/bin/bitbake")])
                time.sleep(0.2)
                refused = start("busy", "dev")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("one build at a time", refused.stderr)
                fake.terminate()
                fake.wait()
                fake = None
                # Keep this first pane so the tmux server persists with an
                # earlier client's settings while the next launch changes them.
                env["IOTGW_ENABLE_OTBR"] = "0"
                run = launch("fail")
                self.assertEqual(
                    finish(run), 2
                )  # make's status, not the recipe shell's 7
                self.assertEqual(state(run), "failed")
                self.assertEqual(
                    wait(run),
                    (
                        1,
                        json.loads(
                            subprocess.check_output(
                                [sys.executable, str(LAUNCHER), "status", str(run)],
                                text=True,
                            )
                        ),
                    ),
                )
                meta = json.loads((run / "run.json").read_text())
                self.assertEqual(meta["build_dir"], str(root / "build"))
                self.assertIn("dirty", meta["source"])
                env["IOTGW_ENABLE_OTBR"] = "1"
                run = launch("ok")
                code, out = wait(run)
                self.assertEqual((code, out["state"]), (0, "succeeded"))
                self.assertEqual(finish(run), 0)
                self.assertEqual(state(run), "succeeded")
                deadline = time.monotonic() + 5
                while "LAST OUTPUT" not in (run / "terminal.log").read_text():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                self.assertIn("FIRST OUTPUT", (run / "terminal.log").read_text())
                run = launch("slow")
                self.assertEqual(state(run), "running")
                code, out = wait(run, "--timeout", "0.3")
                self.assertEqual(
                    (code, out["state"], out.get("timeout")), (3, "running", True)
                )
                launch("ok", success=False)
                self.assertEqual(finish(run), 0)  # survives launcher process exit
                # Ctrl-C reaches make, not the supervisor: recorded, and reported
                # as an interruption rather than a build failure.
                run = launch("hold")
                deadline = time.monotonic() + 5
                while not (run / "started.json").exists():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                time.sleep(0.5)
                subprocess.run(
                    ["tmux", "-L", SOCKET, "send-keys", "-t", sessions[-1], "C-c"],
                    check=True,
                )
                # make dies by SIGINT (-2), or exits 2 when it reaps the
                # interrupted child first; either is an interruption.
                self.assertIn(
                    finish(run), (-2, 2), (run / "terminal.log").read_text()[-2000:]
                )
                self.assertEqual(state(run), "interrupted")
                self.assertEqual(wait(run)[0], 2)
                run = launch("hold")
                subprocess.run(
                    ["tmux", "-L", SOCKET, "kill-session", "-t", sessions[-1]],
                    check=True,
                )
                self.assertEqual(state(run), "unknown/interrupted")
                # A vanished session without result.json is never success.
                self.assertEqual(
                    wait(run, "--timeout", "5"), (2, {"state": "unknown/interrupted"})
                )
            finally:
                if fake:
                    fake.kill()
                for session in sessions:
                    subprocess.run(
                        ["tmux", "-L", SOCKET, "kill-session", "-t", session],
                        capture_output=True,
                    )

    def test_host_lock(self):
        """One BitBake build per host across worktrees, decided by the runners' host
        lock: the process check alone races (both launches can pass it before either
        build starts BitBake)."""
        # The process check is host-wide by design, so a real build refuses
        # every launch here before the lock under test is reached.
        busy = load_launcher().running_builds()
        if busy:
            self.skipTest("a real bitbake/kas process is running: " + busy[0][:80])
        with tempfile.TemporaryDirectory(prefix="agent build host ") as tmp:
            base = Path(tmp)
            roots = []
            for name in ("one", "two"):
                root = base / name
                root.mkdir()
                (root / "Makefile").write_text(
                    "parse:\n\t@sleep 3\n" "dev:\n\t@true\n" "notabuild:\n\t@true\n"
                )
                roots.append(root)
            env = dict(os.environ, IOTGW_AGENT_BUILD_HOST_LOCK=str(base / "host.lock"))
            for key in ("KAS_BUILD_DIR", "KAS_WORK_DIR"):
                env.pop(key, None)
            sessions = []

            def start(root, target):
                result = subprocess.run(
                    [
                        sys.executable,
                        str(LAUNCHER),
                        "start",
                        "--worktree",
                        str(root),
                        target,
                        "--",
                        target,
                    ],
                    env=env,
                    text=True,
                    capture_output=True,
                )
                runs = sorted(
                    load_launcher().runs_dir(root).iterdir(),
                    key=lambda p: p.stat().st_mtime_ns,
                )
                sessions.append(
                    json.loads((runs[-1] / "run.json").read_text())["session"]
                )
                return result, runs[-1]

            def finish(run):
                deadline = time.monotonic() + 15
                while not (run / "result.json").exists():
                    self.assertLess(time.monotonic(), deadline, str(run))
                    time.sleep(0.05)
                return json.loads((run / "result.json").read_text())["exit_code"]

            try:
                first, run_a = start(roots[0], "parse")
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertEqual(
                    json.loads((run_a / "run.json").read_text())["host_lock"],
                    str(base / "host.lock"),
                )
                second, _ = start(roots[1], "dev")
                self.assertNotEqual(second.returncode, 0)
                self.assertIn("one build at a time", second.stderr)
                other, run_c = start(
                    roots[1], "notabuild"
                )  # not a BitBake target: no host lock
                self.assertEqual(other.returncode, 0, other.stderr)
                self.assertIsNone(
                    json.loads((run_c / "run.json").read_text())["host_lock"]
                )
                self.assertEqual(finish(run_a), 0)
                again, run_b = start(roots[1], "dev")
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(finish(run_b), 0)
            finally:
                for session in sessions:
                    subprocess.run(
                        ["tmux", "-L", SOCKET, "kill-session", "-t", session],
                        capture_output=True,
                    )


def load_launcher():
    spec = importlib.util.spec_from_file_location("agent_build", LAUNCHER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StopListPruneTest(unittest.TestCase):
    """stop, list and prune against real sessions on this test's own socket."""

    def test_stop_list_prune(self):
        with tempfile.TemporaryDirectory(prefix="agent build stop ") as tmp:
            root = Path(tmp)
            (root / "Makefile").write_text(
                "ok:\n\t@true\n"
                "hold:\n\t@sleep 30\n"
                # Outlives the first Ctrl-C, as BitBake does while tasks finish.
                "stubborn:\n\t@trap '' INT; python3 stubborn.py\n"
            )
            (root / "stubborn.py").write_text(
                "import signal, sys, time\n"
                "seen = []\n"
                "def interrupt(*_):\n"
                "    seen.append(1)\n"
                "    if len(seen) >= 2:\n"
                "        sys.exit(3)\n"
                "signal.signal(signal.SIGINT, interrupt)\n"
                "while True:\n"
                "    time.sleep(0.1)\n"
            )
            env = dict(os.environ)
            env.pop("KAS_WORK_DIR", None)

            def tool(*args):
                return subprocess.run(
                    [sys.executable, str(LAUNCHER), *args],
                    env=env,
                    text=True,
                    capture_output=True,
                )

            def launch(topic, target):
                # A build directory per run, so runs can overlap.
                env["KAS_BUILD_DIR"] = str(root / "build" / topic)
                result = tool("start", "--worktree", str(root), topic, "--", target)
                self.assertEqual(result.returncode, 0, result.stderr)
                run = Path(result.stdout.splitlines()[0].removeprefix("Run: "))
                self.wait_until((run / "started.json").exists)
                time.sleep(0.5)
                return run

            def meta(run):
                return json.loads((run / "run.json").read_text())

            def finish(run):
                self.wait_until((run / "result.json").exists)
                return json.loads((run / "result.json").read_text())

            def state(run):
                return json.loads(tool("status", str(run)).stdout)["state"]

            def has_session(run):
                name = "=" + meta(run)["session"]
                return tmux("has-session", "-t", name).returncode == 0

            bystander = launch("bystander", "hold")
            run = launch("stopped", "hold")
            self.assertNotEqual(tool("stop", str(run)).returncode, 0)  # no --reason
            stopped = tool(
                "stop", "--reason", "wrong image", "--by", "tester", str(run)
            )
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            result = finish(run)
            self.assertEqual(
                (result["kind"], result["interrupted"]), ("interrupted", True)
            )
            sent = result["stop"]["interrupts"]
            self.assertEqual(
                [(i["reason"], i["by"]) for i in sent], [("wrong image", "tester")]
            )
            self.assertNotEqual(
                tool("stop", "--reason", "again", str(run)).returncode, 0
            )
            self.assertEqual(state(bystander), "running")

            # One stop per run; the second Ctrl-C is the operator's.
            run = launch("stubborn", "stubborn")
            self.assertEqual(tool("stop", "--reason", "first", str(run)).returncode, 0)
            self.wait_until((run / "interrupt-seen").exists)
            self.assertEqual(state(run), "running")
            self.assertNotEqual(
                tool("stop", "--reason", "second", str(run)).returncode, 0
            )
            tmux("send-keys", "-t", meta(run)["pane"], "C-c")
            result = finish(run)
            self.assertEqual(
                [i["reason"] for i in result["stop"]["interrupts"]], ["first"]
            )

            # After a Ctrl-C typed in the pane, stop would be the second one.
            run = launch("typed", "stubborn")
            tmux("send-keys", "-t", meta(run)["pane"], "C-c")
            self.wait_until((run / "interrupt-seen").exists)
            refused = tool("stop", "--reason", "late", str(run))
            self.assertIn("already", refused.stderr)
            self.assertFalse((run / "stop-request.json").exists())
            tmux("send-keys", "-t", meta(run)["pane"], "C-c")
            self.assertNotIn("stop", finish(run))

            done = launch("done", "ok")
            self.assertEqual(finish(done)["kind"], "ok")
            rows = json.loads(tool("list", "--worktree", str(root), "--json").stdout)
            self.assertEqual(rows, sorted(rows, key=lambda r: r["run"], reverse=True))
            states = {r["run"]: (r["state"], r["target"]) for r in rows}
            self.assertEqual(states[bystander.name], ("running", "hold"))
            self.assertEqual(states[done.name], ("succeeded", "ok"))
            self.assertEqual(
                len(
                    tool(
                        "list", "--worktree", str(root), "--limit", "1"
                    ).stdout.splitlines()
                ),
                2,
            )

            # prune closes finished sessions only, whatever checkout started them.
            dry = json.loads(tool("prune", "--dry-run").stdout)
            self.assertTrue(has_session(done))
            pruned = json.loads(tool("prune").stdout)
            self.assertEqual(dry["closed"], pruned["closed"])
            self.assertIn(str(done), [c["run"] for c in pruned["closed"]])
            self.assertFalse(has_session(done))
            self.assertEqual(
                state(done), "succeeded"
            )  # the record outlives the session
            kept = {k["session"]: k["reason"] for k in pruned["kept"]}
            self.assertEqual(kept[meta(bystander)["session"]], "running")
            self.assertEqual(state(bystander), "running")

    def wait_until(self, condition, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)


def tmux(*args):
    return subprocess.run(["tmux", "-L", SOCKET, *args], capture_output=True, text=True)


class WorktreeDirsTest(unittest.TestCase):
    def test_a_linked_worktree_ignores_inherited_kas_dirs(self):
        """env.sh, make and the launcher all pin the directories to the worktree."""
        repo = LAUNCHER.parents[2]
        with tempfile.TemporaryDirectory(prefix="agent-build-worktree-") as tmp:
            for kind in ("linked", "main"):
                root = Path(tmp).resolve() / kind
                (root / "scripts").mkdir(parents=True)
                for name in ("Makefile", "scripts/env.sh"):
                    (root / name).write_bytes((repo / name).read_bytes())
                if kind == "linked":
                    (root / ".git").write_text("gitdir: /nonexistent\n")
                else:
                    (root / ".git").mkdir()
                other = Path(tmp).resolve() / "other"
                env = dict(
                    os.environ,
                    KAS_WORK_DIR=str(other / ".kas"),
                    KAS_BUILD_DIR=str(other / "build"),
                )
                base = root if kind == "linked" else other
                expected = [str(base / ".kas"), str(base / "build")]
                show = 'printf "%s\\n" "$KAS_WORK_DIR" "$KAS_BUILD_DIR"'
                sourced = subprocess.check_output(
                    [
                        "bash",
                        "-c",
                        f'. "$1/scripts/env.sh" >/dev/null; {show}',
                        "_",
                        str(root),
                    ],
                    env=env,
                    text=True,
                )
                (root / "show.mk").write_text(
                    "include Makefile\nshow:\n\t@" + show.replace("$", "$$") + "\n"
                )
                made = subprocess.check_output(
                    [
                        "make",
                        "-s",
                        "--no-print-directory",
                        "-C",
                        str(root),
                        "-f",
                        "show.mk",
                        "show",
                    ],
                    env=env,
                    text=True,
                )
                with self.subTest(kind=kind):
                    self.assertEqual(sourced.splitlines(), expected)
                    self.assertEqual(made.splitlines(), expected)
            linked = Path(tmp).resolve() / "linked"
            (linked / "Makefile").write_text("ok:\n\t@true\n")
            result = subprocess.run(
                [
                    sys.executable,
                    str(LAUNCHER),
                    "start",
                    "--worktree",
                    str(linked),
                    "t",
                    "--",
                    "ok",
                ],
                env=env,
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            (run,) = load_launcher().runs_dir(linked).iterdir()
            meta = json.loads((run / "run.json").read_text())
            self.assertEqual(meta["build_dir"], str(linked / "build"))
            self.assertEqual(meta["environment"]["KAS_WORK_DIR"], str(linked / ".kas"))
            deadline = time.monotonic() + 10
            while not (run / "result.json").exists():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)


KAS_ERROR = "2026-11-24 20:30:45 - ERROR    - Command \"/bin/sh -c 'bitbake x'\" failed with error 1"


class StatusUnitTest(unittest.TestCase):
    """status_of/wait/stop and the log parsers without tmux: the lookup is stubbed."""

    def setUp(self):
        self.ab = load_launcher()
        tmp = tempfile.TemporaryDirectory(prefix="agent build unit ")
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        self.meta()
        (self.run_dir / "started.json").write_text("{}")
        self.sent = []

    def meta(self, **extra):
        (self.run_dir / "run.json").write_text(
            json.dumps({"session": "build-none", **extra})
        )

    def panes(self, rows):
        def fake(*args, **_):
            if args[0] == "send-keys":
                self.sent.append(args)
            return rows

        self.ab.tmux = fake

    def no_session(self):
        def fake(*_, **__):
            raise subprocess.CalledProcessError(1, "tmux")

        self.ab.tmux = fake

    def test_result_written_before_pane_dies_is_the_outcome(self):
        def fake(*_, **__):
            # The runner finishes between the result check and the pane check.
            (self.run_dir / "result.json").write_text(
                json.dumps({"exit_code": 0, "finished": "t"})
            )
            raise subprocess.CalledProcessError(1, "tmux")

        self.ab.tmux = fake
        self.assertEqual(self.ab.status_of(self.run_dir)["state"], "succeeded")

    def test_interrupt_seen_by_the_supervisor_is_the_outcome(self):
        # Any exit after a Ctrl-C the supervisor recorded is interrupted, even a
        # zero one: a run that was cut short is never reported as succeeded.
        for result, state, kind in (
            ({"exit_code": 2, "interrupted": True}, "interrupted", "interrupted"),
            ({"exit_code": 0, "interrupted": True}, "interrupted", "interrupted"),
            ({"exit_code": -2}, "interrupted", "interrupted"),
            ({"exit_code": 2}, "failed", "unknown"),
            ({"exit_code": 0}, "succeeded", "ok"),
        ):
            with self.subTest(result=result):
                (self.run_dir / "result.json").write_text(
                    json.dumps({"finished": "t", **result})
                )
                got = self.ab.result_state(self.run_dir)
                self.assertEqual((got["state"], got["kind"]), (state, kind))

    def test_missing_session_without_result_is_unknown(self):
        self.no_session()
        self.assertEqual(
            self.ab.status_of(self.run_dir), {"state": "unknown/interrupted"}
        )
        self.assertEqual(self.ab.wait(self.run_dir, timeout=1, interval=0.01), 2)

    def test_missing_run_json_is_unknown(self):
        (self.run_dir / "run.json").unlink()
        self.assertEqual(self.ab.wait(self.run_dir, timeout=1, interval=0.01), 2)

    def test_a_split_pane_neither_hides_a_dead_build_nor_gets_the_interrupt(self):
        self.meta(pane="%7")
        for rows in ("%7 1\n%3 0", "%3 0"):
            self.panes(rows)
            self.assertEqual(
                self.ab.status_of(self.run_dir), {"state": "unknown/interrupted"}
            )
        self.panes("%3 0\n%7 0")
        self.assertEqual(self.ab.status_of(self.run_dir)["state"], "running")
        self.ab.stop(self.run_dir, "why", "tester")
        self.assertEqual(self.sent, [("send-keys", "-t", "%7", "C-c")])

    def test_stop_refuses_two_panes_without_a_recorded_one(self):
        self.panes("%1 0\n%2 0")
        with self.assertRaisesRegex(RuntimeError, "build pane"):
            self.ab.stop(self.run_dir, "why", "tester")
        self.assertEqual(self.sent, [])
        self.assertFalse((self.run_dir / "stop-request.json").exists())

    def test_running_reports_progress(self):
        self.panes("%1 0")
        (self.run_dir / "terminal.log").write_bytes(
            b"Currently  2 running tasks (10 of 20)\r\n0: a-1.0-r0 do_compile - 1s (pid 1)\r\n"
            b"Currently  2 running tasks (663 of 884)  75% |###  |\r\n"
            b"\x1b[32m0: \x1b]8;;file:///x\x1b\\b-2.0-r0\x1b]8;;\x1b\\ do_fetch - 22m (pid 2)\x1b[0m\r\n"
            b"1: c-3.0-r0 do_compile - 5s (pid 3)\r\n"
            b"Setscene tasks: 5 of 5\r\n"
        )
        state = self.ab.status_of(self.run_dir)
        self.assertEqual(state["state"], "running")
        self.assertEqual(
            state["progress"],
            {
                "phase": "running",
                "running": 2,
                "task": 663,
                "of": 884,
                "tasks": [
                    "b-2.0-r0 do_fetch - 22m (pid 2)",
                    "c-3.0-r0 do_compile - 5s (pid 3)",
                ],
            },
        )
        self.assertEqual(self.ab.wait(self.run_dir, timeout=0.05, interval=0.01), 3)

    def test_a_failed_task_is_reported_while_the_run_goes_on(self):
        self.panes("%1 0")
        log = self.run_dir / "terminal.log"
        log.write_bytes(b"Currently  1 running tasks (3 of 9)\r\n")
        self.assertNotIn("failed_tasks", self.ab.status_of(self.run_dir))

        def wait(first_failure):
            return self.ab.wait(
                self.run_dir,
                timeout=0.03,
                interval=0.01,
                first_failure=first_failure,
            )

        self.assertEqual(wait(True), 3)
        # Two failures interleaved, with the colour and cursor codes of a real
        # terminal; the third names no log.
        with log.open("ab") as fh:
            for line in (
                b"ERROR\x1b[0m: \x1b[31mLogfile of failure stored in: /w/a/1.0/temp/log.do_package.7",
                b"ERROR\x1b[0m: \x1b[31mLogfile of failure stored in: /w/b-x/2/temp/log.do_package.8",
                b"\x1b[11A\x1b[JERROR\x1b[0m: \x1b[31mTask (/l/a_1.0.bb:do_package) failed with exit code '1'",
                b"ERROR\x1b[0m: Task (/l/b-x_2.bb:do_package) failed with exit code '1'",
                b"ERROR\x1b[0m: Task (/l/c_3.bb:do_fetch) failed with exit code '1'",
                b"Waiting for 1 running task to finish:",
            ):
                fh.write(b"\x1b[1;31m" + line + b"\x1b[0m\r\n")
        state = self.ab.status_of(self.run_dir)
        self.assertEqual(state["state"], "running")
        self.assertEqual(
            state["failed_tasks"],
            [
                {
                    "task": "/l/a_1.0.bb:do_package",
                    "log": "/w/a/1.0/temp/log.do_package.7",
                },
                {
                    "task": "/l/b-x_2.bb:do_package",
                    "log": "/w/b-x/2/temp/log.do_package.8",
                },
                {"task": "/l/c_3.bb:do_fetch", "log": None},
            ],
        )
        self.assertEqual(wait(True), 4)
        self.assertEqual(wait(False), 3)
        # A finished run keeps its own exit code.
        (self.run_dir / "result.json").write_text(
            json.dumps({"exit_code": 2, "finished": "t"})
        )
        self.assertEqual(wait(True), 1)

    def test_progress_shows_the_shutdown(self):
        log = self.run_dir / "terminal.log"
        log.write_text(
            "Currently  1 running tasks (3 of 9)\n0: a-1.0-r0 do_compile - 1s (pid 1)\n"
            "Keyboard Interrupt, closing down...\n"
        )
        self.assertEqual(self.ab.progress(log)["phase"], "shutting-down")
        with log.open("a") as fh:
            fh.write(
                "Waiting for 1 running task to finish:\n"
                "0: a-1.0-r0 do_compile - 9s (pid 1)  99% |### |\n"
            )
        self.assertEqual(
            self.ab.progress(log),
            {
                "phase": "shutting-down",
                "running": 1,
                "tasks": ["a-1.0-r0 do_compile - 9s (pid 1)"],
            },
        )

    def test_failure_kinds(self):
        def summary(*lines, code=2, interrupted=False):
            return self.ab.summarise_lines(list(lines), code, interrupted)

        ok = "NOTE: Tasks Summary: Attempted 9 tasks of which 3 didn't need to be rerun and all succeeded."
        make = "make: *** [Makefile:156: bundle] Error 1"
        got = summary(
            "ERROR: Task (/l/a_1.0.bb:do_compile) failed with exit code '1'",
            "Summary: 1 task failed:",
            "  /l/a_1.0.bb:do_compile",
            "    log: /w/temp/log.do_compile.12",
            KAS_ERROR,
            make,
        )
        self.assertEqual(got["kind"], "task-failure")
        self.assertEqual(
            got["failed_tasks"],
            [{"task": "/l/a_1.0.bb:do_compile", "log": "/w/temp/log.do_compile.12"}],
        )
        self.assertEqual(got["make_error"], make)
        # BitBake says "all succeeded" in both of these.
        disk = 'ERROR: No new tasks can be executed since the disk space monitor action is "STOPTASKS"!'
        self.assertEqual(summary(disk, ok, KAS_ERROR, make)["kind"], "disk-space")
        self.assertEqual(summary(ok, make)["kind"], "gate-failure")
        self.assertEqual(
            summary("Keyboard Interrupt, closing down...", make)["kind"], "interrupted"
        )
        self.assertEqual(summary(KAS_ERROR, make)["kind"], "unknown")
        # A log cut before the closing summary still names the task.
        got = summary("ERROR: Task (/l/a_1.0.bb:do_compile) failed with exit code '1'")
        self.assertEqual(
            got["failed_tasks"], [{"task": "/l/a_1.0.bb:do_compile", "log": None}]
        )


if __name__ == "__main__":
    unittest.main()
