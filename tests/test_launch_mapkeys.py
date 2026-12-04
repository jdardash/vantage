# ruff: noqa: E501  (embedded PowerShell)
"""scripts/launch.ps1 and the map keys, run in real shells on made-up keys.

The launcher's own functions are lifted out of the script through PowerShell's parser and
run against a key folder in tmp_path and a user environment that is a table in the test:
the main part never runs, so no real key is read, stored or changed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

LAUNCH = Path(__file__).resolve().parents[1] / "scripts" / "launch.ps1"
ION = "made-up-ion-token"
GOOGLE = "made-up-google-key"

SHELLS = [s for s in ("powershell", "pwsh") if shutil.which(s)]
pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="DPAPI and Windows ACLs"),
    pytest.mark.skipif(not SHELLS, reason="no PowerShell on this machine"),
]

PRELUDE = """
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile($env:LAUNCH_PS1, [ref]$null, [ref]$null)
foreach ($f in $ast.FindAll({{ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }}, $false)) {{
  . ([ScriptBlock]::Create($f.Extent.Text)) }}
foreach ($a in $ast.EndBlock.Statements | Where-Object {{ $_ -is [Management.Automation.Language.AssignmentStatementAst] -and
    $_.Left.Extent.Text -in '$Keys', '$OldMapNames', '$script:EnvPrev', '$script:EnvHanded', '$script:EnvRemoved' }}) {{
  . ([ScriptBlock]::Create($a.Extent.Text)) }}
$KeyStore = $env:KEY_FOLDER
$DryRun = $false; $UseMapKeys = $false; $AllowPaid = $false
$fake = @{{}}
function Get-UserVariable([string]$Name) {{ return $fake[$Name] }}
function Set-UserVariable([string]$Name, $Value) {{ if ($null -eq $Value -or '' -eq $Value) {{ $fake.Remove($Name) }} else {{ $fake[$Name] = $Value }} }}
"""


def run(shell: str, tmp_path: Path, script: str, **env: str) -> str:
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
    clean = {name: os.environ[name] for name in keep if name in os.environ}
    clean.update({"LAUNCH_PS1": str(LAUNCH), "KEY_FOLDER": str(tmp_path / "keys"), **env})
    exe = shutil.which(shell)
    assert exe
    file = tmp_path / f"{shell}.ps1"
    file.write_text(PRELUDE.format() + script, encoding="utf-8")
    out = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(file)],
        capture_output=True, text=True, timeout=120, check=False, env=clean)
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout + out.stderr


@pytest.fixture(params=SHELLS)
def shell(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def test_a_key_is_kept_sealed_in_a_file_only_this_account_may_open(shell, tmp_path):
    said = run(shell, tmp_path, f"""
Write-MapKey 'CESIUM_ION_TOKEN' '{ION}'
$back = (Read-MapKey 'CESIUM_ION_TOKEN') -ceq '{ION}'
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$lists = foreach ($p in $KeyStore, (Get-MapKeyPath 'CESIUM_ION_TOKEN')) {{
  $item = Get-Item -LiteralPath $p
  $acl = if ($item.PSObject.Methods['GetAccessControl']) {{ $item.GetAccessControl() }} else {{ [IO.FileSystemAclExtensions]::GetAccessControl($item) }}
  $rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
  "$($rules.Count) $($rules[0].IdentityReference.Value -eq $me) $($acl.AreAccessRulesProtected)" }}
[Console]::Out.WriteLine(('RESULT', $back, ($lists -join ' '), (Test-MapKey 'GOOGLE_MAPS_API_KEY'), $fake.Count) -join '|')
""")
    assert "RESULT|True|1 True True 1 True True|False|0" in said
    sealed = (tmp_path / "keys" / "CESIUM_ION_TOKEN.dpapi").read_bytes()
    assert ION.encode() not in sealed and ION.encode("utf-16-le") not in sealed
    assert ION not in said


def test_set_keys_saves_a_map_key_in_the_file_and_not_in_the_user_environment(shell, tmp_path):
    said = run(shell, tmp_path, f"""
$Keys = @($Keys | Where-Object {{ $_.Map }})
function Read-Host {{ param([string]$Prompt, [switch]$AsSecureString)
  $s = New-Object Security.SecureString; '{ION}'.ToCharArray() | ForEach-Object {{ $s.AppendChar($_) }}; return $s }}
function Test-Key {{ 'unchecked' }}
Read-Keys
[Console]::Out.WriteLine("RESULT|$($fake.Count)|$((Read-MapKey 'CESIUM_ION_TOKEN') -ceq '{ION}')")
""")
    assert "RESULT|0|True" in said and ION not in said


@pytest.mark.parametrize(("switches", "handed"), [
    ("", []),
    ("$AllowPaid = $true", []),
    ("$UseMapKeys = $true", ["CESIUM_ION_TOKEN"]),
    ("$UseMapKeys = $true; $AllowPaid = $true", ["GOOGLE_MAPS_API_KEY", "CESIUM_ION_TOKEN"]),
])
def test_a_key_is_handed_over_only_with_the_switch(shell, tmp_path, switches, handed):
    said = run(shell, tmp_path, f"""
Write-MapKey 'CESIUM_ION_TOKEN' '{ION}'; Write-MapKey 'GOOGLE_MAPS_API_KEY' '{GOOGLE}'
{switches}
$r = @(Resolve-Keys)
$names = @($r | Where-Object {{ $_.Handed }} | ForEach-Object {{ $_.Name }}) -join ','
$values = @($r | Where-Object {{ $_.Map -and $_.Value }}).Count
[Console]::Out.WriteLine("RESULT|$names|$values")
""")
    assert f"RESULT|{','.join(handed)}|0" in said
    assert ION not in said and GOOGLE not in said


def test_an_old_user_variable_is_named_and_not_used(shell, tmp_path):
    said = run(shell, tmp_path, f"""
$fake['CESIUM_ION_TOKEN'] = '{ION}'; $fake['SDA_STORED_GOOGLE_MAPS_API_KEY'] = '{GOOGLE}'
$UseMapKeys = $true; $AllowPaid = $true
$r = @(Resolve-Keys)
Show-OldMapKeys
[Console]::Out.WriteLine("RESULT|$(@($r | Where-Object {{ $_.Map -and ($_.Present -or $_.Value -or $_.Handed) }}).Count)|$($fake.Count)")
""")
    assert "RESULT|0|2" in said and said.count("-MoveKeys") == 2
    assert ION not in said and GOOGLE not in said


def test_moving_it_seals_it_first_and_then_removes_the_variable(shell, tmp_path):
    said = run(shell, tmp_path, f"""
$fake['CESIUM_ION_TOKEN'] = ' {ION} '; $fake['OTHER'] = 'kept'
Move-MapKeys
[Console]::Out.WriteLine("RESULT|$((Read-MapKey 'CESIUM_ION_TOKEN') -ceq '{ION}')|$($fake.Keys -join ',')")
""")
    assert "RESULT|True|OTHER" in said and ION not in said


def test_a_file_that_does_not_read_back_leaves_the_variable(shell, tmp_path):
    said = run(shell, tmp_path, f"""
$fake['CESIUM_ION_TOKEN'] = '{ION}'
function Read-MapKey {{ return 'something else' }}
try {{ Move-MapKeys }} catch {{ }}
[Console]::Out.WriteLine("RESULT|$($fake.Count)")
""")
    assert "RESULT|1" in said


def test_moving_under_whatif_changes_nothing(shell, tmp_path):
    said = run(shell, tmp_path, f"""
$fake['CESIUM_ION_TOKEN'] = '{ION}'; $DryRun = $true
Move-MapKeys
[Console]::Out.WriteLine("RESULT|$($fake.Count)|$(Test-Path $KeyStore)")
""")
    assert "RESULT|1|False" in said and ION not in said


#: Stands in for the server: what it was given, read by name, never the value itself.
CHILD = """
import json, os, sys
line = sys.stdin.readline() if os.environ.get('SDA_KEYS_STDIN') == '1' else ''
got = json.loads(line.lstrip(chr(65279))) if line else {}
names = ('CESIUM_ION_TOKEN', 'GOOGLE_MAPS_API_KEY', 'SDA_STORED_GOOGLE_MAPS_API_KEY')
json.dump({'argv': sys.argv[1:], 'env': [n for n in names if os.environ.get(n)],
           'line': sorted(got), 'same': got.get('CESIUM_ION_TOKEN') == os.environ['WANT'],
           'secret': len(got.get('launch', ''))}, open(os.environ['OUT'], 'w'))
"""


@pytest.mark.parametrize("use", [True, False])
def test_the_one_server_gets_them_on_standard_input(shell, tmp_path, use):
    out = tmp_path / "out.json"
    root = tmp_path / "root"
    (root / "sda").mkdir(parents=True)
    (root / "sda" / "__init__.py").write_text("", encoding="utf-8")
    (root / "sda" / "api.py").write_text(CHILD, encoding="utf-8")
    said = run(shell, tmp_path, f"""
$Python = '{sys.executable}'; $RepoRoot = '{root}'
Write-MapKey 'CESIUM_ION_TOKEN' '{ION}'; Write-MapKey 'GOOGLE_MAPS_API_KEY' '{GOOGLE}'
$env:CESIUM_ION_TOKEN = '{ION}'
$UseMapKeys = ${str(use).lower()}
$secret = if ($UseMapKeys) {{ New-LaunchSecret }} else {{ '' }}
$p = Start-Server @(Resolve-Keys) $secret
$p.WaitForExit()
$page = Get-PageAddress 'http://127.0.0.1:8010' $secret
[Console]::Out.WriteLine("RESULT|$($page -match '^http://127\\.0\\.0\\.1:8010/worldview(#launch=[A-Za-z0-9_-]{{43}})?$')|$($page -match '#')|$((New-LaunchSecret) -cne (New-LaunchSecret))")
""", OUT=str(out), WANT=ION, PYTHONPATH=str(root))
    got = json.loads(out.read_text(encoding="utf-8"))
    assert got["env"] == [] and got["argv"] == []
    assert got["line"] == (["CESIUM_ION_TOKEN", "launch"] if use else [])
    assert got["same"] is use and got["secret"] == (43 if use else 0)
    assert f"RESULT|True|{use}|True" in said and ION not in said
