# trades-ai installer for Windows PowerShell.
#
# One-liner (paste into PowerShell):
#   irm https://raw.githubusercontent.com/jeremiaholex-lab/trades-ai/master/install.ps1 | iex
#
# What it does:
#   1. Downloads this repo to $HOME\trades-ai (git clone, or ZIP if git is absent)
#   2. Checks for Python 3.12+ (offers winget install if missing)
#   3. Asks for your Alpaca PAPER keys in the terminal and writes them to .env
#   4. Creates .venv and installs the bot (pip install -e .)
#   5. Offers one safe dry-run cycle (places no orders)
# Your keys are only written to the local .env file. They are never sent anywhere.
#
# Optional overrides (mainly for testing):
#   $env:TRADES_AI_DIR          install folder (default: $HOME\trades-ai)
#   $env:TRADES_AI_REPO_URL     git URL       (default: the GitHub repo below)
#   $env:TRADES_AI_BRANCH       branch        (default: master)
#   $env:TRADES_AI_USE_ZIP=1    force ZIP download instead of git clone
#   $env:TRADES_AI_SKIP_INSTALL=1  skip venv/pip install and the dry-run offer

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Invoke-Native([string]$FilePath, [string[]]$ArgumentList) {
    # Native tools write progress to stderr; on PowerShell 5.1 that becomes a
    # terminating NativeCommandError under 'Stop'. Run them under 'Continue'
    # and let callers check $LASTEXITCODE explicitly.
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
$InstallDir = Join-Path $HOME 'trades-ai'
if ($env:TRADES_AI_DIR) { $InstallDir = $env:TRADES_AI_DIR }
$SkipInstall = ($env:TRADES_AI_SKIP_INSTALL -eq '1')
$ForceZip = ($env:TRADES_AI_USE_ZIP -eq '1')

$pushed = $false
try {
    Write-Host ''
    Write-Host 'trades-ai installer' -ForegroundColor Green
    Write-Host 'Paper trading bot for Alpaca. Installing to: ' -NoNewline
    Write-Host $InstallDir -ForegroundColor Yellow

    # --- 1. download ---------------------------------------------------------
    if (Test-Path (Join-Path $InstallDir 'pyproject.toml')) {
        Write-Step "Existing trades-ai checkout found, keeping it: $InstallDir"
        if ((Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $InstallDir '.git'))) {
            Invoke-Native 'git' @('-C', $InstallDir, 'pull', '--ff-only')
            if ($LASTEXITCODE -ne 0) {
                Write-Host '    (git pull failed - keeping your local copy as-is)' -ForegroundColor Yellow
            }
        }
    }
    elseif (Test-Path $InstallDir) {
        throw "Folder already exists but is not a trades-ai checkout: $InstallDir`nRemove it, or point the installer elsewhere:  `$env:TRADES_AI_DIR = 'C:\path\elsewhere'"
    }
    else {
        Write-Step "Downloading trades-ai ($Branch)..."
        $git = Get-Command git -ErrorAction SilentlyContinue
        if ($git -and -not $ForceZip) {
            Invoke-Checked 'git' @('clone', '--branch', $Branch, $RepoUrl, $InstallDir) 'git clone'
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
            Move-Item -LiteralPath $unzipped -Destination $InstallDir
            Remove-Item -LiteralPath $zipPath -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $extractPath -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not (Test-Path (Join-Path $InstallDir 'pyproject.toml'))) {
        throw "Download looks incomplete (no pyproject.toml in $InstallDir)"
    }

    Push-Location $InstallDir
    $pushed = $true

    # --- 2. Python -----------------------------------------------------------
    Write-Step 'Checking Python 3.12+...'
    $python = Find-Python
    if (-not $python -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Host '    Python not found - installing Python 3.12 via winget...'
        Invoke-Native 'winget' @('install', '--id', 'Python.Python.3.12', '-e', '--accept-package-agreements', '--accept-source-agreements')
        Refresh-Path
        $python = Find-Python
    }
    if (-not $python) {
        throw "Python 3.12 or newer was not found. Install it from https://www.python.org/downloads/ then re-run the one-liner."
    }
    Write-Host "    Found Python $($python.Version) via $($python.Exe) $($python.Prefix -join ' ')"

    # --- 3. Alpaca credentials (asked in this terminal) ----------------------
    Write-Step 'Alpaca credentials'
    Write-Host '    Get PAPER keys (never live keys) at: https://app.alpaca.markets/paper -> API Keys -> Generate new key'
    Write-Host '    settings.yaml ships with mode: paper, and keys stay on this machine in .env.'
    $apiKey = Read-Required 'Alpaca Paper API Key ID'
    $secretKey = Read-Required 'Alpaca Paper Secret Key (hidden)' -Secure

    $llmKey = Read-OptionalSecure 'LLM API key for the news filter (optional, press Enter to skip)'
    $llmBase = ''
    $llmModel = ''
    if (-not [string]::IsNullOrWhiteSpace($llmKey)) {
        $llmBase = Read-Optional 'LLM base URL [https://api.openai.com/v1]' 'https://api.openai.com/v1'
        $llmModel = Read-Optional 'LLM model [gpt-4o-mini]' 'gpt-4o-mini'
    }
    $discordUrl = Read-Optional 'Discord webhook URL for phone alerts (optional, press Enter to skip)'

    $envPath = Join-Path $InstallDir '.env'
    if (Test-Path $envPath) {
        $backup = Join-Path $InstallDir (".env.bak-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        Copy-Item -LiteralPath $envPath -Destination $backup
        Write-Host "    Existing .env backed up to $backup"
    }
    $envLines = @(
        '# trades-ai credentials - PAPER trading. Never commit or share this file.',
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

    # --- 4. venv + install ---------------------------------------------------
    $venvPython = Join-Path $InstallDir '.venv\Scripts\python.exe'
    if ($SkipInstall) {
        Write-Step 'Skipping venv/install (TRADES_AI_SKIP_INSTALL=1)'
    }
    else {
        Write-Step 'Creating virtualenv and installing trades-ai...'
        if (-not (Test-Path $venvPython)) {
            Invoke-Checked $python.Exe (@($python.Prefix) + @('-m', 'venv', '.venv')) 'python -m venv .venv'
        }
        Invoke-Checked $venvPython @('-m', 'pip', 'install', '--upgrade', 'pip') 'pip upgrade'
        Invoke-Checked $venvPython @('-m', 'pip', 'install', '-e', '.') 'pip install -e .'
    }

    # --- 5. done + optional dry-run ------------------------------------------
    Write-Host ''
    Write-Host 'Done. Run the bot from the install folder (so it finds .env and config/settings.yaml):' -ForegroundColor Green
    Write-Host "    cd `"$InstallDir`""
    Write-Host '    .\.venv\Scripts\Activate.ps1'
    Write-Host '    trades-ai run --once --dry-run   # safe first cycle, places no orders'
    Write-Host '    trades-ai run --once             # one real paper cycle'
    Write-Host '    trades-ai run                    # loop forever (Ctrl+C to stop)'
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
                Write-Host '    Dry-run did not finish cleanly - check the Alpaca keys in .env and try:' -ForegroundColor Yellow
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
