"""Behavioral tests for the strict-TypeScript version-pin preflight.

`contracts/version_pins.ts` + `scripts/version_pin_cli.ts` list every
executable file that pins the served product version / phase and flag those
that still name the old identity after a target bump. The test compiles the
TypeScript with `tsc --strict` (npx or HWPX_TSC_BIN) and drives the CLI over
a fixture repository and this repository. It skips where Node is absent.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Split literals: this test file must not itself look like a version pin.
OLD_PRODUCT = "0.43.0" + "-p4.18"
OLD_PHASE = "P" + "4.18"
TARGET_PRODUCT = "1.0.0" + "-p5.0"
TARGET_PHASE = "P" + "5.0"

EXECUTABLE_PIN_TARGETS = {
    "hwpx_mcp/orchestration/p418_product.py",
    "scripts/p418_release_smoke.py",
    "server_p2.py",
    "tests/test_client.py",
}


WORKFLOW_DIR = ROOT / ".github" / "workflows"


def test_workflows_do_not_hardcode_the_served_version():
    """Workflows read the served version from server_p2.py. Other phases' own pins (for example
    P4.17's corpus product) are deliberate and are not checked here."""
    served = _served_version()
    files = sorted(WORKFLOW_DIR.glob("*.yml"))
    assert files, "no workflow files found"
    offenders = [f.name for f in files if served in f.read_text(encoding="utf-8")]
    assert offenders == [], f"served version {served} hardcoded in workflows: {offenders}"


def _tsc_command() -> list[str] | None:
    node = shutil.which("node")
    explicit = os.environ.get("HWPX_TSC_BIN")
    if node and explicit and Path(explicit).is_file():
        return [node, explicit]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--yes", "-p", "typescript@5.9.2", "tsc"]
    return None


def _served_version() -> str:
    text = (ROOT / "server_p2.py").read_text(encoding="utf-8")
    match = re.search(r'^P2_VERSION\s*=\s*["\']([^"\']+)["\']', text, re.M)
    assert match, "P2_VERSION missing from server_p2.py"
    return match.group(1)


@pytest.fixture(scope="session")
def version_pin_cli(tmp_path_factory):
    tsc = _tsc_command()
    if tsc is None:
        pytest.skip("node/tsc is not available in this environment")
    out = tmp_path_factory.mktemp("version_pin_ts")
    compiled = subprocess.run(
        [
            *tsc, "--strict", "--target", "ES2022", "--module", "commonjs",
            "--rootDir", ".", "--outDir", str(out),
            "contracts/version_pins.ts", "scripts/version_pin_cli.ts",
        ],
        cwd=ROOT, capture_output=True, text=True, timeout=600,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    cli = out / "scripts" / "version_pin_cli.js"
    assert cli.is_file(), f"compiled CLI missing: {cli}"
    node = shutil.which("node")
    assert node, "node disappeared after tsc succeeded"

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([node, str(cli), *args], capture_output=True, text=True, timeout=120)
    return run


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture()
def fixture_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    _write(
        repo / "server_p2.py",
        f'P2_VERSION = "{OLD_PRODUCT}"\ncore.PHASE = "{OLD_PHASE}"\n',
    )
    _write(
        repo / ".github" / "workflows" / "ci.yml",
        "jobs:\n  h:\n    steps:\n"
        f"      - run: assert x['phase'] == '{OLD_PHASE}' and x['version'] == '{OLD_PRODUCT}'\n",
    )
    _write(
        repo / "scripts" / "smoke.py",
        f'assert contract["phase"] == "{OLD_PHASE}"\n'
        f'assert contract["product"] == "{OLD_PRODUCT}"\n',
    )
    # Mentions that are not executable pins and must be ignored by the CLI.
    _write(repo / "docs" / "notes.md", f"Service {OLD_PRODUCT} history and {OLD_PHASE} notes.\n")
    _write(repo / "README.md", f"Served {OLD_PRODUCT} today.\n")
    _write(
        repo / "tests" / "fixture_test.py",
        f'sample = {{"phase": "{OLD_PHASE}", "note": "fixture"}}\n',
    )
    return repo


def test_strict_typescript_compiles_and_prints_usage(version_pin_cli):
    helped = version_pin_cli("--help")
    assert helped.returncode == 2
    assert "usage:" in helped.stdout


def test_repository_pins_are_aligned_with_the_served_version(version_pin_cli):
    run = version_pin_cli("--repo", str(ROOT), "--json")
    assert run.returncode == 0, run.stderr
    payload = json.loads(run.stdout)
    assert payload["status"] == "ALIGNED"
    assert payload["counts"]["stale"] == 0
    assert payload["source"] == payload["target"]
    paths = {entry["path"] for entry in payload["files"]}
    assert paths == EXECUTABLE_PIN_TARGETS, f"unexpected pin files: {paths ^ EXECUTABLE_PIN_TARGETS}"


def test_target_bump_flags_the_executable_pin_files(version_pin_cli):
    served = _served_version()
    if served.lower() == TARGET_PRODUCT:
        run = version_pin_cli("--repo", str(ROOT), "--to", TARGET_PRODUCT, "--json")
        assert run.returncode == 0
        return
    run = version_pin_cli("--repo", str(ROOT), "--to", TARGET_PRODUCT, "--json")
    assert run.returncode == 1, run.stdout + run.stderr
    payload = json.loads(run.stdout)
    assert payload["status"] == "STALE"
    assert payload["target"] == {"product": TARGET_PRODUCT, "phase": TARGET_PHASE}
    stale = {entry["path"] for entry in payload["files"] if entry["status"] == "STALE"}
    assert stale == EXECUTABLE_PIN_TARGETS, f"unexpected stale set: {stale ^ EXECUTABLE_PIN_TARGETS}"
    assert payload["counts"]["stale"] == len(EXECUTABLE_PIN_TARGETS)


def test_fixture_flow_reports_stale_until_target_is_written(version_pin_cli, fixture_repo: Path, tmp_path: Path):
    baseline = version_pin_cli("--repo", str(fixture_repo), "--json")
    assert baseline.returncode == 0, baseline.stderr
    payload = json.loads(baseline.stdout)
    assert [entry["path"] for entry in payload["files"]] == [
        ".github/workflows/ci.yml",
        "scripts/smoke.py",
        "server_p2.py",
    ]
    assert payload["counts"]["hits"] == 6

    stale = version_pin_cli("--repo", str(fixture_repo), "--to", TARGET_PRODUCT, "--json")
    assert stale.returncode == 1
    stale_payload = json.loads(stale.stdout)
    assert stale_payload["counts"]["stale"] == 3
    assert all(entry["missing"] == ["product", "phase"] for entry in stale_payload["files"])

    board = tmp_path / "pins.html"
    html_run = version_pin_cli("--repo", str(fixture_repo), "--to", TARGET_PRODUCT, "--html", str(board))
    assert html_run.returncode == 1
    html = board.read_text(encoding="utf-8")
    assert "STALE" in html and "scripts/smoke.py" in html
    assert "<script" not in html and "http://" not in html and "https://" not in html

    targets = (
        fixture_repo / "server_p2.py",
        fixture_repo / "scripts" / "smoke.py",
        fixture_repo / ".github" / "workflows" / "ci.yml",
    )
    for path in targets:
        text = path.read_text(encoding="utf-8")
        path.write_text(
            text.replace(OLD_PRODUCT, TARGET_PRODUCT).replace(OLD_PHASE, TARGET_PHASE),
            encoding="utf-8",
        )
    updated = version_pin_cli("--repo", str(fixture_repo), "--to", TARGET_PRODUCT, "--json")
    assert updated.returncode == 0, updated.stdout
    assert json.loads(updated.stdout)["status"] == "ALIGNED"

    _write(fixture_repo / "scripts" / "legacy.py", f'OLD = "{OLD_PRODUCT}"\n')
    leftover = version_pin_cli("--repo", str(fixture_repo), "--from", OLD_PRODUCT, "--json")
    assert leftover.returncode == 1
    leftover_payload = json.loads(leftover.stdout)
    assert [entry["path"] for entry in leftover_payload["files"]] == ["scripts/legacy.py"]


def test_bad_arguments_fail_with_exit_code_2(version_pin_cli, tmp_path: Path):
    assert version_pin_cli("--bogus").returncode == 2
    assert version_pin_cli("--repo", str(tmp_path / "missing")).returncode == 2
    assert version_pin_cli("--repo", str(ROOT), "--to", "banana").returncode == 2
