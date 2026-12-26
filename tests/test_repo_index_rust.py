"""Behavioral tests for the zero-dependency Rust repository index (`rust/repo_index`).

The crate is compiled once per session into a temporary target directory and
then driven through its CLI. Tests skip cleanly where a Rust toolchain is not
installed; CI's lifecycle job installs one.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "rust" / "repo_index" / "Cargo.toml"


def _cargo() -> str | None:
    return os.environ.get("REPO_INDEX_CARGO") or shutil.which("cargo")


def _binary_name() -> str:
    return "repo-index.exe" if os.name == "nt" else "repo-index"


@pytest.fixture(scope="session")
def cargo_env(tmp_path_factory):
    cargo = _cargo()
    if not cargo:
        pytest.skip("cargo is not available in this environment")
    target = tmp_path_factory.mktemp("repo_index_target")
    env = {**os.environ, "CARGO_TARGET_DIR": str(target)}
    built = subprocess.run(
        [cargo, "build", "--manifest-path", str(MANIFEST)],
        env=env, capture_output=True, text=True, timeout=600,
    )
    assert built.returncode == 0, built.stderr
    binary = target / "debug" / _binary_name()
    assert binary.is_file(), f"binary missing after cargo build: {binary}"
    return {"cargo": cargo, "env": env, "binary": binary}


@pytest.fixture(scope="session")
def repo_index(cargo_env):
    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(cargo_env["binary"]), *args],
            capture_output=True, text=True, timeout=120,
        )
    return run


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture()
def sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample"
    _write(
        repo / "README.md",
        "# Demo\n\nIntro about widgets.\n\n## Usage\n\nAtomic edits helper lives here.\n\n## Details\n\nMore prose.\n",
    )
    _write(
        repo / "pkg" / "tool.py",
        "def hwpx_patch(doc):\n    \"\"\"Apply edits.\"\"\"\n    return doc\n\ndef other():\n    return 1\n",
    )
    big = "# Big\n\n" + "\n".join(
        f"filler line {i} without the marker" for i in range(1, 150)
    ) + "\nzebra_token appears here on the marker line\n"
    _write(repo / "docs" / "big.md", big)
    _write(repo / "cfg.yaml", "name: sample\nsteps:\n  - run\n")
    _write(repo / "data.json", '{"tool": "hwpx_patch", "count": 1}\n')
    return repo


def test_rust_crate_unit_tests_pass(cargo_env):
    done = subprocess.run(
        [cargo_env["cargo"], "test", "--manifest-path", str(MANIFEST), "--quiet"],
        env=cargo_env["env"], capture_output=True, text=True, timeout=600,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "test result: ok" in (done.stdout + done.stderr)


def test_index_search_symbols_and_stats(repo_index, sample_repo: Path, tmp_path: Path):
    store = tmp_path / "sample.idx"
    indexed = repo_index("index", str(sample_repo), "--store", str(store))
    assert indexed.returncode == 0, indexed.stderr
    assert "indexed 5 files" in indexed.stdout
    assert store.is_file() and store.stat().st_size > 0

    found = repo_index("search", "atomic edits", "--store", str(store), "-k", "3", "--json")
    assert found.returncode == 0, found.stderr
    payload = json.loads(found.stdout)
    assert payload["hits"], "expected a README hit"
    assert payload["hits"][0]["path"] == "README.md"
    assert payload["bytes_out"] <= 4096
    assert "Atomic edits" in payload["hits"][0]["snippet"]

    symbols = repo_index("symbols", "hwpx_patch", "--store", str(store), "--json")
    assert symbols.returncode == 0, symbols.stderr
    rows = json.loads(symbols.stdout)["symbols"]
    assert rows == [{"path": "pkg/tool.py", "line": 1, "kind": "def"}]
    assert json.loads(repo_index("symbols", "missing_name", "--store", str(store), "--json").stdout)["symbols"] == []

    marker = json.loads(
        repo_index("search", "zebra_token", "--store", str(store), "--json").stdout
    )
    assert marker["hits"][0]["path"] == "docs/big.md"
    hit_line = marker["hits"][0]["line"]
    assert 1 <= hit_line <= 152, "chunk start line must point inside docs/big.md"
    assert "zebra_token" in marker["hits"][0]["snippet"]
    stats = json.loads(repo_index("stats", "--store", str(store), "--json").stdout)
    assert stats["files"] == 5
    assert stats["kinds"]["code"]["files"] == 1
    assert stats["kinds"]["doc"]["files"] == 2


def test_search_respects_budget_and_reports_savings(repo_index, sample_repo: Path, tmp_path: Path):
    store = tmp_path / "budget.idx"
    assert repo_index("index", str(sample_repo), "--store", str(store)).returncode == 0
    tight = json.loads(
        repo_index("search", "hwpx_patch", "--store", str(store), "-k", "5", "--budget", "220", "--json").stdout
    )
    assert tight["hits"], "a small budget still returns the first hit"
    assert tight["bytes_out"] <= 220
    assert tight["full_bytes"] > 0

    empty = json.loads(
        repo_index("search", "no_such_token_xyz", "--store", str(store), "--json").stdout
    )
    assert empty["hits"] == [] and empty["matched_chunks"] == 0


def test_check_fresh_detects_stale_new_and_missing(repo_index, sample_repo: Path, tmp_path: Path):
    store = tmp_path / "fresh.idx"
    assert repo_index("index", str(sample_repo), "--store", str(store)).returncode == 0

    clean = repo_index("check-fresh", str(sample_repo), "--store", str(store), "--json")
    assert clean.returncode == 0
    clean_payload = json.loads(clean.stdout)
    assert clean_payload["fresh"] == 5 and clean_payload["needs_reindex"] is False

    _write(sample_repo / "pkg" / "tool.py", "def hwpx_patch(doc):\n    return doc  # changed content\n")
    _write(sample_repo / "notes.md", "# New\n\nfresh file\n")
    (sample_repo / "data.json").unlink()

    dirty = repo_index("check-fresh", str(sample_repo), "--store", str(store), "--json")
    assert dirty.returncode == 1
    payload = json.loads(dirty.stdout)
    assert payload["stale"] == ["pkg/tool.py"]
    assert payload["new"] == ["notes.md"]
    assert payload["missing"] == ["data.json"]
    assert payload["needs_reindex"] is True

    assert repo_index("index", str(sample_repo), "--store", str(store)).returncode == 0
    assert repo_index("check-fresh", str(sample_repo), "--store", str(store)).returncode == 0


def test_checkpoint_is_a_small_resume_card(repo_index, sample_repo: Path, tmp_path: Path):
    store = tmp_path / "card.idx"
    assert repo_index("index", str(sample_repo), "--store", str(store)).returncode == 0
    card = repo_index("checkpoint", "--store", str(store))
    assert card.returncode == 0
    raw = card.stdout.encode("utf-8")
    assert len(raw) <= 2048
    assert "5 files" in card.stdout and "resume:" in card.stdout and "largest:" in card.stdout


def test_real_repository_lookup_is_frugal(repo_index, tmp_path: Path):
    store = tmp_path / "repo.idx"
    indexed = repo_index("index", str(ROOT), "--store", str(store))
    assert indexed.returncode == 0, indexed.stderr

    stats = json.loads(repo_index("stats", "--store", str(store), "--json").stdout)
    assert stats["files"] > 400 and stats["chunks"] > 500

    symbols = json.loads(
        repo_index("symbols", "hwpx_patch", "--store", str(store), "--json").stdout
    )["symbols"]
    assert any(
        row["path"] == "hwpx_mcp/interfaces/compact_agentic.py" and row["line"] > 0
        for row in symbols
    ), "the compact hwpx_patch tool definition must be indexed"

    hits = json.loads(
        repo_index("search", "hwpx_patch", "--store", str(store), "-k", "8", "--budget", "4096", "--json").stdout
    )
    assert hits["hits"], "expected search hits in the real repository"
    assert hits["bytes_out"] <= 4096
    assert hits["full_bytes"] >= hits["bytes_out"] * 4, "snippets must beat reading whole files"
    assert any(hit["path"].startswith("hwpx_mcp/") or hit["path"].startswith("tests/") for hit in hits["hits"])

    fresh = repo_index("check-fresh", str(ROOT), "--store", str(store), "--json")
    assert fresh.returncode == 0, fresh.stdout


def test_cli_usage_errors_use_exit_code_2(repo_index):
    assert repo_index("search", "query").returncode == 2
    assert repo_index("bogus-command").returncode == 2
    help_run = repo_index("--help")
    assert help_run.returncode == 2 and "usage:" in help_run.stdout
