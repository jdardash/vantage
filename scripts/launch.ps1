<#
.SYNOPSIS
    Start the SDA server with the keys this app understands, then open the globe.

.DESCRIPTION
    Keys are kept in the Windows user environment, never in a file in this repo,
    except the two map keys (Cesium ion and Google Maps). Every later process of
    yours inherits a user variable, so those two are kept in a DPAPI file under
    %LOCALAPPDATA%\sda\keys that only your Windows account can open, and they
    reach the one server this script starts only with -UseMapKeys: as a line on
    its standard input, next to a secret made for this run. They are never in an
    environment variable, never on a command line and never printed. The page
    this script opens carries the secret after the # in its address, which a
    browser does not send, and the server gives the keys to nobody without it.
    Another program running as you can still read the file, the server's memory
    and the browser's: this stops other users, other sites, tunnels and programs
    that merely inherit an environment.

    A map key saved by an older version of this script is still a user variable.
    It is not used; -MoveKeys moves it into the file and removes the variable.

    A shell that was already open when a key was saved does not see it, so this
    script reads each one from the user store and hands it to the server itself.
    The user store is the source of truth: a corrected key takes effect in the
    same terminal, even if that terminal inherited the old value.

    Paid keys (Google Maps, Anthropic, OpenAI) are the only way this app can bill
    you, so they stay off unless you pass -AllowPaid. They are saved under private
    names (SDA_STORED_ANTHROPIC_API_KEY and so on) so other tools on this machine
    do not pick them up, and they are mapped to the well-known name only inside
    the server's environment. Without -AllowPaid, a paid key already present in
    the calling shell is removed for the server too.

    A local Ollama is picked up for the agent when it has a model that can call
    tools, and it answers first. Without -AllowPaid the server's provider list is
    always ollama, whatever the calling shell carries in SDA_LLM_PROVIDERS, and
    with no model pulled the assistant is simply unavailable. Key values are
    never printed, only names and
    whether each one is set. Every environment change the script makes is undone
    when it exits, so the calling shell is left exactly as it was.

    -WhatIf changes nothing: it stops no server, starts none, saves nothing and
    opens no browser. It prints the status table, the port it would bind, and the
    names (never values) of the variables it would hand to the server or withhold.

.PARAMETER SetKeys
    Ask for each key once (Enter keeps what is stored), check the ones that can
    be checked for free against their provider, save them, then launch.

.PARAMETER Status
    Show which keys are set and what each one unlocks, then exit.

.PARAMETER AllowPaid
    Hand the stored paid keys to the server. Without it a paid key never reaches
    the server, even if one is already set in the calling shell.

.PARAMETER UseMapKeys
    Hand the stored map keys to the server, and open the page that may ask for
    them. Google's and Cesium's content still draws only once you turn it on in
    that tab. The Google key needs -AllowPaid as well.

.PARAMETER MoveKeys
    Move a map key an older version saved as a user variable into the DPAPI
    file, remove the variable, then exit.

.PARAMETER KeyStore
    The folder of the DPAPI files. Default: %LOCALAPPDATA%\sda\keys.

.PARAMETER Port
    Port to bind. Default: the first free port from 8010 to 8019. Port 8000 is
    used only when you pass -Port 8000, so a Docker container that has not
    started yet can still publish it. A server already running from this
    checkout is restarted in place.

.PARAMETER NoBrowser
    Do not open the globe in the default browser.

.PARAMETER NoCameraImport
    Skip the one-time camera catalog import. Without the flag, a missing catalog
    (cameras.sqlite under SDA_CAMERA_DIR, else %LOCALAPPDATA%\sda\cameras) is built
    once before the server starts: about 100 MB downloaded from GitHub, a minute or two.

.EXAMPLE
    .\scripts\launch.ps1 -SetKeys

.EXAMPLE
    .\scripts\launch.ps1 -WhatIf -AllowPaid
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$SetKeys,
    [switch]$Status,
    [switch]$AllowPaid,
    [switch]$UseMapKeys,
    [switch]$MoveKeys,
    [string]$KeyStore = '',
    [int]$Port = 0,
    [switch]$NoBrowser,
    [switch]$NoCameraImport
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not $KeyStore) { $KeyStore = Join-Path $env:LOCALAPPDATA 'sda\keys' }
$OllamaUrl = 'http://127.0.0.1:11434'
# -WhatIf is honored through $DryRun. Leaving the preference on would make every
# cmdlet below echo "What if" lines, module auto-loading included.
$DryRun = [bool]$WhatIfPreference
$WhatIfPreference = $false

# Every credential the server reads, spelled exactly as the code reads it. Cost
# is what using the key can bill: PAID keys are the only way this app spends
# money, and it runs in full without any of them (NASA and Esri basemaps,
# keyless feeds, a local Ollama model for the agent).
$Keys = @(
    @{ Name = 'GOOGLE_MAPS_API_KEY';   Cost = 'PAID'; Secret = $true;  Map = $true; Unlocks = 'Google Photorealistic 3D Tiles on the globe';   From = 'console.cloud.google.com: needs billing, enable "Map Tiles API", then Credentials' }
    @{ Name = 'CESIUM_ION_TOKEN';      Cost = 'free'; Secret = $true;  Map = $true; Unlocks = 'Cesium World Terrain, and Google Photorealistic 3D cities through ion (3D cities)'; From = 'ion.cesium.com/tokens (free community account)' }
    @{ Name = 'ANTHROPIC_API_KEY';     Cost = 'PAID'; Secret = $true;  Unlocks = 'agent chat (POST /agent/chat) through Claude';  From = 'console.anthropic.com, billed per token' }
    @{ Name = 'OPENAI_API_KEY';        Cost = 'PAID'; Secret = $true;  Unlocks = 'agent chat through an OpenAI-compatible API';   From = 'platform.openai.com, OpenRouter or Groq, billed per token' }
    @{ Name = 'FIRMS_MAP_KEY';         Cost = 'free'; Secret = $true;  Unlocks = 'NASA fire detections feed';                     From = 'firms.modaps.eosdis.nasa.gov/api/map_key' }
    @{ Name = 'TOMTOM_API_KEY';        Cost = 'free'; Secret = $true;  Unlocks = 'live traffic speeds on the globe (Traffic, transit and air panel)'; From = 'developer.tomtom.com (free, no card; the simulated traffic layer works without it)' }
    @{ Name = 'AISSTREAM_API_KEY';     Cost = 'free'; Secret = $true;  Unlocks = 'ship positions feed, maritime chokepoints and dark ships'; From = 'aisstream.io' }
    @{ Name = 'MAPILLARY_TOKEN';       Cost = 'free'; Secret = $true;  Unlocks = 'Mapillary street-level pictures beside Panoramax'; From = 'mapillary.com/dashboard/developers, client token (optional; Panoramax works without it)' }
    @{ Name = 'ADSBLOL_API_KEY';       Cost = 'free'; Secret = $true;  Unlocks = 'adsb.lol beyond 500 keyless requests a day (aviation intel)'; From = 'adsb.lol (optional; the overlay works without it)' }
    @{ Name = 'ACLED_EMAIL';           Cost = 'free'; Secret = $false; Unlocks = 'ACLED political violence events on the conflict layer'; From = 'acleddata.com account (optional; the layer works without it)' }
    @{ Name = 'ACLED_PASSWORD';        Cost = 'free'; Secret = $true;  Unlocks = 'pairs with ACLED_EMAIL';                        From = 'same account' }
    @{ Name = 'OPENSKY_CLIENT_ID';     Cost = 'free'; Secret = $false; Unlocks = 'OpenSky flights, only with SDA_OPENSKY=1 (their terms: non-profit research)'; From = 'opensky-network.org account, API client' }
    @{ Name = 'OPENSKY_CLIENT_SECRET'; Cost = 'free'; Secret = $true;  Unlocks = 'pairs with OPENSKY_CLIENT_ID';                  From = 'same page as the client id' }
    @{ Name = 'SDA_SPACETRACK_USER';   Cost = 'free'; Secret = $false; Unlocks = 'Space-Track GP, TIP and CDM pulls';             From = 'space-track.org account' }
    @{ Name = 'SDA_SPACETRACK_PASS';   Cost = 'free'; Secret = $true;  Unlocks = 'pairs with SDA_SPACETRACK_USER';                From = 'space-track.org account' }
    @{ Name = 'LINZ_API_KEY';          Cost = 'free'; Secret = $true;  Unlocks = 'New Zealand land parcels on the globe (Parcels and zoning panel)'; From = 'data.linz.govt.nz, free account, then API keys (optional; other countries work without it)' }
    @{ Name = 'SDA_WEBHOOK_URLS';      Cost = 'free'; Secret = $true;  Unlocks = 'alert delivery to Slack, Discord or a webhook'; From = 'your chat tool, comma separated' }
    @{ Name = 'SDA_CONTACT_URL';       Cost = 'free'; Secret = $false; Unlocks = 'aircraft photos on the card (planespotters.net asks servers for a contact)'; From = 'a URL or email of yours that reaches you (optional; the card works without it)' }
)

# Every process-environment change goes through Set-ProcessEnv so the previous
# value is on record and Restore-ProcessEnv can put the calling shell back.
$script:EnvPrev = [ordered]@{}
$script:EnvHanded = New-Object System.Collections.Generic.List[string]
$script:EnvRemoved = New-Object System.Collections.Generic.List[string]

function Write-ProcessEnv([string]$Name, [string]$Value) {
    # The Env: provider, not [Environment]: in PowerShell 7 a variable removed
    # through the .NET call lingers as an empty name that child processes still see.
    if ($Value) {
        Set-Item -Path "Env:$Name" -Value $Value
    } else {
        Remove-Item -Path "Env:$Name" -ErrorAction SilentlyContinue
    }
}

function Set-ProcessEnv([string]$Name, [string]$Value) {
    # An empty or null value removes the variable.
    $previous = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if (-not $script:EnvPrev.Contains($Name)) { $script:EnvPrev[$Name] = $previous }
    Write-ProcessEnv $Name $Value
    if ($Value) {
        $script:EnvHanded.Add($Name)
    } elseif ($previous) {
        $script:EnvRemoved.Add($Name)
    }
}

function Restore-ProcessEnv {
    foreach ($name in @($script:EnvPrev.Keys)) { Write-ProcessEnv $name $script:EnvPrev[$name] }
    $script:EnvPrev.Clear()
}

# The user's environment, behind two functions so a test can stand in for it.
function Get-UserVariable([string]$Name) { return [Environment]::GetEnvironmentVariable($Name, 'User') }
function Set-UserVariable([string]$Name, $Value) { [Environment]::SetEnvironmentVariable($Name, $Value, 'User') }

function Get-StoredValue([string]$Name) {
    # The user store is the source of truth, so a corrected key wins in a terminal
    # that inherited the old one. A variable only this shell has is the fallback.
    foreach ($value in (Get-UserVariable $Name), [Environment]::GetEnvironmentVariable($Name, 'Process')) {
        if (-not [string]::IsNullOrWhiteSpace($value)) { return $value.Trim() }
    }
    return $null
}

# ---- the map keys: one DPAPI file each, locked to this Windows account ----

# Where an older version of this script saved a map key as a user variable.
$OldMapNames = @{ CESIUM_ION_TOKEN = 'CESIUM_ION_TOKEN'; GOOGLE_MAPS_API_KEY = 'SDA_STORED_GOOGLE_MAPS_API_KEY' }

function Get-MapKeyPath([string]$Name) { return Join-Path $KeyStore "$Name.dpapi" }

function Test-MapKey([string]$Name) { return Test-Path -LiteralPath (Get-MapKeyPath $Name) }

function Protect-Path([string]$Path) {
    # Full control for this account, nothing inherited and nobody else listed.
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer) {
        $acl = New-Object Security.AccessControl.DirectorySecurity
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($me, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
    } else {
        $acl = New-Object Security.AccessControl.FileSecurity
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($me, 'FullControl', 'Allow')
    }
    $acl.SetAccessRuleProtection($true, $false)
    $acl.AddAccessRule($rule)
    if ($item.PSObject.Methods['SetAccessControl']) {
        $item.SetAccessControl($acl)
    } else {
        [IO.FileSystemAclExtensions]::SetAccessControl($item, $acl)
    }
}

function Write-MapKey([string]$Name, [string]$Value) {
    Add-Type -AssemblyName System.Security
    if (-not (Test-Path -LiteralPath $KeyStore)) { New-Item -ItemType Directory -Path $KeyStore -Force | Out-Null }
    Protect-Path $KeyStore
    $plain = [Text.Encoding]::UTF8.GetBytes($Value)
    $sealed = [Security.Cryptography.ProtectedData]::Protect($plain, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
    $path = Get-MapKeyPath $Name
    [IO.File]::WriteAllBytes($path, $sealed)
    Protect-Path $path
}

function Read-MapKey([string]$Name) {
    $path = Get-MapKeyPath $Name
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    Add-Type -AssemblyName System.Security
    $plain = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($path), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
    return [Text.Encoding]::UTF8.GetString($plain).Trim()
}

function Get-OldMapKeys {
    # Names only.
    foreach ($key in $Keys | Where-Object { $_.Map }) {
        $old = $OldMapNames[$key.Name]
        if (Get-UserVariable $old) { [pscustomobject]@{ Name = $key.Name; Old = $old } }
    }
}

function Show-OldMapKeys {
    foreach ($found in @(Get-OldMapKeys)) {
        Write-Host "$($found.Old) is saved as a user variable, which every program you start inherits. This run does not use it. To move it into the locked file and remove the variable: .\scripts\launch.ps1 -MoveKeys"
    }
    if (Get-UserVariable 'GOOGLE_MAPS_API_KEY') {
        Write-Host 'GOOGLE_MAPS_API_KEY is a user variable of yours, perhaps for another program. This app does not use it; -SetKeys saves one for this app.'
    }
}

function Move-MapKeys {
    $old = @(Get-OldMapKeys)
    if (-not $old) { Write-Host 'No map key is saved as a user variable: nothing to move.'; return }
    foreach ($found in $old) {
        $value = "$(Get-UserVariable $found.Old)".Trim()
        if ($DryRun) { Write-Host "WhatIf: $($found.Old) would be moved; nothing is changed."; continue }
        if (Test-MapKey $found.Name) {
            Write-Host "$($found.Name) is already in the locked file, and that one is kept. The variable is removed."
        } else {
            Write-MapKey $found.Name $value
            # The variable goes only once the file reads back the same.
            if ((Read-MapKey $found.Name) -cne $value) { throw "$($found.Name) did not read back from the locked file; the variable is left as it was." }
            Write-Host "$($found.Name) is in the locked file."
        }
        Set-UserVariable $found.Old $null
        Write-Host "The user variable $($found.Old) is gone. Programs already running keep their copy until they end."
    }
}

function New-LaunchSecret {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Start-Server($Resolved, [string]$Secret) {
    # The map keys go down the server's standard input, so they are in no environment
    # and on no command line, not even the venv shim's.
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $Python
    $info.Arguments = '-m sda.api'
    $info.WorkingDirectory = $RepoRoot
    $info.UseShellExecute = $false
    foreach ($name in 'CESIUM_ION_TOKEN', 'GOOGLE_MAPS_API_KEY', 'SDA_STORED_GOOGLE_MAPS_API_KEY') {
        $info.EnvironmentVariables.Remove($name)
    }
    $info.EnvironmentVariables.Remove('SDA_KEYS_STDIN')
    if ($Secret) {
        $info.EnvironmentVariables['SDA_KEYS_STDIN'] = '1'
        $info.RedirectStandardInput = $true
    }
    $started = [Diagnostics.Process]::Start($info)
    if ($Secret) {
        $line = @{ launch = $Secret }
        foreach ($item in $Resolved | Where-Object { $_.Handed }) { $line[$item.Name] = Read-MapKey $item.Name }
        $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json $line -Compress) + "`n")
        $started.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
        $started.StandardInput.BaseStream.Flush()
        $started.StandardInput.Close()
    }
    return $started
}

function Get-PageAddress([string]$Url, [string]$Secret) {
    # After the #: a browser does not send it, so it is in no request and no log.
    if ($Secret) { return "$Url/worldview#launch=$Secret" }
    return "$Url/worldview"
}

function Get-StoreName($Key) {
    # A paid key is saved under a private name so other tools on this machine do
    # not find it under the name they read and start billing it.
    if ($Key.Cost -eq 'PAID') { return "SDA_STORED_$($Key.Name)" }
    return $Key.Name
}

function Resolve-Keys {
    # One pass over the stores, before the launcher touches the process
    # environment: what is stored, and what this run would hand to the server.
    foreach ($key in $Keys) {
        $item = [pscustomobject]@{
            Name = $key.Name; Cost = $key.Cost; Unlocks = $key.Unlocks
            Stored = $false; Ambient = $false; Present = $false; Withheld = $false; Value = $null
            Map = [bool]$key.Map; Handed = $false
        }
        if ($key.Map) {
            # Presence only: the file is opened when the server starts, and not before.
            $item.Stored = Test-MapKey $key.Name
            $item.Present = $item.Stored
            $item.Handed = $item.Stored -and $UseMapKeys -and ($key.Cost -ne 'PAID' -or $AllowPaid)
            $item.Withheld = $item.Stored -and -not $item.Handed
        } elseif ($key.Cost -eq 'PAID') {
            $stored = Get-StoredValue (Get-StoreName $key)
            $ambient = Get-StoredValue $key.Name
            $item.Stored = [bool]$stored
            $item.Ambient = [bool]$ambient
            $item.Present = [bool]($stored -or $ambient)
            if ($AllowPaid) {
                $item.Value = if ($stored) { $stored } else { $ambient }
            } else {
                $item.Withheld = $item.Present
            }
        } else {
            $item.Value = Get-StoredValue $key.Name
            $item.Present = [bool]$item.Value
        }
        $item
    }
}

function Test-Key([string]$Name, [string]$Value) {
    # 'ok', 'unchecked' (no free check exists) or a one-line reason. The key
    # itself never appears in what is returned. GOOGLE_MAPS_API_KEY has no free
    # check: every endpoint that accepts it is a billable request.
    $request = $null
    switch ($Name) {
        # A token restricted to the page's URL answers only a request that names that page.
        'CESIUM_ION_TOKEN'    { $request = @{ Uri = "https://api.cesium.com/v1/assets/1/endpoint?access_token=$Value"; Headers = @{ 'Referer' = "http://127.0.0.1:$(if ($Port) { $Port } else { 8010 })/" } } }
        'ANTHROPIC_API_KEY'   { $request = @{ Uri = 'https://api.anthropic.com/v1/models'; Headers = @{ 'x-api-key' = $Value; 'anthropic-version' = '2023-06-01' } } }
    }
    if (-not $request) { return 'unchecked' }
    try {
        Invoke-WebRequest @request -UseBasicParsing -TimeoutSec 20 | Out-Null
        return 'ok'
    } catch {
        $code = 0
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        if ($code) { return "the provider answered HTTP $code" }
        return 'the provider could not be reached'
    }
}

function Find-OllamaModel([string]$BaseUrl) {
    # The agent drives typed tools, so only models that can call tools qualify.
    try {
        $tags = Invoke-RestMethod -Uri "$BaseUrl/api/tags" -TimeoutSec 3
    } catch {
        return $null
    }
    $names = @($tags.models | ForEach-Object { $_.name })
    foreach ($prefix in 'llama3.1', 'qwen2.5') {
        $hit = $names | Where-Object { $_ -like "$prefix*" } | Select-Object -First 1
        if ($hit) { return $hit }
    }
    return $null
}

function Get-AgentModel {
    # Asked once per run, against the Ollama the user configured or the default.
    if (-not $script:ModelChecked) {
        $script:ModelChecked = $true
        $base = if ($env:SDA_OLLAMA_URL) { $env:SDA_OLLAMA_URL.TrimEnd('/') } else { $OllamaUrl }
        $script:AgentModel = Find-OllamaModel $base
    }
    return $script:AgentModel
}

function Show-Status($Resolved) {
    foreach ($item in $Resolved) {
        $state = if ($item.Present) { 'set' } else { '-' }
        $note = ''
        if ($item.Map) {
            $note = if (-not $item.Present) { '' } elseif ($item.Handed) { '  [locked file; handed over]' } else { '  [locked file; withheld]' }
        } elseif ($item.Cost -eq 'PAID') {
            $where = if ($item.Stored) { 'stored' } elseif ($item.Ambient) { 'own name only' } else { 'not stored' }
            $fate = if (-not $item.Present) { '' } elseif ($item.Withheld) { '; withheld' } else { '; handed over' }
            $note = "  [$where$fate]"
        }
        Write-Host ('{0,-22} {1,-4} {2,-5} {3}{4}' -f $item.Name, $state, $item.Cost, $item.Unlocks, $note)
    }
    $model = Get-AgentModel
    $ollama = if ($model) { "running, agent will use $model" } else { 'not running, or no tool-calling model pulled' }
    Write-Host ('{0,-22} {1,-4} {2,-5} {3}' -f 'local Ollama', '', 'free', $ollama)
    # Presence of the CLI only: nothing about sign-in or credentials is read or shown.
    $claudeCli = Get-Command claude -ErrorAction SilentlyContinue
    $claudeNote = if ($claudeCli) { 'installed; the owner-only assistant answers on your Claude plan' } else { 'not installed, so the owner-only assistant is off' }
    Write-Host ('{0,-22} {1,-4} {2,-5} {3}' -f 'claude CLI', '', 'plan', $claudeNote)

    $paidAgent = @($Resolved | Where-Object { $_.Value -and ($_.Name -eq 'ANTHROPIC_API_KEY' -or $_.Name -eq 'OPENAI_API_KEY') })
    if (-not $model -and -not $paidAgent) {
        Write-Host 'Agent chat is off. Turn it on with: ollama pull llama3.1  (or save a paid key with -SetKeys and pass -AllowPaid)'
    }
    $mapKept = @($Resolved | Where-Object { $_.Map -and $_.Withheld } | ForEach-Object { $_.Name })
    if ($mapKept) {
        Write-Host "Map keys stored but withheld from the server: $($mapKept -join ', '). -UseMapKeys hands them over (Google's needs -AllowPaid too)."
    }
    Show-OldMapKeys
    $withheld = @($Resolved | Where-Object { $_.Withheld -and -not $_.Map } | ForEach-Object { $_.Name })
    if ($withheld) {
        Write-Host "Paid keys stored or present but withheld from the server: $($withheld -join ', '). -AllowPaid turns them on."
    }
    $canBill = @($Resolved | Where-Object { $_.Cost -eq 'PAID' -and ($_.Value -or $_.Handed) } | ForEach-Object { $_.Name })
    if ($canBill) {
        Write-Host "Can bill on this run: $($canBill -join ', ')"
    } else {
        Write-Host 'Nothing set here can bill you.'
    }
}

function Read-Keys {
    [CmdletBinding(SupportsShouldProcess)]
    param()
    Write-Host 'Enter each key, or press Enter to keep what is stored. Secret values are not echoed.'
    foreach ($key in $Keys) {
        $store = Get-StoreName $key
        $current = if ($key.Map) {
            if (Test-MapKey $key.Name) { 'in the locked file' } else { 'not stored' }
        } elseif ($key.Cost -eq 'PAID') {
            if (Get-StoredValue $store) { 'stored' }
            elseif (Get-StoredValue $key.Name) { 'not stored, but present under its own name' }
            else { 'not stored' }
        } else {
            if (Get-StoredValue $store) { 'set' } else { 'not set' }
        }
        Write-Host ''
        Write-Host "$($key.Name) ($current, $($key.Cost)): $($key.Unlocks)"
        Write-Host "  from: $($key.From)"
        if ($key.Map) { Write-Host "  saved in $KeyStore, which only your Windows account can open, and handed to the server only with -UseMapKeys$(if ($key.Cost -eq 'PAID') { ' -AllowPaid' })" }
        elseif ($key.Cost -eq 'PAID') { Write-Host "  saved as $store, and handed to the server only with -AllowPaid" }
        if ($key.Secret) {
            $secure = Read-Host '  value' -AsSecureString
            $value = (New-Object System.Net.NetworkCredential('', $secure)).Password
        } else {
            $value = Read-Host '  value'
        }
        $value = "$value".Trim()
        if (-not $value) { continue }
        $result = Test-Key $key.Name $value
        if (-not $PSCmdlet.ShouldProcess($store, 'Save to the user environment')) {
            Write-Host '  not saved'
            continue
        }
        if ($key.Map) { Write-MapKey $key.Name $value } else { Set-UserVariable $store $value }
        switch ($result) {
            'ok'        { Write-Host '  saved, accepted by the provider' }
            'unchecked' { Write-Host '  saved (no free check exists for this one)' }
            default     { Write-Host "  saved, but $result" }
        }
    }
    Write-Host ''
}

function Get-Listener([int]$LocalPort) {
    $conn = Get-NetTCPConnection -LocalPort $LocalPort -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $conn) { return $null }
    $process = $null
    try { $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)" -ErrorAction Stop } catch { }
    if ($process) { return $process }
    # Something listens but its process does not resolve (it just exited, or it is
    # not ours to read). The port is taken, and the listener is not our server.
    return [pscustomobject]@{
        ProcessId = $conn.OwningProcess; ParentProcessId = -1; CommandLine = $null; Unresolved = $true
        Name = "an unidentified process (PID $($conn.OwningProcess))"
    }
}

function Test-OwnServer($Process) {
    # Only a server started from this checkout is ours to stop.
    if (-not $Process -or $Process.Unresolved -or -not $Process.CommandLine) { return $false }
    $fromHere = $Process.CommandLine.IndexOf($Python, [StringComparison]::OrdinalIgnoreCase) -ge 0
    return $fromHere -and $Process.CommandLine -match '-m\s+sda\.api'
}

function Find-Port {
    # 8000 is skipped on purpose: Docker Desktop may not have published it yet.
    $candidates = if ($Port) { @($Port) } else { 8010..8019 }
    foreach ($candidate in $candidates) {
        $owner = Get-Listener $candidate
        if (Test-OwnServer $owner) { return [pscustomobject]@{ Port = $candidate; Replace = $owner } }
    }
    foreach ($candidate in $candidates) {
        $owner = Get-Listener $candidate
        if (-not $owner) { return [pscustomobject]@{ Port = $candidate; Replace = $null } }
        Write-Host "Port $candidate belongs to $($owner.Name); leaving it alone"
    }
    throw "No free port among: $($candidates -join ', ')"
}

if ($MoveKeys) { Move-MapKeys; return }
$resolved = @(Resolve-Keys)
if ($Status) { Show-Status $resolved; return }
if (-not (Test-Path $Python)) { throw "No virtualenv at $Python. Create it and run: pip install -e ." }
if ($SetKeys) {
    if ($DryRun) {
        Write-Host 'WhatIf: -SetKeys would ask for each key and save it to the user environment; skipped.'
    } else {
        Read-Keys -WhatIf:$DryRun
        $resolved = @(Resolve-Keys)
    }
}

try {
    Show-Status $resolved

    foreach ($item in $resolved) {
        if ($item.Map) {
            # Out of this shell for the run: the camera import and the browser start from here.
            Set-ProcessEnv $item.Name $null
            Set-ProcessEnv "SDA_STORED_$($item.Name)" $null
            continue
        }
        if ($item.Cost -eq 'PAID') {
            # The server never reads the private copy, so it does not get one.
            Set-ProcessEnv "SDA_STORED_$($item.Name)" $null
            # Without -AllowPaid this clears a key the shell already carried.
            if (-not $item.Value) { Set-ProcessEnv $item.Name $null }
        }
        if ($item.Value) { Set-ProcessEnv $item.Name $item.Value }
    }

    $model = Get-AgentModel
    if ($model) {
        if (-not $env:SDA_OLLAMA_URL) { Set-ProcessEnv 'SDA_OLLAMA_URL' $OllamaUrl }
        if (-not $env:SDA_OLLAMA_MODEL) { Set-ProcessEnv 'SDA_OLLAMA_MODEL' $model }
    }
    if ($AllowPaid) {
        if ($model) {
            if ($env:SDA_LLM_PROVIDERS) {
                Write-Host "SDA_LLM_PROVIDERS is already set to $($env:SDA_LLM_PROVIDERS); leaving it"
            } else {
                Set-ProcessEnv 'SDA_LLM_PROVIDERS' 'ollama,anthropic,openai'
                Write-Host 'Agent providers, in order: ollama,anthropic,openai'
            }
        }
    } else {
        # No paid key reaches the server without -AllowPaid, so it must not be told
        # to try one either. The server skips a provider that is cooling down and
        # falls through to the next, and a list inherited from the calling shell
        # (for example anthropic,openai,ollama) names providers it cannot use. The
        # list is forced even when no model was found, so it never carries a name
        # the run cannot honour.
        if ($env:SDA_LLM_PROVIDERS -and $env:SDA_LLM_PROVIDERS -ne 'ollama') {
            Write-Host 'SDA_LLM_PROVIDERS from the calling shell is replaced with ollama for this run'
        }
        Set-ProcessEnv 'SDA_LLM_PROVIDERS' 'ollama'
        if ($model) {
            Write-Host 'Agent providers, in order: ollama'
        } else {
            Write-Host 'No Ollama model with tool calling was found, so the assistant will be unavailable until one is pulled (ollama pull llama3.1).'
        }
    }
    # CelesTrak refuses a second download of a group inside its two-hour update
    # window, so without the last good catalog on disk a restart shrinks the globe
    # to the small bundled set.
    if (-not $env:SDA_TLE_CACHE_DIR) { Set-ProcessEnv 'SDA_TLE_CACHE_DIR' (Join-Path $env:LOCALAPPDATA 'sda\tle-cache') }

    $choice = Find-Port
    $boundPort = $choice.Port
    Set-ProcessEnv 'SDA_PORT' "$boundPort"
    $url = "http://127.0.0.1:$boundPort"

    if ($DryRun) {
        Write-Host 'WhatIf: nothing is stopped, started, saved or opened.'
        if ($choice.Replace) {
            Write-Host "  Port $boundPort : a server from this checkout runs there (PID $($choice.Replace.ProcessId)) and would be restarted"
        } else {
            Write-Host "  Port $boundPort : free, a new server would bind it"
        }
        Write-Host "  Variables handed to the server: $($script:EnvHanded -join ', ')"
        $removed = if ($script:EnvRemoved.Count) { $script:EnvRemoved -join ', ' } else { 'none' }
        Write-Host "  Variables removed from its environment: $removed"
        $mapText = @($resolved | Where-Object { $_.Handed } | ForEach-Object { $_.Name })
        Write-Host "  Map keys handed over on standard input: $(if ($mapText) { $mapText -join ', ' } else { 'none' })"
        $withheld = @($resolved | Where-Object { $_.Withheld -and -not $_.Map } | ForEach-Object { $_.Name })
        $withheldText = if ($withheld) { "$($withheld -join ', ') (-AllowPaid turns them on)" } else { 'none' }
        Write-Host "  Paid keys withheld: $withheldText"
        return
    }

    if ($choice.Replace) {
        Write-Host "Restarting the server already on port $boundPort (PID $($choice.Replace.ProcessId))"
        Stop-Process -Id $choice.Replace.ProcessId -Force
        for ($i = 0; $i -lt 40 -and (Get-Listener $boundPort); $i++) { Start-Sleep -Milliseconds 250 }
    }

    if (-not $NoCameraImport) {
        $camDir = [Environment]::GetEnvironmentVariable('SDA_CAMERA_DIR', 'Process')
        if (-not $camDir) { $camDir = [Environment]::GetEnvironmentVariable('SDA_CAMERA_DIR', 'User') }
        if (-not $camDir) { $camDir = Join-Path $env:LOCALAPPDATA 'sda\cameras' }
        if (-not (Test-Path (Join-Path $camDir 'cameras.sqlite'))) {
            Write-Host "No camera catalog in $camDir yet: importing it once (about 100 MB, -NoCameraImport skips this)"
            & $Python -m sda.cameras import
            if ($LASTEXITCODE -ne 0) { Write-Warning 'Camera import failed; the CCTV layer will say so. The server starts anyway.' }
        }
    }

    $secret = if ($UseMapKeys) { New-LaunchSecret } else { '' }
    $server = Start-Server $resolved $secret
    try {
        $ready = $false
        for ($i = 0; $i -lt 60 -and -not $server.HasExited; $i++) {
            try {
                Invoke-WebRequest -Uri "$url/health" -UseBasicParsing -TimeoutSec 2 | Out-Null
                $ready = $true
                break
            } catch {
                Start-Sleep -Seconds 1
            }
        }
        if (-not $ready) { throw "The server did not answer on $url/health" }
        Write-Host "Globe: $url/worldview   (Ctrl+C here stops the server)"
        if (-not $NoBrowser) { Start-Process (Get-PageAddress $url $secret) }
        elseif ($secret) { Write-Host 'The map keys need the page this script opens, so they stay unused with -NoBrowser.' }
        $server.WaitForExit()
    } finally {
        if (-not $server.HasExited) { Stop-Process -Id $server.Id -Force }
        # The venv python.exe is a shim that runs the real interpreter as a child,
        # so the listener can outlive it. Stop it only when it is that child: a
        # second launcher may already have restarted the port with its own server.
        $left = Get-Listener $boundPort
        if ($left -and -not $left.Unresolved -and $left.ParentProcessId -eq $server.Id) { Stop-Process -Id $left.ProcessId -Force }
    }
} finally {
    Restore-ProcessEnv
}
