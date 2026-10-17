#!/usr/bin/env bash
#
# insta-crm deploy wizard: collects the three free-service values the
# automated deploy needs (Hugging Face Space + token, Neon Postgres URL,
# Cloudflare account). Run it from WSL any time; it remembers saved values.

set -euo pipefail

# ──────────────────────────────────────────────────────────────────────────
# Wizard library: delightful, consistent UX, identical across every wizard.
# ──────────────────────────────────────────────────────────────────────────

if [[ -t 1 ]] && command -v tput >/dev/null 2>&1 && [[ "$(tput colors 2>/dev/null || echo 0)" -ge 8 ]]; then
  BOLD=$(tput bold); DIM=$(tput dim); RESET=$(tput sgr0)
  BLUE=$(tput setaf 4); GREEN=$(tput setaf 2); YELLOW=$(tput setaf 3); RED=$(tput setaf 1)
else
  BOLD=""; DIM=""; RESET=""; BLUE=""; GREEN=""; YELLOW=""; RED=""
fi

# Author sets this at the top of the stages section.
TOTAL_STAGES=0

_STAGE_INDEX=0
ENV_FILE="${ENV_FILE:-$HOME/insta-crm/deploy/.deploy.env}"
WRITTEN_ENV=()    # KEYs written to ENV_FILE this run
WRITTEN_SECRET=() # secret NAMEs set this run
SKIPPED=()        # things we couldn't do (e.g. gh missing)

# _clear wipes the terminal so only the current step is on screen. No-op when
# output isn't a terminal, so piped logs stay readable.
_clear() {
  [[ -t 1 ]] || return 0
  if command -v tput >/dev/null 2>&1; then tput clear; else printf '\033[2J\033[3J\033[H'; fi
}

# banner "Title" shows the opening frame: what this wizard does.
banner() {
  _clear
  printf '\n%s%s  %s%s\n' "$BOLD" "$BLUE" "$1" "$RESET"
  printf '%s  %s stages%s\n\n' "$DIM" "$TOTAL_STAGES" "$RESET"
  printf '%s  You drive the browser; this wizard tells you exactly what to do and\n' "$DIM"
  printf '  captures the values you copy back. Stop any time with Ctrl-C and re-run\n'
  printf '  later, since it remembers values already saved.%s\n' "$RESET"
  pause "Ready to start?"
}

# stage "Name" clears the screen, then announces a stage and shows progress.
stage() {
  _clear
  _STAGE_INDEX=$((_STAGE_INDEX + 1))
  printf '\n%s%s▸ Stage %s/%s · %s%s\n' \
    "$BOLD" "$BLUE" "$_STAGE_INDEX" "$TOTAL_STAGES" "$1" "$RESET"
}

# say "..." prints a plain instruction line.
say()  { printf '  %s\n' "$1"; }
# step "..." is a numbered-feeling action the human takes in the browser.
step() { printf '  %s•%s %s\n' "$BLUE" "$RESET" "$1"; }
note() { printf '  %s%s%s\n' "$DIM" "$1" "$RESET"; }
warn() { printf '  %s⚠ %s%s\n' "$YELLOW" "$1" "$RESET"; }

# open_url URL opens it in the human's browser, cross-platform incl. WSL.
open_url() {
  local url="$1"
  printf '  %s↗ opening%s %s\n' "$GREEN" "$RESET" "$url"
  { if   command -v wslview     >/dev/null 2>&1; then wslview "$url"
    elif command -v explorer.exe >/dev/null 2>&1; then explorer.exe "$url"
    elif command -v xdg-open    >/dev/null 2>&1; then xdg-open "$url"
    elif command -v open        >/dev/null 2>&1; then open "$url"
    else warn "couldn't open a browser; visit it manually: $url"; fi
  } >/dev/null 2>&1 || warn "couldn't open a browser, so visit it manually: $url"
}

# pause "msg" waits for the human to confirm they've done the manual part.
pause() {
  printf '  %s%s%s ' "$DIM" "${1:-Press Enter to continue}" "$RESET"
  read -r _ || true
}

# confirm "question" is a y/N gate; returns success on yes.
confirm() {
  local reply=""
  printf '  %s? %s [y/N] ' "$YELLOW" "$1"
  read -r reply || true
  [[ "$reply" =~ ^[Yy] ]]
}

# _existing KEY: current value of KEY in ENV_FILE, if any.
_existing() {
  [[ -f "$ENV_FILE" ]] || return 1
  local line; line=$(grep -E "^${1}=" "$ENV_FILE" | tail -n1) || return 1
  printf '%s' "${line#*=}"
}

# ask KEY "Prompt" reads a value into $KEY. Offers the existing .env value as
# a default on re-runs (Enter keeps it). Visible input (non-secret).
ask() {
  local key="$1" prompt="$2" current input
  current=$(_existing "$key" || true)
  if [[ -n "$current" ]]; then
    printf '  %s%s%s %s[Enter keeps current]%s ' "$BOLD" "$prompt" "$RESET" "$DIM" "$RESET"
  else
    printf '  %s%s%s ' "$BOLD" "$prompt" "$RESET"
  fi
  read -r input || true
  [[ -z "$input" && -n "$current" ]] && input="$current"
  printf -v "$key" '%s' "$input"
}

# ask_secret KEY "Prompt" is like ask, but input is hidden.
ask_secret() {
  local key="$1" prompt="$2" current input
  current=$(_existing "$key" || true)
  if [[ -n "$current" ]]; then
    printf '  %s%s%s %s[Enter keeps current]%s ' "$BOLD" "$prompt" "$RESET" "$DIM" "$RESET"
  else
    printf '  %s%s%s ' "$BOLD" "$prompt" "$RESET"
  fi
  if read -rs input; then :; fi
  printf '\n'
  [[ -z "$input" && -n "$current" ]] && input="$current"
  printf -v "$key" '%s' "$input"
}

# write_env KEY VALUE upserts KEY=VALUE into ENV_FILE (creates it; replaces
# any existing line). Idempotent.
write_env() {
  local key="$1" value="$2" tmp
  touch "$ENV_FILE"
  tmp=$(mktemp)
  grep -vE "^${key}=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  mv "$tmp" "$ENV_FILE"
  WRITTEN_ENV+=("$key")
  printf '  %s✓ wrote%s %s → %s\n' "$GREEN" "$RESET" "$key" "$ENV_FILE"
}

# set_secret NAME VALUE sets a GitHub Actions repo secret via gh. Falls back
# to a warning (and records it) if gh is unavailable or unauthenticated.
set_secret() {
  local name="$1" value="$2"
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    if printf '%s' "$value" | gh secret set "$name" >/dev/null 2>&1; then
      WRITTEN_SECRET+=("$name")
      printf '  %s✓ set%s GitHub secret %s\n' "$GREEN" "$name" "$RESET"
      return
    fi
  fi
  SKIPPED+=("GitHub secret $name (set it manually: gh secret set $name)")
  warn "skipped GitHub secret $name: gh not ready; set it later"
}

# finish clears, then shows a closing summary of everything configured.
finish() {
  _clear
  printf '\n%s%s  ✓ Setup complete%s\n' "$BOLD" "$GREEN" "$RESET"
  (( ${#WRITTEN_ENV[@]} ))    && note "wrote ${#WRITTEN_ENV[@]} value(s) to $ENV_FILE: ${WRITTEN_ENV[*]}"
  (( ${#WRITTEN_SECRET[@]} )) && note "set ${#WRITTEN_SECRET[@]} GitHub secret(s): ${WRITTEN_SECRET[*]}"
  if (( ${#SKIPPED[@]} )); then
    printf '\n'; warn "still to do by hand:"
    for s in "${SKIPPED[@]}"; do note "  - $s"; done
  fi
  printf '\n%sNext: the agent now deploys the backend to your Space, copies the\n%sdatabase to Neon, and puts the frontend on Cloudflare Pages.%s\n\n' "$DIM" "$DIM" "$RESET"
}

# ──────────────────────────────────────────────────────────────────────────
# STAGES
# ──────────────────────────────────────────────────────────────────────────

TOTAL_STAGES=3

banner "insta-crm cloud deploy — free setup"

# ── Stage 1: Hugging Face Space + write token ─────────────────────────────
stage "Hugging Face: account → Space → token"
say "The backend (FastAPI + scraper + Chromium) runs in a Docker Space."
say ""
open_url "https://huggingface.co/join"
step "Sign up (or log in) with email or GitHub. Verify your email if asked."
pause "Account ready?"
open_url "https://huggingface.co/new-space"
step "Owner: your username · Space name: insta-crm-api (or anything you like)"
step "License: MIT · SDK: select 'Docker' → pick the 'Blank' template"
step "Visibility: Public · then click 'Create Space'. (Pro tip: don't add files yet.)"
say ""
note "Visibility must be Public — the free frontend needs to reach the API."

if [[ ! -f "$ENV_FILE" ]] || ! grep -q "^HF_USERNAME=" "$ENV_FILE" 2>/dev/null; then
  ask HF_USERNAME "Your Hugging Face username:"
  write_env HF_USERNAME "$HF_USERNAME"
fi
ask SPACE_NAME "Space name [insta-crm-api]:"
SPACE_NAME=${SPACE_NAME:-insta-crm-api}
write_env SPACE_NAME "$SPACE_NAME"

say ""
open_url "https://huggingface.co/settings/tokens"
step "Click 'New token' → Name: insta-crm-deploy · Type/Role: Write → Create."
step "Copy the token (starts hf_...)."
ask_secret HF_TOKEN "Paste the token:"
write_env HF_TOKEN "$HF_TOKEN"

# ── Stage 2: Neon Postgres ────────────────────────────────────────────────
stage "Neon: free Postgres"
say "The database lives on Neon (free tier). Neon stores data even when the"
say "backend restarts — this is the only permanent storage."
say ""
open_url "https://neon.tech"
step "Sign up with email or GitHub (no card needed)."
step "On the 'Create project' dialog: name insta-crm · region Asia/Nearest · Create."
step "In the dashboard's 'Connect' panel, choose the connection string"
step "(starts postgresql://) and copy it. Prefer the 'Pooled' variant if shown."
ask_secret NEON_URL "Paste the connection string:"
write_env NEON_URL "$NEON_URL"

# ── Stage 3: Cloudflare account (frontend host) ───────────────────────────
stage "Cloudflare: account only"
say "The resume link (frontend) goes on Cloudflare Pages, free."
say "Deploy itself runs next from this machine; only the account is needed now."
say ""
open_url "https://dash.cloudflare.com/sign-up"
step "Sign up (email + password; no card needed). Verify your email."
step "Skip every upsell dialog ('Add a website', 'Workers paid', etc.)."
pause "Signed in and on the empty dashboard?"

say ""
note "Saved values live in $ENV_FILE"
note "Re-run this wizard anytime; Enter keeps a saved value."
finish
