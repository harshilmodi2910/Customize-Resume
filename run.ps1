# Starts Resume Tailor on Windows: installs what is missing, checks the setup, opens the app.
# Usage (from the repo folder):  .\run.ps1
# If PowerShell blocks scripts:  powershell -ExecutionPolicy Bypass -File .\run.ps1
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Say($text) { Write-Host "==> $text" -ForegroundColor Cyan }

# 1. uv (manages Python and the dependencies)
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say "uv is not installed. It manages Python and the app's packages (https://docs.astral.sh/uv/)."
    $answer = Read-Host "Install uv now? [y/N]"
    if ($answer -notmatch '^[Yy]') { Write-Host "Install uv, then run .\run.ps1 again."; exit 1 }
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

# 2. Python packages (fast when already installed)
Say "Installing or updating dependencies"
uv sync --quiet
if ($LASTEXITCODE -ne 0) { Write-Host "Installing dependencies failed. See the message above."; exit 1 }

# 3. .env with the API key
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Say "Created .env. Open it and paste your OpenRouter key after OPENROUTER_API_KEY= (https://openrouter.ai/keys)."
}

# 4. LibreOffice, fonts, key and master resume
Say "Checking LibreOffice, fonts, the API key and your master resume"
uv run tailor doctor
if ($LASTEXITCODE -ne 0) { exit 1 }

# 5. Start the app and open it in the browser
Say "Starting Resume Tailor"
uv run tailor serve --open
