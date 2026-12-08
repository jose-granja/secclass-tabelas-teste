"""`scripts/configurar_github.sh` com um `gh` falso: só a pasta montada é enviada, e nada se cria antes das verificações.

O `gh` falso fica primeiro no PATH e regista cada chamada (um argumento por campo). `gh repo create … --push` faz o
que o verdadeiro faz no git local: acrescenta o remoto `origin` (aqui, um repositório nu numa pasta temporária) e
envia o ramo atual. Nada sai desta máquina.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from secclass.montar import montar, rotulos

RAIZ = Path(__file__).resolve().parent.parent
SCRIPT = RAIZ / "scripts" / "configurar_github.sh"
REPO = "dono/secclass-teste"
SEP = "\x1f"

GH_FALSO = f"""#!/usr/bin/env bash
# gh falso: regista a chamada e imita o que o gh verdadeiro faria no git local
{{ printf '%s{SEP}' "$@"; printf '\\n'; }} >> "$GH_REGISTO"
case "$1 $2" in
  "api repos/"*"/pages") [ -n "${{GH_PAGES_EXISTE:-}}" ] ;;
  "repo view") [ -n "${{GH_REPO_EXISTE:-}}" ] ;;
  "release view") [ -n "${{GH_RELEASES_EXISTEM:-}}" ] ;;
  "repo create")
    # rede de segurança dos testes: nunca mexe no git da pasta de desenvolvimento
    [ "$(pwd -P)" != "$GH_PROIBIDA" ] || exit 1
    git remote add origin "$GH_ORIGEM" && git push -q origin "$(git symbolic-ref --short HEAD)" ;;
  *) exit 0 ;;
esac
"""


@pytest.fixture(scope="module")
def montada(tmp_path_factory):
    destino = tmp_path_factory.mktemp("configurar") / "montada"
    montar(destino, RAIZ, ficticio=True)
    return destino


@pytest.fixture
def pasta(montada, tmp_path):
    """Uma cópia da montagem fictícia (cada teste pode estragá-la à vontade)."""
    copia = tmp_path / "secclass-tabelas-teste"
    shutil.copytree(montada, copia, symlinks=True)
    return copia


@pytest.fixture
def gh(tmp_path):
    """O `gh` falso: devolve uma função que corre o script numa pasta e as chamadas que o `gh` recebeu."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "gh").write_text(GH_FALSO, encoding="utf-8")
    (bin_ / "gh").chmod(0o755)
    registo = tmp_path / "gh.log"
    origem = tmp_path / "origem.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origem)], check=True)

    class Gh:
        def __init__(self):
            self.origem = origem

        def correr(self, cwd: Path, *args: str, **amb: str) -> subprocess.CompletedProcess:
            env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "GH_REGISTO": str(registo),
                   "GH_ORIGEM": str(origem), "GH_PROIBIDA": str(RAIZ.resolve()), "PYTHON": sys.executable}
            for k in ("GH_REPO_EXISTE", "GH_RELEASES_EXISTEM", "GH_PAGES_EXISTE", "PYTHONPATH"):
                env.pop(k, None)
            env.update(amb)
            return subprocess.run(["bash", str(SCRIPT), *args], cwd=cwd, env=env, capture_output=True, text=True)

        def chamadas(self) -> list[list[str]]:
            if not registo.exists():
                return []
            linhas = registo.read_text(encoding="utf-8").splitlines()
            registo.unlink()
            return [l.split(SEP)[:-1] for l in linhas]

    return Gh()


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def esperadas(pasta: Path, visibilidade: str, existe: bool = False, pages: bool = False) -> list[list[str]]:
    """As chamadas ao `gh`, pela ordem, de uma execução completa (`existe`: repositório e releases já criados;
    `pages`: o site já estava ativo, por isso não é pedido de novo). Privado: nenhuma chamada às Pages."""
    criar = [["repo", "create", REPO, f"--{visibilidade}", "--source", str(pasta.resolve()), "--remote", "origin",
              "--push"]]
    releases = []
    for tag, ficheiro in (("v1.0", "fontes/Tabelas SECClasS v1.0.xlsx"), ("v2.0", "fontes/Tabelas.SECClasS.V2.0.xlsx")):
        releases.append(["release", "view", tag, "--repo", REPO])
        if not existe:
            releases.append(["release", "create", tag, ficheiro, "--repo", REPO, "--verify-tag", "--title",
                             f"SECClasS {tag}", "-F", f"historico/notas-{tag}.md"])
    site = [] if visibilidade == "private" else [
        ["api", f"repos/{REPO}/pages"],
        *([] if pages else [["api", "-X", "POST", f"repos/{REPO}/pages", "-f", "build_type=workflow"]]),
        ["repo", "edit", REPO, "--homepage", "https://dono.github.io/secclass-teste/"],
        ["workflow", "run", "site.yml", "--repo", REPO],
    ]
    return [
        ["auth", "status"],
        ["repo", "view", REPO],
        *([] if existe else criar),
        ["repo", "edit", REPO, "--enable-issues", "--delete-branch-on-merge", "--enable-squash-merge",
         "--enable-merge-commit=false", "--enable-rebase-merge=false"],
        ["api", "-X", "PUT", f"repos/{REPO}/actions/permissions/workflow", "-f", "default_workflow_permissions=write",
         "-F", "can_approve_pull_request_reviews=true"],
        *(["label", "create", r, "--repo", REPO, "--force"] for r in rotulos(pasta)),
        *releases,
        *site,
    ]


# ---- recusas: nada chega ao gh ------------------------------------------------------------

@pytest.mark.parametrize("visibilidade", ["public", "private"])
def test_recusa_a_pasta_de_desenvolvimento(gh, visibilidade):
    """O caso do C1: o script corrido na raiz do SECCLASS (ou de lá, com `bash scripts/…`) nunca a envia."""
    r = gh.correr(RAIZ, REPO, visibilidade)

    assert r.returncode != 0
    assert gh.chamadas() == []
    assert "não parece um repositório montado" in r.stderr and "Nada foi criado nem enviado" in r.stderr


def _sem_versao(p): (p / "VERSAO").unlink()
def _sem_lotes(p): shutil.rmtree(p / "importacao" / "lotes")
def _sem_v1(p): git(p, "tag", "-d", "v1.0")
def _sem_v2(p): git(p, "tag", "-d", "v2.0")
def _outro_ramo(p): git(p, "checkout", "-q", "-b", "outro")
def _docs_superpowers(p): (p / "docs" / "superpowers").mkdir(parents=True)
def _superpowers(p): (p / ".superpowers").mkdir()


@pytest.mark.parametrize("estragar, motivo", [
    (_sem_versao, "falta o ficheiro VERSAO"),
    (_sem_lotes, "falta a pasta importacao/lotes/"),
    (_sem_v1, "falta a etiqueta v1.0"),
    (_sem_v2, "falta a etiqueta v2.0"),
    (_outro_ramo, "o ramo atual não é o main"),
    (_docs_superpowers, "docs/superpowers"),
    (_superpowers, ".superpowers"),
], ids=["sem-VERSAO", "sem-lotes", "sem-v1.0", "sem-v2.0", "outro-ramo", "docs-superpowers", "superpowers"])
def test_recusa_pasta_que_nao_e_uma_montagem(gh, pasta, estragar, motivo):
    estragar(pasta)
    r = gh.correr(pasta, REPO, "private")

    assert r.returncode != 0 and motivo in r.stderr, r.stderr
    assert gh.chamadas() == []
    assert git(pasta, "remote") == ""


def test_recusa_uma_subpasta_da_montagem(gh, pasta):
    r = gh.correr(pasta / "tabelas", REPO, "private")

    assert r.returncode != 0 and "não é a raiz de um repositório git" in r.stderr
    assert gh.chamadas() == []


@pytest.mark.parametrize("args", [[], [REPO], [REPO, "publico"], [REPO, "public", "a-mais"], [REPO, "public", "--x"]])
def test_argumentos_invalidos(gh, pasta, args):
    r = gh.correr(pasta, *args)

    assert r.returncode == 2 and "Uso:" in r.stderr
    assert gh.chamadas() == []


# ---- público só com os dados fictícios (ou com confirmação) -------------------------------------

def test_publico_ficticio_corre_tudo_pela_ordem(gh, pasta):
    r = gh.correr(pasta, REPO, "public")

    assert r.returncode == 0, r.stderr
    assert gh.chamadas() == esperadas(pasta, "public")
    # só a pasta montada foi enviada: o ramo main e as duas etiquetas, com a história da montagem
    assert git(gh.origem, "for-each-ref", "--format=%(refname)").split() == [
        "refs/heads/main", "refs/tags/v1.0", "refs/tags/v2.0"]
    assert git(gh.origem, "rev-parse", "main") == git(pasta, "rev-parse", "main")


def _dados_reais(pasta: Path) -> None:
    """Uma montagem com os dados reais: a introdução não tem a marca «(fictício)»."""
    intro = pasta / "tabelas" / "introducao.md"
    intro.write_text(intro.read_text(encoding="utf-8").replace("(fictício)", ""), encoding="utf-8")


def test_publico_com_dados_reais_e_recusado_sem_confirmacao(gh, pasta):
    _dados_reais(pasta)
    r = gh.correr(pasta, REPO, "public")

    assert r.returncode != 0
    assert "(fictício)" in r.stderr and "--confirmo-publico" in r.stderr and "Iscte" in r.stderr
    assert gh.chamadas() == []
    assert git(pasta, "remote") == ""


@pytest.mark.parametrize("args", [[REPO, "public", "--confirmo-publico"], ["--confirmo-publico", REPO, "public"]])
def test_publico_com_dados_reais_e_confirmacao(gh, pasta, args):
    _dados_reais(pasta)
    r = gh.correr(pasta, *args)

    assert r.returncode == 0, r.stderr
    assert gh.chamadas() == esperadas(pasta, "public")


def test_privado_com_dados_reais_nao_precisa_de_confirmacao(gh, pasta):
    _dados_reais(pasta)
    r = gh.correr(pasta, REPO, "private")

    assert r.returncode == 0, r.stderr
    assert gh.chamadas() == esperadas(pasta, "private")


# ---- etiquetas primeiro; o script pode voltar a correr (I4) -------------------------------------

@pytest.mark.parametrize("python", ["false", "/nao/existe/python3"])
def test_etiquetas_que_falham_param_antes_de_criar_o_que_quer_que_seja(gh, pasta, python):
    r = gh.correr(pasta, REPO, "private", PYTHON=python)

    assert r.returncode != 0
    assert "etiquetas" in r.stderr and "PYTHON=" in r.stderr and "Nada foi criado" in r.stderr
    assert gh.chamadas() == []
    assert git(pasta, "remote") == ""


def test_volta_a_correr_sem_recriar_o_repositorio_nem_as_releases(gh, pasta):
    assert gh.correr(pasta, REPO, "private").returncode == 0
    gh.chamadas()

    # a primeira execução criou o repositório e as releases; a segunda só refaz o resto
    r = gh.correr(pasta, REPO, "private", GH_REPO_EXISTE="1", GH_RELEASES_EXISTEM="1")

    assert r.returncode == 0, r.stderr
    assert gh.chamadas() == esperadas(pasta, "private", existe=True)
    assert "já existe" in r.stdout


def test_volta_a_correr_com_o_site_ativo_nao_o_pede_de_novo(gh, pasta):
    r = gh.correr(pasta, REPO, "public", GH_PAGES_EXISTE="1")

    assert r.returncode == 0, r.stderr
    assert gh.chamadas() == esperadas(pasta, "public", pages=True)
    assert "já está ativo" in r.stdout


def test_privado_nao_toca_nas_pages_e_explica(gh, pasta):
    r = gh.correr(pasta, REPO, "private")

    assert r.returncode == 0, r.stderr
    chamadas = gh.chamadas()
    assert chamadas == esperadas(pasta, "private")
    assert not any("pages" in " ".join(c) or "--homepage" in c or c[:2] == ["workflow", "run"] for c in chamadas)
    assert "O site de consulta fica desligado enquanto o repositório for privado" in r.stdout


def test_publico_diz_o_endereco_do_site(gh, pasta):
    r = gh.correr(pasta, "Dono/Secclass-Teste", "public")

    assert r.returncode == 0, r.stderr
    assert "https://dono.github.io/Secclass-Teste/" in r.stdout  # só o dono vai em minúsculas


def test_admin_explica_o_site():
    admin = (RAIZ / "ADMIN.md").read_text(encoding="utf-8")
    for parte in ("Site de consulta", "build_type=workflow", "--homepage", "gh workflow run site.yml",
                  "60 pedidos", "python -m http.server --bind 127.0.0.1 -d _site", "http://127.0.0.1:8000/"):
        assert parte in admin, parte


def test_pre_visualizacao_do_site_so_no_proprio_computador():
    # sem --bind, o http.server ouve em todas as interfaces e mostra as tabelas reais à rede local
    for guia in ("ADMIN.md", "README.md", "CONTRIBUIR.md"):
        texto = (RAIZ / guia).read_text(encoding="utf-8")
        for linha in texto.splitlines():
            if "http.server" in linha:
                assert "--bind 127.0.0.1" in linha, f"{guia}: {linha}"
        assert "localhost:8000" not in texto, guia
    # o montar copia o .gitignore: um `git add -A` depois de pré-visualizar não junta o site gerado
    assert "_site/" in (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_admin_explica_como_tirar_o_site_e_a_falha_antes_das_pages():
    admin = (RAIZ / "ADMIN.md").read_text(encoding="utf-8")
    site = admin.split("## Site de consulta", 1)[1].split("\n## ", 1)[0]
    # tornar privado para as construções novas, mas a última publicação fica no ar até se apagar
    assert "gh api -X DELETE repos/<dono/repositório>/pages" in site
    # no repositório público, o «Site» falha no `publicar` até as Pages estarem ligadas
    assert "`publicar`" in site and "build_type=workflow" in site
    for guia in ("ADMIN.md", "README.md"):
        texto = (RAIZ / guia).read_text(encoding="utf-8")
        assert "o site não existe" not in texto and "O site só existe" not in texto, guia


def test_repositorio_existente_sem_remoto_origin_e_recusado(gh, pasta):
    r = gh.correr(pasta, REPO, "private", GH_REPO_EXISTE="1")

    assert r.returncode != 0 and "origin" in r.stderr
    assert gh.chamadas() == [["auth", "status"], ["repo", "view", REPO]]


def test_admin_explica_como_correr_o_script():
    admin = (RAIZ / "ADMIN.md").read_text(encoding="utf-8")
    for parte in ("Dentro da pasta montada", "--confirmo-publico", "PYTHON=", "PYTHONPATH=scripts", "volte a correr",
                  "Nunca o corra na pasta de desenvolvimento"):
        assert parte in admin, parte
