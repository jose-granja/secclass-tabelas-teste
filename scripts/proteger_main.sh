#!/usr/bin/env bash
# Protege o ramo main: exige o estado `validar` e uma pull request (sem aprovações obrigatórias).
# Só funciona em repositórios públicos (no GitHub Free a proteção não existe nos privados).
# Uso: scripts/proteger_main.sh <dono/repositório>
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Uso: $0 <dono/repositório>" >&2
  exit 2
fi
repo="$1"

if ! gh auth status >/dev/null 2>&1; then
  echo "O gh não tem sessão iniciada. Corra primeiro: gh auth login" >&2
  exit 1
fi

if [ "$(gh repo view "$repo" --json isPrivate --jq .isPrivate)" = "true" ]; then
  echo "O repositório $repo é privado: no GitHub Free a proteção de ramos só existe em repositórios públicos." >&2
  echo "Torne-o público (depois de acordada a publicação) e volte a correr este script." >&2
  exit 1
fi

gh api -X PUT "repos/$repo/branches/main/protection" --input - <<'JSON'
{
  "required_status_checks": {"strict": false, "contexts": ["validar"]},
  "enforce_admins": false,
  "required_pull_request_reviews": {"required_approving_review_count": 0},
  "restrictions": null
}
JSON
echo "O ramo main de $repo exige agora o estado «validar»."
