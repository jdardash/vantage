"""scripts/launch.ps1 checks a Cesium ion token as the page would: with the page's referer.

A token whose Allowed URLs name only this machine answers 401 to a request with no
referer, so a good token was reported as refused.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

LAUNCH = Path(__file__).resolve().parents[1] / "scripts" / "launch.ps1"


def key_check() -> str:
    text = LAUNCH.read_text(encoding="utf-8")
    start = text.index("function Test-Key(")
    return text[start:text.index("\n}", start) + 2]


@pytest.mark.parametrize("shell", ["powershell", "pwsh"])
@pytest.mark.parametrize(("port", "page"), [("0", "8010"), ("8013", "8013")])
def test_the_ion_key_check_names_the_page_it_is_for(shell, port, page):
    exe = shutil.which(shell)
    if not exe:
        pytest.skip(f"{shell} is not on this machine")
    script = f"""
$Port = {port}
{key_check()}
function Invoke-WebRequest {{ param($Uri, $Headers, [switch]$UseBasicParsing, $TimeoutSec)
  if ($Headers -and $Headers['Referer'] -match '^http://(127\\.0\\.0\\.1|localhost):\\d+/$') {{
    [Console]::Out.WriteLine('referer ' + $Headers['Referer']); return }}
  throw 'refused' }}
Test-Key 'CESIUM_ION_TOKEN' 'made-up'
"""
    out = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, timeout=60, check=False)
    assert out.stdout.split("\n")[0].strip() == f"referer http://127.0.0.1:{page}/", out.stderr
    assert out.stdout.strip().endswith("ok")
