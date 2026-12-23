"""Tests for the per-package licence category of sbom-report.py."""
import csv
import importlib.util
import pathlib

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "sbom-report.py"
spec = importlib.util.spec_from_file_location("sbom_report", SCRIPT)
sbom_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sbom_report)


@pytest.mark.parametrize("exprs,expected", [
    ({"MIT", "GPL-3.0-only"}, ("copyleft-strong", "HIGH")),
    ({"Apache-2.0", "GPL-2.0-only"}, ("copyleft-weak", "MEDIUM")),
    ({"MIT", "LicenseRef-foo"}, ("custom", "MEDIUM")),
    ({"MIT"}, ("permissive", "LOW")),
    (set(), ("unknown", "MEDIUM")),
])
def test_package_takes_its_riskiest_licence(exprs, expected):
    assert sbom_report.classify_package(exprs) == expected


def test_csv_uses_the_same_category(tmp_path):
    base = "http://spdx.org/spdxdocs/foo-1/"
    out = tmp_path / "x.csv"
    sbom_report.write_sbom_csv(
        out, [{"spdxId": base + "a/pkg", "name": "foo"}],
        {"foo-1": {"BSD-3-Clause", "GPL-3.0-only"}})
    row = next(csv.DictReader(out.open()))
    assert (row["category"], row["risk"]) == ("copyleft-strong", "HIGH")
