# trades-a1v2 installer for Windows PowerShell (separate from the v1 installer).
#
# One-liner (paste into PowerShell) - works when the GitHub repo is public:
#   irm https://raw.githubusercontent.com/jeremiaholex-lab/trades-ai/master/trades-a1v2/install.ps1 | iex
#
# While the repo is private, use git credentials instead:
#   git clone https://github.com/jeremiaholex-lab/trades-ai.git $HOME\trades-ai-src; & $HOME\trades-ai-src\trades-a1v2\install.ps1
#
# What it does:
#   1. Obtains the repo (git clone or ZIP download) unless run from a local clone
#   2. Copies ONLY the trades-a1v2 folder to $HOME\trades-a1v2 (the v1 install
#      at $HOME\trades-ai is never touched; runtime state like .env/.venv/journal
#      is never copied)
#   3. Checks for Python 3.12+ (offers winget install if missing)
#   4. Asks in-terminal for Alpaca PAPER keys, optional LLM key/base/model, and
#      optional Discord webhook; writes them to trades-a1v2's own .env
#      (an existing filled .env can be reused instead of retyping)
#   5. Creates .venv and installs (pip install -e ".[dev]")
#   6. Offers one safe dry-run cycle (places no orders)
# Keys are only written to the local trades-a1v2 .env. They are never sent
# anywhere, printed, or committed (gitignored).
#
# Optional overrides (mainly for testing):
#   $env:TRADES_AI_V2_DIR        install folder (default: $HOME\trades-a1v2)
#   $env:TRADES_AI_SRC_DIR       local repo root to copy from (skips download)
#   $env:TRADES_AI_STAGING_DIR   download staging folder (default: $HOME\trades-ai-src)
#   $env:TRADES_AI_REPO_URL      git URL (default: the GitHub repo below)
#   $env:TRADES_AI_BRANCH        branch (default: master)
#   $env:TRADES_AI_USE_ZIP=1     force ZIP download instead of git clone
#   $env:TRADES_AI_SKIP_INSTALL=1  skip venv/pip install and the dry-run offer

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Invoke-Native([string]$FilePath, [string[]]$ArgumentList) {
    $oldPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $FilePath @ArgumentList
    }
    finally {
        $ErrorActionPreference = $oldPreference
    }
}

function Invoke-Checked([string]$FilePath, [string[]]$ArgumentList, [string]$What) {
    Write-Host "    $What"
    Invoke-Native $FilePath $ArgumentList
    if ($LASTEXITCODE -ne 0) {
        throw "$What failed (exit code $LASTEXITCODE)"
    }
}

function ConvertFrom-Secure([System.Security.SecureString]$Secure) {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function Read-Required([string]$PromptText, [switch]$Secure) {
    while ($true) {
        if ($Secure) {
            $plain = ConvertFrom-Secure (Read-Host -Prompt $PromptText -AsSecureString)
        }
        else {
            $plain = (Read-Host -Prompt $PromptText).Trim()
        }
        if (-not [string]::IsNullOrWhiteSpace($plain)) {
            return $plain
        }
        Write-Host '    (required - please try again)' -ForegroundColor Yellow
    }
}

function Read-Optional([string]$PromptText, [string]$DefaultValue = '') {
    $answer = Read-Host -Prompt $PromptText
    if ($null -eq $answer) {
        $answer = ''
    }
    $answer = $answer.Trim()
    if ([string]::IsNullOrWhiteSpace($answer)) {
        return $DefaultValue
    }
    return $answer
}

function Read-OptionalSecure([string]$PromptText) {
    $value = Read-Host -Prompt $PromptText -AsSecureString
    if ($value.Length -eq 0) {
        return ''
    }
    return ConvertFrom-Secure $value
}

function Format-EnvValue([string]$Value) {
    if ($Value -match '[\s#"]') {
        return '"' + ($Value -replace '"', '\"') + '"'
    }
    return $Value
}

function Get-EnvValues([string]$Path) {
    $values = @{}
    if (-not (Test-Path $Path)) {
        return $values
    }
    foreach ($line in (Get-Content -LiteralPath $Path)) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) {
            continue
        }
        $parts = $trimmed.Split('=', 2)
        $values[$parts[0].Trim()] = $parts[1].Trim().Trim('"').Trim("'")
    }
    return $values
}

function Copy-Tree([string]$From, [string]$To) {
    $skipDirs = @('.venv', '.cache', '.pytest_cache', '__pycache__', 'reports', 'logs', '.git')
    $skipFiles = @('.env', 'journal.sqlite')
    $base = $From.TrimEnd('\') + '\'
    Get-ChildItem -LiteralPath $From -Recurse -File | ForEach-Object {
        $rel = $_.FullName.Substring($base.Length)
        $segments = $rel -split '\\'
        if ($segments | Where-Object { $skipDirs -contains $_ }) { return }
        if ($skipFiles -contains $_.Name) { return }
        if ($_.Name.EndsWith('.egg-info') -or $_.Extension -eq '.pyc') { return }
        $dest = Join-Path $To $rel
        New-Item -ItemType Directory -Path (Split-Path $dest -Parent) -Force | Out-Null
        Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
    }
}

function Get-PythonVersion([string]$Exe, [string[]]$Prefix) {
    $out = & $Exe @Prefix '--version' 2>$null
    if ($LASTEXITCODE -ne 0 -or $null -eq $out) {
        return $null
    }
    $line = ($out | Select-Object -First 1).ToString()
    if ($line -match 'Python (\d+)\.(\d+)') {
        return [version]("$($Matches[1]).$($Matches[2])")
    }
    return $null
}

function Find-Python {
    $candidates = @()
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($v in @('3.12', '3.13', '3.14')) {
            $candidates += @{ Exe = 'py'; Prefix = @("-$v") }
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $candidates += @{ Exe = 'python'; Prefix = @() }
    }
    foreach ($candidate in $candidates) {
        $version = Get-PythonVersion $candidate.Exe $candidate.Prefix
        if ($null -ne $version -and $version -ge [version]'3.12') {
            return [pscustomobject]@{ Exe = $candidate.Exe; Prefix = $candidate.Prefix; Version = $version }
        }
    }
    return $null
}

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user"
}

# --- configuration -----------------------------------------------------------
$RepoUrl = 'https://github.com/jeremiaholex-lab/trades-ai.git'
if ($env:TRADES_AI_REPO_URL) { $RepoUrl = $env:TRADES_AI_REPO_URL }
$Branch = 'master'
if ($env:TRADES_AI_BRANCH) { $Branch = $env:TRADES_AI_BRANCH }
$InstallDir = Join-Path $HOME 'trades-a1v2'
if ($env:TRADES_AI_V2_DIR) { $InstallDir = $env:TRADES_AI_V2_DIR }
$StagingDir = Join-Path $HOME 'trades-ai-src'
if ($env:TRADES_AI_STAGING_DIR) { $StagingDir = $env:TRADES_AI_STAGING_DIR }
$SkipInstall = ($env:TRADES_AI_SKIP_INSTALL -eq '1')
$ForceZip = ($env:TRADES_AI_USE_ZIP -eq '1')

$pushed = $false
try {
    Write-Host ''
    Write-Host 'trades-a1v2 installer (separate from v1 - installs to its own folder)' -ForegroundColor Green
    Write-Host 'Installing to: ' -NoNewline
    Write-Host $InstallDir -ForegroundColor Yellow

    # --- 1. locate the trades-a1v2 source -----------------------------------
    $SourceDir = $null
    if ($env:TRADES_AI_SRC_DIR) {
        $SourceDir = Join-Path $env:TRADES_AI_SRC_DIR 'trades-a1v2'
        Write-Step "Source override: $SourceDir"
    }
    elseif ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'pyproject.toml'))) {
        $SourceDir = $PSScriptRoot
        Write-Step "Source (local clone): $SourceDir"
    }
    else {
        Write-Step "Downloading repo ($Branch) to staging: $StagingDir"
        if (Test-Path (Join-Path $StagingDir 'trades-a1v2\pyproject.toml')) {
            Write-Host '    Existing staging clone found - updating it'
            if (Get-Command git -ErrorAction SilentlyContinue) {
                Invoke-Native 'git' @('-C', $StagingDir, 'pull', '--ff-only')
                if ($LASTEXITCODE -ne 0) {
                    Write-Host '    (git pull failed - keeping staging copy as-is)' -ForegroundColor Yellow
                }
            }
        }
        elseif (Test-Path $StagingDir) {
            throw "Staging folder exists but is not a trades-ai clone: $StagingDir`nRemove it, or choose another:  `$env:TRADES_AI_STAGING_DIR = 'C:\path\elsewhere'"
        }
        else {
            $git = Get-Command git -ErrorAction SilentlyContinue
            if ($git -and -not $ForceZip) {
                Invoke-Checked 'git' @('clone', '--branch', $Branch, $RepoUrl, $StagingDir) 'git clone'
            }
            else {
                $zipUrl = ($RepoUrl -replace '\.git$', '') + "/archive/refs/heads/$Branch.zip"
                $zipPath = Join-Path $env:TEMP "trades-ai-$Branch.zip"
                $extractPath = Join-Path $env:TEMP ("trades-ai-" + [guid]::NewGuid().ToString('N'))
                Write-Host "    git not found (or ZIP forced) - downloading $zipUrl"
                Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath
                Expand-Archive -LiteralPath $zipPath -DestinationPath $extractPath -Force
                $unzipped = Join-Path $extractPath "trades-ai-$Branch"
                if (-not (Test-Path $unzipped)) {
                    throw "Downloaded archive did not contain the expected folder: $unzipped"
                }
                Move-Item -LiteralPath $unzipped -Destination $StagingDir
                Remove-Item -LiteralPath $zipPath -Force -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $extractPath -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        $SourceDir = Join-Path $StagingDir 'trades-a1v2'
    }
    if (-not (Test-Path (Join-Path $SourceDir 'pyproject.toml'))) {
        throw "trades-a1v2 source looks incomplete (no pyproject.toml in $SourceDir)"
    }

    # --- 2. copy trades-a1v2 into the install folder (v1 untouched) ----------
    $sourceFull = [IO.Path]::GetFullPath($SourceDir).TrimEnd('\')
    $installFull = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
    if ($sourceFull -eq $installFull) {
        Write-Step "Installing in place: $InstallDir"
    }
    else {
        if ((Test-Path $InstallDir) -and -not (Test-Path (Join-Path $InstallDir 'pyproject.toml')) -and (Get-ChildItem -LiteralPath $InstallDir -Force | Select-Object -First 1)) {
            throw "Install folder already exists but is not a trades-a1v2 checkout: $InstallDir`nRemove it, or choose another:  `$env:TRADES_AI_V2_DIR = 'C:\path\elsewhere'"
        }
        Write-Step "Copying trades-a1v2 to $InstallDir (runtime state excluded)..."
        Copy-Tree $SourceDir $InstallDir
    }

    Push-Location $InstallDir
    $pushed = $true

    # --- 3. Python -----------------------------------------------------------
    Write-Step 'Checking Python 3.12+...'
    $python = Find-Python
    if (-not $python -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Host '    Python not found - installing Python 3.12 via winget...'
        Invoke-Native 'winget' @('install', '--id', 'Python.Python.3.12', '-e', '--accept-package-agreements', '--accept-source-agreements')
        Refresh-Path
        $python = Find-Python
    }
    if (-not $python) {
        throw "Python 3.12 or newer was not found. Install it from https://www.python.org/downloads/ then re-run the installer."
    }
    Write-Host "    Found Python $($python.Version) via $($python.Exe) $($python.Prefix -join ' ')"

    # --- 4. credentials: Alpaca (required), LLM + Discord (optional) ---------
    Write-Step 'trades-a1v2 credentials'
    Write-Host '    Get PAPER keys (never live keys) at: https://app.alpaca.markets/paper -> API Keys -> Generate new key'
    $envPath = Join-Path $InstallDir '.env'
    $existing = Get-EnvValues $envPath
    $reuse = $false
    if ($existing['ALPACA_API_KEY'] -and $existing['ALPACA_SECRET_KEY']) {
        $answer = Read-Host 'Existing credentials found in .env. Reuse them? [Y/n]'
        if ($answer -ne 'n' -and $answer -ne 'no') {
            $reuse = $true
        }
    }

    if ($reuse) {
        Write-Host '    Reusing existing trades-a1v2 .env credentials (unchanged).'
    }
    else {
        Write-Host '    Alpaca (required):'
        $apiKey = Read-Required 'Alpaca Paper API Key ID'
        $secretKey = Read-Required 'Alpaca Paper Secret Key (hidden)' -Secure

        Write-Host '    LLM for the AI decision layer (optional - press Enter to skip each):'
        $llmKey = Read-OptionalSecure 'LLM API key (optional, press Enter to skip)'
        $llmBase = ''
        $llmModel = ''
        if (-not [string]::IsNullOrWhiteSpace($llmKey)) {
            $llmBase = Read-Optional 'LLM base URL [https://api.openai.com/v1]' 'https://api.openai.com/v1'
            $llmModel = Read-Optional 'LLM model [gpt-4o-mini]' 'gpt-4o-mini'
        }

        Write-Host '    Discord alerts (optional):'
        $discordUrl = Read-Optional 'Discord webhook URL (optional, press Enter to skip)'

        if (Test-Path $envPath) {
            $backup = Join-Path $InstallDir (".env.bak-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
            Copy-Item -LiteralPath $envPath -Destination $backup
            Write-Host "    Existing .env backed up to $backup"
        }
        $envLines = @(
            '# trades-a1v2 credentials - PAPER trading. Never commit or share this file.',
            "ALPACA_API_KEY=$(Format-EnvValue $apiKey)",
            "ALPACA_SECRET_KEY=$(Format-EnvValue $secretKey)"
        )
        if (-not [string]::IsNullOrWhiteSpace($llmKey)) {
            $envLines += "LLM_BASE_URL=$(Format-EnvValue $llmBase)"
            $envLines += "LLM_API_KEY=$(Format-EnvValue $llmKey)"
            $envLines += "LLM_MODEL=$(Format-EnvValue $llmModel)"
        }
        if (-not [string]::IsNullOrWhiteSpace($discordUrl)) {
            $envLines += "DISCORD_WEBHOOK_URL=$(Format-EnvValue $discordUrl)"
        }
        $envText = ($envLines -join "`r`n") + "`r`n"
        [IO.File]::WriteAllText($envPath, $envText, (New-Object Text.UTF8Encoding $false))
        $apiKey = $null; $secretKey = $null; $llmKey = $null; $discordUrl = $null
        Write-Host "    Wrote $envPath"
    }

    # --- 5. venv + install ---------------------------------------------------
    $venvPython = Join-Path $InstallDir '.venv\Scripts\python.exe'
    if ($SkipInstall) {
        Write-Step 'Skipping venv/install (TRADES_AI_SKIP_INSTALL=1)'
    }
    else {
        Write-Step 'Creating virtualenv and installing trades-a1v2...'
        if (-not (Test-Path $venvPython)) {
            Invoke-Checked $python.Exe (@($python.Prefix) + @('-m', 'venv', '.venv')) 'python -m venv .venv'
        }
        Invoke-Checked $venvPython @('-m', 'pip', 'install', '--upgrade', 'pip') 'pip upgrade'
        Invoke-Checked $venvPython @('-m', 'pip', 'install', '-e', '.[dev]') 'pip install -e .[dev]'
    }

    # --- 6. done + optional dry-run ------------------------------------------
    Write-Host ''
    Write-Host 'Done. trades-a1v2 is separate from v1 (~/trades-ai untouched). Run it from its own folder:' -ForegroundColor Green
    Write-Host "    cd `"$InstallDir`""
    Write-Host '    .\.venv\Scripts\Activate.ps1'
    Write-Host '    trades-ai run --once --dry-run   # safe first cycle, places no orders (AI shadow decisions logged)'
    Write-Host '    trades-ai run                    # baseline paper + AI shadow decisions every cycle'
    Write-Host '    trades-ai ai-eval                # shadow scorecard once enough decisions accumulate'
    Write-Host '    trades-ai ai-review              # weekly offline review with proposals for your approval'
    Write-Host 'If activation is blocked, run once:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned'

    if (-not $SkipInstall) {
        $answer = Read-Host 'Run one safe dry-run cycle now (places no orders)? [Y/n]'
        if ($answer -ne 'n' -and $answer -ne 'no') {
            Write-Step 'Dry-run cycle...'
            $tradeExe = Join-Path $InstallDir '.venv\Scripts\trades-ai.exe'
            if (Test-Path $tradeExe) {
                Invoke-Native $tradeExe @('run', '--once', '--dry-run')
            }
            else {
                Invoke-Native $venvPython @('-m', 'trades_ai.runner.main', 'run', '--once', '--dry-run')
            }
            if ($LASTEXITCODE -ne 0) {
                Write-Host '    Dry-run did not finish cleanly - check the credentials in .env and try:' -ForegroundColor Yellow
                Write-Host '    trades-ai run --once --dry-run'
            }
        }
    }
}
finally {
    if ($pushed) {
        Pop-Location
    }
}
