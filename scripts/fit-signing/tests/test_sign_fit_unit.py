"""Unit tests for sign_fit.py — exercise argparse, profile loading,
and validation paths without needing SoftHSM or any signing token.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import textwrap
import types

import pytest

from conftest import SIGN_FIT_PY, run_sign_fit, skip_or_fail_missing

# sign_fit.py runs its venv re-exec inside main(), not at import time, so its
# helper functions can be imported and unit-tested directly.
sys.path.insert(0, str(SIGN_FIT_PY.parent))
import sign_fit  # noqa: E402


def test_help_prints_subcommands():
    r = run_sign_fit("--help")
    assert "sign-fit" in r.stdout
    assert "sign-slot-fits" in r.stdout
    assert "sign-bootfiles" not in r.stdout
    assert "verify" in r.stdout
    assert "print-profile" in r.stdout


def test_print_profile_yubikey(tmp_path):
    r = run_sign_fit("print-profile", "--profile", "yubikey-9a")
    assert r.returncode == 0
    assert "yubikey-9a" in r.stdout
    assert "iotgw-fit-yk-2027" in r.stdout
    assert "pkcs11:object=Private%20key%20for%20PIV%20Authentication" in r.stdout


def test_print_profile_softhsm(tmp_path):
    r = run_sign_fit("print-profile", "--profile", "softhsm-dev")
    assert r.returncode == 0
    assert "softhsm-dev" in r.stdout
    assert "iotgw-fit-softhsm-dev" in r.stdout
    assert "pkcs11:object=iotgw-fit-softhsm-dev" in r.stdout


def test_print_profile_custom_config(tmp_path):
    cfg = tmp_path / "custom.yml"
    cfg.write_text(
        textwrap.dedent(
            """\
            fit_signing_profiles:
              custom:
                key_name_hint: "custom-hint"
                uri: "pkcs11:object=custom-label"
                engine_conf: "/tmp/does-not-need-to-exist.cnf"
                pkcs11_module: "/tmp/pkcs11.so"
                signer_alias: "SOFTHSM-DEV"
            """
        )
    )
    r = run_sign_fit("print-profile", "--profile", "custom", "--profile-config", str(cfg))
    assert r.returncode == 0
    assert "custom-hint" in r.stdout
    assert "custom-label" in r.stdout
    assert "/tmp/pkcs11.so" in r.stdout
    assert "SOFTHSM-DEV" in r.stdout


def _built_profile(name, config_path, engine_conf_override=None):
    return sign_fit.build_profile(
        name=name,
        config_path=config_path,
        key_name_hint_override=None,
        uri_override=None,
        engine_conf_override=engine_conf_override,
        pkcs11_module_override=None,
        signer_alias_override=None,
    )


def test_relative_engine_conf_resolves_against_repo_root(tmp_path, monkeypatch):
    """The committed keys/dev/... engine_conf must not depend on the cwd."""
    monkeypatch.chdir(tmp_path)
    p = _built_profile("softhsm-dev", sign_fit.DEFAULT_PROFILE_CONFIG)
    assert p.engine_conf == sign_fit.REPO_ROOT / "keys/dev/softhsm/fit/openssl-engine.cnf"
    assert p.engine_conf.is_absolute()


def test_absolute_and_override_engine_conf_unchanged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "p.yml"
    cfg.write_text(
        'fit_signing_profiles:\n  abs:\n    key_name_hint: "h"\n'
        '    uri: "pkcs11:object=x"\n    engine_conf: "/etc/engine.cnf"\n'
    )
    assert _built_profile("abs", cfg).engine_conf == pathlib.Path("/etc/engine.cnf")
    # An explicit --engine-conf keeps its meaning: relative to the cwd.
    p = _built_profile("abs", cfg, engine_conf_override="local.cnf")
    assert p.engine_conf == pathlib.Path("local.cnf")


def test_display_engine_conf_omits_repo_root(tmp_path, monkeypatch):
    """Summary/provenance record the repo-relative path, not the checkout's."""
    monkeypatch.chdir(tmp_path)
    p = _built_profile("softhsm-dev", sign_fit.DEFAULT_PROFILE_CONFIG)
    assert sign_fit.display_engine_conf(p.engine_conf) == "keys/dev/softhsm/fit/openssl-engine.cnf"
    cfg = tmp_path / "p.yml"
    cfg.write_text(
        'fit_signing_profiles:\n  abs:\n    key_name_hint: "h"\n'
        '    uri: "pkcs11:object=x"\n    engine_conf: "/etc/engine.cnf"\n'
    )
    assert sign_fit.display_engine_conf(_built_profile("abs", cfg).engine_conf) == "/etc/engine.cnf"
    p = _built_profile("abs", cfg, engine_conf_override="local.cnf")
    assert sign_fit.display_engine_conf(p.engine_conf) == "local.cnf"


def test_provenance_records_repo_relative_engine_conf(fixture_fit, tmp_path):
    out = tmp_path / "signing-result.json"
    r = run_sign_fit(
        "sign-fit", "--fit", str(fixture_fit), "--profile", "softhsm-dev",
        "--rewrite-only", "--provenance", str(out), check=False,
    )
    assert r.returncode == 0, f"stderr: {r.stderr}\nstdout: {r.stdout}"
    data = json.loads(out.read_text())
    assert data["key"]["engine_conf"] == "keys/dev/softhsm/fit/openssl-engine.cnf"
    assert str(sign_fit.REPO_ROOT) not in out.read_text() + r.stdout


def test_unknown_profile_is_fatal():
    r = run_sign_fit("print-profile", "--profile", "does-not-exist", check=False)
    assert r.returncode == 1
    assert "unknown profile" in r.stderr


def test_explicit_overrides_without_profile(tmp_path):
    """--key-name-hint + --uri + --engine-conf can replace --profile."""
    r = run_sign_fit(
        "print-profile",
        "--key-name-hint", "manual-hint",
        "--uri", "pkcs11:object=manual",
        "--engine-conf", "/tmp/none.cnf",
    )
    assert r.returncode == 0
    assert "manual-hint" in r.stdout
    assert "pkcs11:object=manual" in r.stdout


def test_missing_explicit_overrides_is_fatal():
    """No --profile and incomplete overrides should fail clearly."""
    r = run_sign_fit("print-profile", "--key-name-hint", "x", check=False)
    assert r.returncode == 1
    assert "--profile" in r.stderr or "required" in r.stderr


def test_uri_without_object_rejected(tmp_path, fixture_fit):
    """sign-fit must reject URIs without object= (mkimage URI synthesis trap)."""
    r = run_sign_fit(
        "sign-fit",
        "--fit", str(fixture_fit),
        "--key-name-hint", "test-key",
        "--uri", "pkcs11:id=%01;type=private",  # missing object=
        "--engine-conf", "/tmp/none.cnf",
        check=False,
    )
    assert r.returncode == 1
    assert "object=" in r.stderr


def test_non_pkcs11_uri_rejected(fixture_fit):
    r = run_sign_fit(
        "sign-fit",
        "--fit", str(fixture_fit),
        "--key-name-hint", "test-key",
        "--uri", "file:///some/path?object=x",
        "--engine-conf", "/tmp/none.cnf",
        check=False,
    )
    assert r.returncode == 1
    assert "pkcs11:" in r.stderr


def test_rewrite_only_mutates_fit(fixture_fit, tmp_path):
    """--rewrite-only should change the FIT's key-name-hint but not sign."""
    new_hint = "rewritten-hint"
    # Use rewrite-only so we don't need an engine_conf or token. The
    # validate path requires engine_conf only when signing.
    r = run_sign_fit(
        "sign-fit",
        "--fit", str(fixture_fit),
        "--key-name-hint", new_hint,
        "--uri", "pkcs11:object=anything",
        "--engine-conf", "/tmp/none.cnf",
        "--rewrite-only",
    )
    assert r.returncode == 0, f"stderr: {r.stderr}\nstdout: {r.stdout}"

    # Confirm the hint was rewritten via fdtget.
    got = subprocess.run(
        ["fdtget", str(fixture_fit), "/configurations/conf-1/signature-1", "key-name-hint"],
        capture_output=True, text=True, check=True,
    )
    assert got.stdout.strip() == new_hint


def test_provenance_redacts_inline_pin(fixture_fit, tmp_path):
    """Provenance JSON should be usable for audit without leaking URI PINs,
    and an inline PIN must draw a loud warning without leaking the PIN."""
    out = tmp_path / "signing-result.json"
    r = run_sign_fit(
        "sign-fit",
        "--fit", str(fixture_fit),
        "--key-name-hint", "audit-hint",
        "--uri", "pkcs11:object=audit-key;pin-value=1234",
        "--engine-conf", "/tmp/none.cnf",
        "--signer-alias", "SOFTHSM-DEV",
        "--rewrite-only",
        "--provenance", str(out),
    )
    assert r.returncode == 0, f"stderr: {r.stderr}\nstdout: {r.stdout}"
    # An inline PIN is warned about, but the warning itself never
    # echoes the raw PIN.
    assert "inline PIN" in r.stderr
    assert "1234" not in r.stderr
    data = json.loads(out.read_text())
    assert data["schema"] == "iotgw.fit-signing-result.v1"
    assert data["signer"]["alias"] == "SOFTHSM-DEV"
    encoded = json.dumps(data)
    assert "pin-value=1234" not in encoded
    assert "pin-value=<redacted>" in encoded


def test_pkcs11_preflight_requires_explicit_module(fixture_fit):
    r = run_sign_fit(
        "sign-fit",
        "--fit", str(fixture_fit),
        "--key-name-hint", "test-key",
        "--uri", "pkcs11:object=test-key",
        "--engine-conf", "/tmp/none.cnf",
        "--rewrite-only",
        "--pkcs11-preflight",
        check=False,
    )
    assert r.returncode == 1
    assert "pkcs11_module" in r.stderr or "--pkcs11-module" in r.stderr


def test_fit_check_sign_discovery_via_env(tmp_path, monkeypatch):
    """verify subcommand respects IOTGW_FIT_CHECK_SIGN override."""
    # Provide a fake binary that doesn't exist; we just want the error
    # to come from there (proves the env var is consulted).
    monkeypatch.setenv("IOTGW_FIT_CHECK_SIGN", "/nonexistent/fit_check_sign")
    r = run_sign_fit("verify", "--fit", "/tmp/x", "--dtb", "/tmp/y", check=False)
    assert r.returncode == 1
    assert "IOTGW_FIT_CHECK_SIGN" in r.stderr or "not at" in r.stderr


def test_fit_check_sign_discovery_uses_kas_build_dir(tmp_path, monkeypatch):
    """The build-tree search follows KAS_BUILD_DIR, not the cwd; a relative
    KAS_BUILD_DIR is repo-relative."""
    import conftest

    build = tmp_path / "elsewhere-build"
    # Relative to the repo root, not to the cwd set below.
    monkeypatch.setenv("KAS_BUILD_DIR", os.path.relpath(build, conftest.REPO_ROOT))
    tool = build / "tmp/sysroots-components/x86_64/u-boot-tools-native/usr/bin/fit_check_sign"
    tool.parent.mkdir(parents=True)
    tool.touch()
    monkeypatch.delenv("IOTGW_FIT_CHECK_SIGN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    (tmp_path / "cwd").mkdir()
    monkeypatch.chdir(tmp_path / "cwd")
    assert pathlib.Path(sign_fit.find_fit_check_sign(None)).resolve() == tool
    assert pathlib.Path(conftest.find_uboot_tool("fit_check_sign")).resolve() == tool


# ---------------------------------------------------------------------------
# Legacy --key-label behavior
# ---------------------------------------------------------------------------


def test_key_label_print_profile_derives_uri(tmp_path):
    """--key-label sets the hint and derives uri=pkcs11:object=<encoded>."""
    r = run_sign_fit(
        "print-profile",
        "--key-label", "Private key for PIV Authentication",
        "--engine-conf", "/tmp/none.cnf",
    )
    assert r.returncode == 0
    assert "key_name_hint  : Private key for PIV Authentication" in r.stdout
    # URL-encoded spaces.
    assert "pkcs11:object=Private%20key%20for%20PIV%20Authentication" in r.stdout
    # Deprecation warning surfaces via the logging stream (stderr).
    assert "--key-label is deprecated" in r.stderr


def test_key_label_conflicts_with_key_name_hint():
    r = run_sign_fit(
        "print-profile",
        "--key-label", "x",
        "--key-name-hint", "y",
        "--engine-conf", "/tmp/none.cnf",
        check=False,
    )
    assert r.returncode == 1
    assert "mutually exclusive" in r.stderr


def test_key_label_uri_override_wins(tmp_path):
    """If --uri is explicitly supplied alongside --key-label, --uri wins."""
    r = run_sign_fit(
        "print-profile",
        "--key-label", "label",
        "--uri", "pkcs11:object=explicit",
        "--engine-conf", "/tmp/none.cnf",
    )
    assert r.returncode == 0
    assert "pkcs11:object=explicit" in r.stdout
    assert "pkcs11:object=label" not in r.stdout


# ---------------------------------------------------------------------------
# redact_pkcs11_uri matrix — imported directly, no subprocess needed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "uri, expected",
    [
        # lowercase pin-value in the path component
        (
            "pkcs11:object=k;pin-value=1234",
            "pkcs11:object=k;pin-value=<redacted>",
        ),
        # UPPERCASE attribute name must still be caught (IGNORECASE); the
        # substituted token normalizes to the lowercase literal, which is
        # fine — the point is the PIN value is gone.
        (
            "pkcs11:object=k;PIN-VALUE=1234",
            "pkcs11:object=k;pin-value=<redacted>",
        ),
        # mixed-case
        (
            "pkcs11:object=k;Pin-Value=1234",
            "pkcs11:object=k;pin-value=<redacted>",
        ),
        # pin-source in the path component
        (
            "pkcs11:object=k;pin-source=file:/tmp/pin",
            "pkcs11:object=k;pin-source=<redacted>",
        ),
        # query component: value class must stop at '&' so a following
        # attribute (module-path) survives intact
        (
            "pkcs11:object=k?pin-value=1234&module-path=/usr/lib/p11.so",
            "pkcs11:object=k?pin-value=<redacted>&module-path=/usr/lib/p11.so",
        ),
        # no PIN material — returned unchanged
        (
            "pkcs11:object=iotgw-fit-softhsm-dev",
            "pkcs11:object=iotgw-fit-softhsm-dev",
        ),
    ],
)
def test_redact_pkcs11_uri_matrix(uri, expected):
    assert sign_fit.redact_pkcs11_uri(uri) == expected


def test_redact_pkcs11_uri_never_leaks_pin():
    for uri in (
        "pkcs11:object=k;pin-value=SECRET",
        "pkcs11:object=k;PIN-VALUE=SECRET",
        "pkcs11:object=k?pin-value=SECRET&module-path=/p11.so",
    ):
        assert "SECRET" not in sign_fit.redact_pkcs11_uri(uri)


# ---------------------------------------------------------------------------
# A failed key-name-hint rewrite must leave the FIT exactly as it was.
# Tiny dtc-built FIT-shaped fixtures; no mkimage signing, token or key.
# ---------------------------------------------------------------------------

_FDT_TOOLS = ("dtc", "fdtget", "fdtput", "mkimage")


@pytest.fixture
def fdt_tools() -> None:
    missing = [t for t in _FDT_TOOLS if shutil.which(t) is None]
    if missing:
        skip_or_fail_missing(missing, "install device-tree-compiler, u-boot-tools")


needs_fdt_tools = pytest.mark.usefixtures("fdt_tools")


def _fit_fixture(tmp_path, conf2_signed):
    conf2 = (
        'signature-1 { key-name-hint = "original-key"; };'
        if conf2_signed
        else 'description = "configuration with no signature";'
    )
    dts = tmp_path / "fixture.dts"
    dts.write_text(textwrap.dedent(f"""\
        /dts-v1/;
        / {{
            configurations {{
                default = "conf-1";
                conf-1 {{ signature-1 {{ key-name-hint = "original-key"; }}; }};
                conf-2 {{ {conf2} }};
            }};
        }};
        """))
    fit = tmp_path / "fitImage"
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(fit), str(dts)], check=True)
    return fit


def _rewrite_only(fit, env=None):
    return run_sign_fit(
        "sign-fit", "--fit", str(fit), "--key-name-hint", "review-new-key",
        "--uri", "pkcs11:object=fixture", "--engine-conf", str(fit.parent / "unused.cnf"),
        "--rewrite-only", env=env, check=False,
    )


@needs_fdt_tools
def test_rewrite_missing_later_signature_leaves_fit_unchanged(tmp_path):
    fit = _fit_fixture(tmp_path, conf2_signed=False)
    before = fit.read_bytes()
    r = _rewrite_only(fit)
    assert r.returncode == 1
    assert "no signature" in r.stdout + r.stderr
    assert fit.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fitImage", "fixture.dts"]


@needs_fdt_tools
def test_rewrite_failing_later_fdtput_restores_fit(tmp_path):
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    before = fit.read_bytes()
    # fdtput that writes the first node, then fails on the second.
    wrap = tmp_path / "bin"
    wrap.mkdir()
    real = shutil.which("fdtput")
    (wrap / "fdtput").write_text(textwrap.dedent(f"""\
        #!/bin/sh
        n=$(cat "{tmp_path}/fdtput.count" 2>/dev/null || echo 0)
        n=$((n + 1)); echo "$n" > "{tmp_path}/fdtput.count"
        [ "$n" -ge 2 ] && {{ echo "simulated fdtput failure" >&2; exit 1; }}
        exec "{real}" "$@"
        """))
    (wrap / "fdtput").chmod(0o755)
    r = _rewrite_only(fit, env={"PATH": f"{wrap}{os.pathsep}{os.environ['PATH']}"})
    assert r.returncode == 1
    assert "simulated fdtput failure" in r.stdout + r.stderr
    assert (tmp_path / "fdtput.count").read_text().strip() == "2"
    assert fit.read_bytes() == before


def _profile():
    return types.SimpleNamespace(
        key_name_hint="review-new-key",
        uri="pkcs11:object=fixture",
        engine_conf="unused.cnf",
        signer_alias=None,
        pkcs11_module=None,
    )


def _sign(fit, **kw):
    return sign_fit.sign_fit_file(fit, _profile(), verify=False, rewrite_only=True, verbose=False, **kw)


@needs_fdt_tools
def test_interrupt_mid_rewrite_leaves_fit_and_directory_untouched(tmp_path, monkeypatch):
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    before = fit.read_bytes()
    names = sorted(p.name for p in tmp_path.iterdir())

    def partial_rewrite(path, hint):
        path.write_bytes(b"partially rewritten")
        raise KeyboardInterrupt

    monkeypatch.setattr(sign_fit, "_rewrite_key_name_hints", partial_rewrite)
    with pytest.raises(KeyboardInterrupt):
        _sign(fit)
    assert fit.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == names


@needs_fdt_tools
def test_failure_in_mkimage_step_leaves_fit_untouched(tmp_path, monkeypatch):
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    before = fit.read_bytes()
    names = sorted(p.name for p in tmp_path.iterdir())

    def failing_mkimage(path, profile, *, verbose):
        raise KeyboardInterrupt

    monkeypatch.setattr(sign_fit, "_run_mkimage_sign", failing_mkimage)
    with pytest.raises(KeyboardInterrupt):
        sign_fit.sign_fit_file(fit, _profile(), verify=False, rewrite_only=False, verbose=False)
    assert fit.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == names


@needs_fdt_tools
def test_failed_replace_leaves_fit_and_directory_untouched(tmp_path, monkeypatch):
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    before = fit.read_bytes()
    names = sorted(p.name for p in tmp_path.iterdir())

    def failing_replace(src, dst):
        raise KeyboardInterrupt

    monkeypatch.setattr(sign_fit.os, "replace", failing_replace)
    with pytest.raises(KeyboardInterrupt):
        _sign(fit)
    assert fit.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == names


@needs_fdt_tools
def test_success_publishes_rewrite_and_keeps_mode(tmp_path):
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    fit.chmod(0o640)
    before = fit.read_bytes()
    summary = _sign(fit)
    assert summary["fit"] == str(fit)
    assert summary["signature_nodes"] == 2
    assert fit.read_bytes() != before
    assert fit.stat().st_mode & 0o777 == 0o640
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fitImage", "fixture.dts"]


@needs_fdt_tools
def test_temp_copy_is_made_beside_the_fit(tmp_path, monkeypatch):
    """os.replace is atomic only within one filesystem."""
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    real_rewrite, seen = sign_fit._rewrite_key_name_hints, []

    def rewrite(path, hint):
        seen.append(path.parent)
        return real_rewrite(path, hint)

    monkeypatch.setattr(sign_fit, "_rewrite_key_name_hints", rewrite)
    _sign(fit)
    assert seen == [tmp_path]


@needs_fdt_tools
def test_symlinked_fit_is_updated_at_target_and_link_kept(tmp_path):
    fit = _fit_fixture(tmp_path, conf2_signed=True)
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    target = real_dir / "fitImage.real"
    fit.rename(target)
    link = tmp_path / "fitImage"
    link.symlink_to(target)
    before = target.read_bytes()
    summary = _sign(link)
    assert summary["fit"] == str(link)
    assert link.is_symlink() and link.resolve() == target
    assert target.read_bytes() != before
    assert sorted(p.name for p in real_dir.iterdir()) == ["fitImage.real"]
