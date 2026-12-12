#!/usr/bin/env sh
# Starts Resume Tailor on macOS or Linux: installs what is missing, checks the setup, opens the app.
# Usage (from the repo folder):  ./run.sh
set -e
cd "$(dirname "$0")"

say() { printf '\033[36m==> %s\033[0m\n' "$1"; }

# 1. uv (manages Python and the dependencies)
if ! command -v uv >/dev/null 2>&1; then
  say "uv is not installed. It manages Python and the app's packages (https://docs.astral.sh/uv/)."
  printf 'Install uv now? [y/N] '
  read -r answer
  case "$answer" in
    [Yy]*) curl -LsSf https://astral.sh/uv/install.sh | sh; PATH="$HOME/.local/bin:$PATH" ;;
    *) echo "Install uv, then run ./run.sh again."; exit 1 ;;
  esac
fi

# 2. Python packages (fast when already installed)
say "Installing or updating dependencies"
uv sync --quiet

# 3. .env with the API key
if [ ! -f .env ]; then
  cp .env.example .env
  say "Created .env. Open it and paste your OpenRouter key after OPENROUTER_API_KEY= (https://openrouter.ai/keys)."
fi

# 4. LibreOffice, fonts, key and master resume
say "Checking LibreOffice, fonts, the API key and your master resume"
uv run tailor doctor

# 5. Start the app and open it in the browser
say "Starting Resume Tailor"
exec uv run tailor serve --open
