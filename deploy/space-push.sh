#!/usr/bin/env bash
# Space push + Neon migration. Run AFTER deploy/setup.sh collected values.
# Usage: bash deploy/space-push.sh
#
# Does, in order:
#   1. Stage a clean copy of backend/ + Dockerfile (no venv/sessions/media)
#   2. Push the Space (force, fresh history — no local git data leaks)
#   3. Set Space secrets: DB_URL, JWT_SECRET (generated), CORS_ORIGINS
#   4. Migrate local data: pg_dump | psql into Neon
# Never prints a secret. Token lives only inside the throwaway staging dir.

set -euo pipefail

DEPLOY_DIR="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
ENV_FILE="$DEPLOY_DIR/.deploy.env"
BACKEND_DIR="$(dirname "$DEPLOY_DIR")/backend"
STAGE="$DEPLOY_DIR/.space-stage"

[[ -f "$ENV_FILE" ]] || { echo "No $ENV_FILE — run deploy/setup.sh first"; exit 1; }
# Export each KEY=VALUE from .deploy.env manually (source not exporting in this shell)
while IFS='=' read -r key value; do
  [[ -z "$key" || "$key" == \#* ]] && continue
  export "$key=$value"
done < "$ENV_FILE"
: "${HF_USERNAME:?HF_USERNAME missing}" "${SPACE_NAME:?SPACE_NAME missing}" "${HF_TOKEN:?HF_TOKEN missing}" "${NEON_URL:?NEON_URL missing}"

SPACE_REPO="$HF_USERNAME/$SPACE_NAME"
API_URL="https://$HF_USERNAME-$SPACE_NAME.hf.space"

echo "==> Staging clean Space copy into .space-stage/"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cd "$BACKEND_DIR"
tar --exclude='.venv' --exclude='__pycache__' --exclude='.pytest_cache' \
    --exclude='.sessions' --exclude='.login-profiles' --exclude='media' \
    --exclude='*.pyc' \
    -cf - . | (cd "$STAGE" && tar -xf -)
cp "$DEPLOY_DIR/Dockerfile" "$DEPLOY_DIR/space-entrypoint.sh" "$STAGE/"
cp "$DEPLOY_DIR/space-README.md" "$STAGE/README.md"

echo "==> Pushing Space $SPACE_REPO (fresh history)…"
cd "$STAGE"
git init -q -b main
git config user.email "$HF_USERNAME@users.noreply.huggingface.co"
git config user.name "$HF_USERNAME"
git add -A
git commit -qm "insta-crm backend"
git remote add origin "https://$HF_USERNAME:$HF_TOKEN@huggingface.co/spaces/$SPACE_REPO"
git push -q --force origin main
echo "==> Pushed. Build status: https://huggingface.co/spaces/$SPACE_REPO"

echo "==> Setting Space secrets…"
JWT_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
PAGES_URL="${PAGES_URL:-https://insta-crm.pages.dev}"
python3 -m pip install -q huggingface_hub
python3 - "$SPACE_REPO" "$NEON_URL" "$JWT_SECRET" "$PAGES_URL" "$HF_TOKEN" <<'PY'
import sys
from huggingface_hub import HfApi
repo, neon, jwt, pages, token = sys.argv[1:6]
api = HfApi(token=token)
api.add_space_secret(repo, "DB_URL", neon)
api.add_space_secret(repo, "JWT_SECRET", jwt)
api.add_space_secret(repo, "CORS_ORIGINS", pages)
print("secrets set: DB_URL, JWT_SECRET, CORS_ORIGINS")
PY

echo "==> Migrating local database to Neon…"
command -v pg_dump >/dev/null || {
  echo "pg_dump missing — run: sudo apt install -y postgresql-client"; exit 1; }
LOCAL_URL="postgresql://${DB_USER:-postgres}:${DB_PASSWORD:-}@${DB_HOST:-localhost}:${DB_PORT:-5432}/${DB_NAME:-insta_crm}"
pg_dump --clean --no-owner --no-privileges "$LOCAL_URL" | psql "$NEON_URL" -v ON_ERROR_STOP=1
echo "==> Data copied to Neon."

rm -rf "$STAGE"
echo ""
echo "==> DONE."
echo "    Backend API (when the build finishes): $API_URL"
echo "    Frontend deploy is next — the agent runs it with wrangler."
