"""`serve` must start from an installed wheel, not only from the source tree.

The default config used to be read from `config/` beside `src/`, which a wheel doesn't carry, so
an installed `serve` died with FileNotFoundError. This builds the wheel, unpacks it into a temp
directory that shadows the source tree, and runs `serve` from there over stdio.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "wheel-test", "version": "0"},
    },
}


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build the wheel")
def test_serve_starts_from_an_installed_wheel(tmp_path: Path) -> None:
    dist, site = tmp_path / "dist", tmp_path / "site"
    uv = shutil.which("uv") or "uv"
    subprocess.run(  # noqa: S603
        [uv, "build", "--wheel", "--quiet", "--out-dir", str(dist), str(ROOT)],
        check=True,
        capture_output=True,
    )
    wheel = next(dist.glob("fhir_over_mcp-*.whl"))
    subprocess.run(  # noqa: S603
        [uv, "pip", "install", "--quiet", "--no-deps", "--target", str(site), str(wheel)],
        check=True,
        capture_output=True,
        env={**os.environ, "VIRTUAL_ENV": ""},
    )
    # The wheel's copy goes first on the path, so the source tree isn't what runs.
    env = {**os.environ, "PYTHONPATH": str(site), "FHIR_BASE_URL": "", "FHIR_ALLOWLIST": ""}
    code = "import fhir_over_mcp.cli as c, sys; sys.exit(c.main(['serve']))"
    run = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(site)!r}); {code}"],
        input=json.dumps(INITIALIZE) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
        env=env,
    )
    assert "FileNotFoundError" not in run.stderr, run.stderr
    reply = json.loads(run.stdout.splitlines()[0])
    assert reply["id"] == 1
    assert "serverInfo" in reply["result"]
