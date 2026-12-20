"""The figures and numbers on the front page come from the code, and stay that way."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
README = (ROOT / "README.md").read_text(encoding="utf-8")


def _run(*argv: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *argv], cwd=cwd, capture_output=True, text=True, check=False, timeout=600
    )


def test_committed_figures_match_the_code(tmp_path: Path) -> None:
    """Redraws every SVG in memory and compares it with the committed file."""
    result = _run(str(TOOLS / "figures.py"), "--check", cwd=tmp_path)
    assert result.returncode == 0, result.stderr


def test_the_benchmark_runs(tmp_path: Path) -> None:
    result = _run(str(TOOLS / "bench.py"), "--quick", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "secp256k1 sign" in result.stdout


def test_bench_file_covers_every_operation_the_script_times() -> None:
    data = json.loads((ROOT / "docs" / "assets" / "bench.json").read_text(encoding="utf-8"))
    script = (TOOLS / "bench.py").read_text(encoding="utf-8")
    assert data["results"]
    for row in data["results"]:
        assert row["median_us"] > 0
        assert f'"{row["operation"]}"' in script, row["operation"]


def test_readme_images_exist() -> None:
    names = re.findall(r"docs/assets/([\w-]+\.svg)", README)
    assert {"banner.svg", "policy.svg", "capabilities.svg", "pipeline.svg", "bench.svg"} <= set(names)
    for name in names:
        assert (ROOT / "docs" / "assets" / name).is_file(), name


def test_the_test_count_in_the_readme_is_the_real_one(tmp_path: Path) -> None:
    claimed = {int(n.replace(",", "")) for n in re.findall(r"\b([\d,]+) tests\b", README)}
    assert claimed, "the README should say how many tests there are"
    result = _run("-m", "pytest", "--collect-only", "-q", "-o", "addopts=", str(ROOT / "tests"), cwd=ROOT)
    match = re.search(r"(\d+) tests? collected", result.stdout)
    assert match, result.stdout[-500:]
    assert claimed == {int(match.group(1))}, f"README says {claimed}, pytest collects {match.group(1)}"
