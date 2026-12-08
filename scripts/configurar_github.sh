#!/usr/bin/env bash
# Configura no GitHub o repositório do SECClasS montado na PASTA ATUAL (precisa de `gh` com sessão iniciada).
#
# Corre-se dentro da pasta criada por `python -m secclass.montar`, nunca na pasta de desenvolvimento: é a pasta
# atual, e só ela, que é enviada para o GitHub. Antes de criar ou enviar o que quer que seja, o script confirma
# que a pasta é uma montagem e calcula a lista das etiquetas. Pode voltar a correr-se: o repositório e as releases
# que já existam não são criados de novo, e as etiquetas são atualizadas.
#
# Uso: bash <caminho>/scripts/configurar_github.sh <dono/repositório> <private|public> [--confirmo-publico]
#   --confirmo-publico         permite `public` com os dados reais (só depois de acordada a publicação com o Iscte)
#   PYTHON=/caminho/do/python  o Python que calcula as etiquetas (precisa do openpyxl e do PyYAML; por omissão,
#                              python3), por exemplo o .venv da pasta de desenvolvimento
set -euo pipefail

uso() {
  echo "Uso: $0 <dono/repositório> <private|public> [--confirmo-publico]" >&2
  exit 2
}

recusar() {
  echo "$1" >&2
  exit 1
}

repo=""
visibilidade=""
confirmo_publico=""
for a in "$@"; do
  case "$a" in
    --confirmo-publico) confirmo_publico=1 ;;
    -*) uso ;;
    *)
      if [ -z "$repo" ]; then repo="$a"
      elif [ -z "$visibilidade" ]; then visibilidade="$a"
      else uso
      fi ;;
  esac
done
if [ -z "$repo" ] || { [ "$visibilidade" != private ] && [ "$visibilidade" != public ]; }; then
  uso
fi

# ---- 1. a pasta atual tem de ser uma montagem (nada é criado nem enviado antes disto) ----
raiz="$(pwd -P)"
python="${PYTHON:-python3}"

nao_montada() {
  recusar "Esta pasta ($raiz) não parece um repositório montado com «python -m secclass.montar»: $1.
Corra este script dentro da pasta montada (por exemplo: cd ../secclass-tabelas-teste). Nada foi criado nem enviado."
}

[ "$(git rev-parse --show-toplevel 2>/dev/null || true)" = "$raiz" ] || nao_montada "não é a raiz de um repositório git"
[ -f VERSAO ] || nao_montada "falta o ficheiro VERSAO"
[ -d importacao/lotes ] || nao_montada "falta a pasta importacao/lotes/"
for etiqueta in v1.0 v2.0; do
  git rev-parse -q --verify "refs/tags/$etiqueta" >/dev/null || nao_montada "falta a etiqueta $etiqueta"
done
[ "$(git symbolic-ref -q --short HEAD || true)" = main ] || nao_montada "o ramo atual não é o main"
for pasta in docs/superpowers .superpowers; do
  [ ! -e "$pasta" ] || nao_montada "tem a pasta $pasta, que só existe na pasta de desenvolvimento"
done

if [ "$visibilidade" = public ] && [ -z "$confirmo_publico" ] && ! grep -qF "(fictício)" tabelas/introducao.md; then
  recusar "Esta montagem tem os dados reais (falta «(fictício)» em tabelas/introducao.md) e o repositório seria público.
Os dados reais só podem ser publicados depois de acordada a publicação com o Iscte. Comece com «private»; se a
publicação já foi acordada, acrescente --confirmo-publico. Nada foi criado nem enviado."
fi

# ---- 2. as etiquetas, antes de criar o que quer que seja ----
# sem elas, o GitHub descarta as etiquetas dos formulários e o robô ignora todas as sugestões
if ! rotulos="$(PYTHONPATH="$raiz/scripts" "$python" -m secclass.montar --rotulos "$raiz")" || [ -z "$rotulos" ]; then
  recusar "Não foi possível calcular as etiquetas com «${python}» (o secclass.montar precisa do openpyxl e do PyYAML).
Indique um Python que os tenha, por exemplo o .venv da pasta de desenvolvimento:
  PYTHON=/caminho/para/SECCLASS/.venv/bin/python bash $0 $repo $visibilidade
Nada foi criado nem enviado."
fi

if ! gh auth status >/dev/null 2>&1; then
  recusar "O gh não tem sessão iniciada. Corra primeiro: gh auth login"
fi

# ---- 3. o repositório (só se ainda não existir), o ramo main e as etiquetas de versão ----
if gh repo view "$repo" >/dev/null 2>&1; then
  echo "O repositório $repo já existe: não é criado de novo. A enviar o ramo main..."
  git remote get-url origin >/dev/null 2>&1 || recusar "O repositório $repo já existe, mas esta pasta não tem o \
remoto «origin». Se foi esta pasta que o criou, acrescente o remoto (git remote add origin <endereço do repositório>) \
e volte a correr o script."
  git push origin main
else
  echo "A criar o repositório $repo ($visibilidade) e a enviar o ramo main..."
  gh repo create "$repo" "--$visibilidade" --source "$raiz" --remote origin --push
fi
git push origin --tags

echo "A ativar os issues e a definir as permissões e o tipo de merge..."
gh repo edit "$repo" --enable-issues --delete-branch-on-merge --enable-squash-merge \
  --enable-merge-commit=false --enable-rebase-merge=false
gh api -X PUT "repos/$repo/actions/permissions/workflow" \
  -f default_workflow_permissions=write -F can_approve_pull_request_reviews=true

echo "A criar as etiquetas..."
while IFS= read -r rotulo; do
  gh label create "$rotulo" --repo "$repo" --force </dev/null
done <<< "$rotulos"

echo "A criar as releases das versões históricas..."
criar_release() {  # <etiqueta> <ficheiro> <título> <notas>
  if gh release view "$1" --repo "$repo" >/dev/null 2>&1; then
    echo "A release $1 já existe: não é criada de novo."
  else
    gh release create "$1" "$2" --repo "$repo" --verify-tag --title "$3" -F "$4"
  fi
}
criar_release v1.0 "fontes/Tabelas SECClasS v1.0.xlsx" "SECClasS v1.0" historico/notas-v1.0.md
criar_release v2.0 "fontes/Tabelas.SECClasS.V2.0.xlsx" "SECClasS v2.0" historico/notas-v2.0.md

# ---- 4. o site de consulta (GitHub Pages): nunca com o repositório privado ----
site=""
if [ "$visibilidade" = public ]; then
  echo "A ativar o site de consulta (GitHub Pages)..."
  if gh api "repos/$repo/pages" >/dev/null 2>&1; then
    echo "O site (GitHub Pages) já está ativo."
  else
    gh api -X POST "repos/$repo/pages" -f build_type=workflow
  fi
  # o endereço usa o dono em minúsculas (tr: o bash 3.2 do macOS não tem ${var,,})
  dono="$(printf '%s' "${repo%%/*}" | tr '[:upper:]' '[:lower:]')"
  site="https://$dono.github.io/${repo#*/}/"
  gh repo edit "$repo" --homepage "$site"
  gh workflow run site.yml --repo "$repo"
else
  echo "O site de consulta fica desligado enquanto o repositório for privado (ver ADMIN.md, «Site de consulta»)."
fi

cat <<FIM

Feito. Próximos passos:
  1. Veja o ADMIN.md (secção «Configuração inicial»).
  2. Quando o repositório for público: bash scripts/proteger_main.sh $repo
  3. Importe a revisão: Actions > Bot SECClasS > Run workflow > acao: importar.
  4. Combine a publicação com os responsáveis do Iscte antes de tornar público o repositório real.
${site:+O site de consulta fica em $site (a primeira construção demora um ou dois minutos).
}Se alguma coisa falhou a meio, corrija e volte a correr este script: o que já existe não é criado de novo.
FIM
