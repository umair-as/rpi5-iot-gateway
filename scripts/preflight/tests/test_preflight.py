"""Tests for preflight.py path mapping and build-directory guard. No BitBake."""

import fcntl
import importlib.util
import os
import pathlib
import re
import subprocess

import pytest

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("preflight", HERE.parent / "preflight.py")
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)

L = "meta-iot-gateway/"


@pytest.fixture(autouse=True)
def own_host_lock(tmp_path, monkeypatch):
    """Never the real host lock: a build may hold it while these tests run."""
    lock = tmp_path / "host.lock"
    monkeypatch.setenv("IOTGW_AGENT_BUILD_HOST_LOCK", str(lock))
    return lock


@pytest.mark.parametrize("path, expected", [
    (L + "recipes-security/refpolicy/files/policy/iotgw.te", {"selinux-policy", "refpolicy-compile"}),
    ("scripts/selinux/policy-raw-type-check.py", {"selinux-policy"}),
    (L + "recipes-kernel/linux/files/fragments/desktop.cfg", {"kernel-fragment-gate", "kernel-configure"}),
    (L + "classes/iotgw-kernel-fragments.bbclass", {"kernel-fragment-gate", "kernel-configure", "parse"}),
    (L + "recipes-ota/rauc/files/bundle-hooks-fit.sh", {"boot-scripts", "recipe-patch"}),
    (L + "recipes-ota/iotgw-boot-guard/files/iotgw-fit-anchor.sh", {"boot-scripts", "recipe-patch"}),
    (L + "recipes-security/iotgw-firewall/files/nftables.conf", {"boot-scripts", "recipe-patch", "parse"}),
    (L + "classes/iotgw-rootfs.bbclass", {"selinux-policy", "parse"}),
    (L + "scripts/slot_fits.py", {"sign-fit"}),
    ("scripts/fit-signing/tests/conftest.py", {"sign-fit", "boot-scripts"}),
    ("scripts/agent-build/agent-build.py", {"agent-build"}),
    ("scripts/run-target-checks.sh", {"host-tools"}),
    ("scripts/deepx/dxm1-push-model.sh", {"host-tools"}),
    ("scripts/selinux/policy-trial.sh", {"selinux-policy", "host-tools"}),
    ("scripts/hooks/commit-msg", {"tooling"}),
    ("Makefile", {"tooling"}),
    (L + "conf/distro/iotgw.conf", {"parse"}),
    ("kas/desktop.yml", {"parse"}),
    ("rpi5.yml", {"parse"}),
    (L + "recipes-core/images/iot-gw-image-dev.bb", {"parse"}),
    ("docs/SELINUX.md", set()),
])
def test_classify(path, expected):
    assert pf.classify(path) == expected


def test_every_make_test_directory_selects_its_suite():
    mk = (pf.REPO / "Makefile").read_text()
    found = re.findall(r"^TEST_([a-z-]+)\s*:=(.*)$", mk, re.MULTILINE)
    suites = re.search(r"^TEST_SUITES\s*:=(.*)$", mk, re.MULTILINE).group(1).split()
    assert sorted(s for s, _ in found) == sorted(suites)
    for suite, dirs in found:
        for d in dirs.split():
            argvs = [cmd for k in pf.classify(d + "test_x.py") for cmd in pf.CHECKS[k].cmds]
            assert ("make", "--no-print-directory", "test", f"SUITE={suite}") in argvs, d


def test_recipe_names_from_bbappend_and_packagegroups_skipped():
    assert "rauc" in pf.recipe_names(L + "recipes-ota/rauc/files/x")
    assert pf.recipe_names(L + "recipes-core/packagegroups/packagegroup-iot-gw-base.bb") == set()
    assert pf.recipe_names(L + "recipes-kernel/linux/files/0001.patch") == set()


def test_no_image_or_bundle_recipe_gets_do_patch():
    """Their do_unpack or rootfs depends on built images: -c patch is no quick check."""
    builds_images = re.compile(r"^inherit\b.*\b(bundle|image|core-image)\b", re.MULTILINE)
    layer = pf.REPO / L
    sources = [f for ext in ("bb", "inc") for f in layer.glob(f"recipes-*/*/*.{ext}")]
    dirs = {f.parent for f in sources if builds_images.search(f.read_text())}
    # An OCI image recipe has no such dependency before do_patch.
    dirs.discard(layer / "recipes-connectivity/otbr")
    assert layer / "recipes-ota/bundles" in dirs
    for d in dirs:
        assert pf.recipe_names(f"{d.relative_to(pf.REPO)}/x") == set(), d


def test_targeted_task_drops_parse(capsys):
    pf.main(["--plan", "--paths", L + "conf/distro/iotgw.conf",
             L + "recipes-security/refpolicy/files/policy/iotgw.te"])
    out = capsys.readouterr().out
    assert "refpolicy-compile" in out and "] parse " not in out


def test_build_dir_busy(tmp_path, monkeypatch):
    monkeypatch.setenv("KAS_BUILD_DIR", str(tmp_path))
    assert pf.build_dir_busy() is None
    # A lock file left behind by a finished build does not count as busy.
    for name in (".agent-build.lock", "bitbake.lock"):
        (tmp_path / name).touch()
    assert pf.build_dir_busy() is None
    for name, word in ((".agent-build.lock", "agent-build"), ("bitbake.lock", "BitBake")):
        with (tmp_path / name).open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            # flock is per open file description: a second open() conflicts.
            assert word in pf.build_dir_busy()
        assert pf.build_dir_busy() is None


def test_bitbake_tier_refused_when_busy(tmp_path, monkeypatch):
    monkeypatch.setenv("KAS_BUILD_DIR", str(tmp_path))
    ran = []
    monkeypatch.setattr(pf, "run", lambda argv, **_: ran.append(argv) or 0)
    with (tmp_path / "bitbake.lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        rc = pf.main(["--bitbake", "--paths", L + "conf/distro/iotgw.conf"])
    assert rc == 3
    assert not any("parse" in a for argv in ran for a in argv)


def test_bitbake_tier_refused_while_the_host_lock_is_held(own_host_lock, monkeypatch, capsys):
    monkeypatch.setattr(pf, "build_dir_busy", lambda: None)
    ran = []
    monkeypatch.setattr(pf, "run", lambda argv, **_: ran.append(argv) or 0)
    with pf.acquire_host_lock(own_host_lock):
        assert pf.main(["--bitbake", "--paths", L + "conf/distro/iotgw.conf"]) == 3
    assert "host lock" in capsys.readouterr().err
    assert not ran
    assert pf.main(["--bitbake", "--paths", L + "conf/distro/iotgw.conf"]) == 0
    assert ran


def test_bitbake_tier_holds_the_host_lock_while_its_tasks_run(own_host_lock, monkeypatch):
    monkeypatch.setattr(pf, "build_dir_busy", lambda: None)
    held = []
    monkeypatch.setattr(pf, "run", lambda argv, **_: held.append(pf.lock_held(own_host_lock)) or 0)
    assert pf.main(["--bitbake", "--paths", L + "conf/distro/iotgw.conf"]) == 0
    assert held and all(held)
    assert not pf.lock_held(own_host_lock)


def test_host_lock_path_does_not_follow_the_session_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("IOTGW_AGENT_BUILD_HOST_LOCK")
    default = pf.host_lock_path()
    for name in ("XDG_RUNTIME_DIR", "HOME", "TMPDIR"):
        monkeypatch.setenv(name, str(tmp_path / name))
    assert pf.host_lock_path() == default


def test_changed_paths_default_base_is_the_merge_base(tmp_path, monkeypatch):
    """A branch whose work is committed still has changed paths."""
    env = dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )

    def git(*args):
        subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            env=env,
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    (tmp_path / "a").write_text("a")
    git("add", "a")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "topic")
    (tmp_path / "committed").write_text("c")
    git("add", "committed")
    git("commit", "-q", "-m", "topic")
    (tmp_path / "a").write_text("modified")
    (tmp_path / "untracked").write_text("u")
    for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
        monkeypatch.setenv(k, env[k])
    monkeypatch.setattr(pf, "REPO", tmp_path)
    assert pf.changed_paths(None) == ["a", "committed", "untracked"]


def test_no_changed_paths_warns(monkeypatch, capsys):
    monkeypatch.setattr(pf, "changed_paths", lambda base: [])
    assert pf.main(["--plan"]) == 0
    assert "WARNING: no changed paths" in capsys.readouterr().out


def test_recipe_patch_runs_desktop_only_recipes_in_the_desktop_stack(capsys, monkeypatch):
    monkeypatch.setattr(pf, "build_dir_busy", lambda: None)
    ran = []
    monkeypatch.setattr(pf, "run", lambda argv, **_: ran.append(tuple(argv)) or 0)
    d = L + "recipes-support/iotgw-deepx/files/x"
    assert pf.main(["--bitbake", "--paths", d]) == 0
    desktop = [a for a in ran if len(a) > 2]
    dev = [a for a in ran if len(a) == 2]
    assert desktop and desktop[0][2] == "desktop" and "iotgw-dx-demo" in desktop[0][1]
    assert dev and all("iotgw-dx-demo " not in a[1] + " " for a in dev)
    assert "iotgw-dx-demo-probe" in dev[0][1]
