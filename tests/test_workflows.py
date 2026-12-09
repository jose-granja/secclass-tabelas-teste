"""Workflows do GitHub Actions (verificações estáticas) e o ponto de entrada `python -m secclass.bot`.

Segurança: `pull_request_target` e `issue_comment` correm com um token de escrita no contexto do repositório
base, por isso nenhum passo pode obter ou executar código de uma pull request. `validar.yml` também usa
`pull_request_target`, para o próprio workflow vir sempre de `main` (uma PR não pode trocá-lo); a PR é só dados,
e o resultado é o estado `validar` que o próprio `secclass.validar` publica no commit da cabeça da PR.
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

import secclass.bot as bot

RAIZ = Path(__file__).resolve().parent.parent
WORKFLOWS = RAIZ / ".github" / "workflows"
IDENTIDADE = ('git config user.name "github-actions[bot]"',
              'git config user.email "41898282+github-actions[bot]@users.noreply.github.com"')


def carregar(nome: str) -> dict:
    """O workflow `nome`; o PyYAML lê a chave `on` como `True`."""
    return yaml.safe_load((WORKFLOWS / nome).read_text(encoding="utf-8"))


def passos(wf: dict) -> list[dict]:
    return [p for job in wf["jobs"].values() for p in job.get("steps", [])]


def checkouts(wf: dict) -> list[dict]:
    return [p for p in passos(wf) if str(p.get("uses", "")).startswith("actions/checkout@")]


def corridas(wf: dict) -> list[str]:
    return [p["run"] for p in passos(wf) if "run" in p]


def caminhos_pr(run: str) -> list[str]:
    """Os argumentos de `run` que apontam para a cópia da PR (`pr`, `pr/…`, `./pr/…`), exceto `--repo pr`
    (a PR passada como dados a `secclass.validar`, que só a lê através do git)."""
    palavras = run.split()
    return [p for i, p in enumerate(palavras)
            if re.match(r"^(\./)?pr(/|$)", p.split("=", 1)[-1])
            and not (p == "pr" and i > 0 and palavras[i - 1] == "--repo")]


_EXPRESSAO = re.compile(r"\$\{\{(.*?)\}\}", re.S)
_DADOS_DO_EVENTO = re.compile(r"github\.event\b|github\.head_ref|\binputs\.")


def interpola_dados_do_evento(run: str) -> list[str]:
    """As expressões `${{ … }}` de um `run:` que metem no shell dados do evento (títulos, corpos e comentários
    de issues e PRs, nomes de ramos, entradas do formulário do workflow): injeção de comandos."""
    return [e.strip() for e in _EXPRESSAO.findall(run) if _DADOS_DO_EVENTO.search(e)]


def sem_diretorio_de_trabalho(wf: dict) -> None:
    assert "defaults" not in wf
    for job in wf["jobs"].values():
        assert "defaults" not in job
        for p in job["steps"]:
            assert "working-directory" not in p, p


@pytest.fixture(scope="module")
def validar() -> dict:
    return carregar("validar.yml")


@pytest.fixture(scope="module")
def bot_wf() -> dict:
    return carregar("bot.yml")


# ---- validar.yml --------------------------------------------------------------

PR_HEAD = "refs/pull/${{ github.event.pull_request.number }}/head"
SALTAR_PRS_DO_BOT = ("github.event.pull_request.user.login != 'github-actions[bot]' "
                     "|| github.event.pull_request.head.repo.full_name != github.repository")


def test_validar_gatilhos_e_permissoes(validar):
    # `pull_request_target`: o workflow vem de `main`, nunca da PR (com `pull_request`, uma PR que alterasse
    # este ficheiro controlaria a sua própria verificação `validar`)
    # `branches: [main]`: uma PR para outro ramo correria a cópia (talvez antiga) do workflow desse ramo
    assert validar[True] == {
        "pull_request_target": {"types": ["opened", "synchronize", "reopened", "labeled", "unlabeled"],
                                "branches": ["main"]}}
    # `statuses: write`: o resultado é o estado `validar` do commit da PR, publicado pelo próprio validador
    assert validar["permissions"] == {"contents": "read", "statuses": "write"}


def test_validar_tem_um_trabalho_verificar(validar):
    """O trabalho não se chama `validar`: o contexto `validar` exigido em `main` é o estado do commit (a verificação
    de um `pull_request_target` fica no commit de `main`, não no da PR); assim não aparece um segundo `validar`."""
    assert list(validar["jobs"]) == ["verificar"]
    assert validar["jobs"]["verificar"]["name"] == "verificar"
    # um passo pendurado não fica 6 horas a gastar minutos (nem a PR sem estado)
    assert validar["jobs"]["verificar"]["timeout-minutes"] == 15


def test_validar_salta_as_prs_do_bot(validar):
    """O bot põe o estado `validar` das suas PRs; um rótulo posto por uma pessoa numa delas não o pode substituir."""
    assert validar["jobs"]["verificar"]["if"] == SALTAR_PRS_DO_BOT


def test_validar_passos(validar):
    p = validar["jobs"]["verificar"]["steps"]
    assert [x.get("uses") for x in p] == ["actions/checkout@v4", "actions/checkout@v4", "actions/setup-python@v5",
                                          None, None]
    # 1. main em base/: os scripts
    assert p[0]["with"] == {"ref": "main", "path": "base", "persist-credentials": False}
    # 2. a cabeça da PR em pr/, só como dados (também para forks e PRs em conflito), com origin/main
    assert p[1]["with"] == {"ref": PR_HEAD, "path": "pr", "fetch-depth": 0, "persist-credentials": False}
    assert p[2]["with"] == {"python-version": "3.12"}
    assert p[3]["run"].strip() == "pip install -r base/requirements.txt"
    assert p[4]["run"].strip() == ("PYTHONPATH=base/scripts python -m secclass.validar "
                                   "--repo pr --base origin/main --head HEAD --publicar-estado $ESTRUTURAL")
    assert p[4]["env"] == {
        # `--estrutural` só com o rótulo `estrutural`; o valor é uma de duas constantes, nunca texto do evento
        "ESTRUTURAL": "${{ contains(github.event.pull_request.labels.*.name, 'estrutural') && '--estrutural' || '' }}",
        "GITHUB_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "SHA_PR": "${{ github.event.pull_request.head.sha }}",
    }


def test_validar_run_sem_expressoes(validar):
    """Nenhuma expressão `${{ … }}` nos comandos: o sha, o rótulo e o token chegam por `env:`."""
    for run in corridas(validar):
        assert "${{" not in run, run


def test_validar_checkouts_sem_credenciais(validar):
    """Nenhuma cópia guarda o token no `.git/config`."""
    cos = checkouts(validar)
    assert len(cos) == 2
    for co in cos:
        assert co["with"]["persist-credentials"] is False, co


def test_validar_pr_so_pela_ref_numerica(validar):
    """A ref da PR só usa o número da PR (nunca um nome de ramo, que é texto do contribuidor)."""
    [pr] = [co for co in checkouts(validar) if co["with"].get("path") == "pr"]
    assert pr["with"]["ref"] == PR_HEAD


def test_validar_corre_so_scripts_de_base(validar):
    sem_diretorio_de_trabalho(validar)
    for run in corridas(validar):
        assert caminhos_pr(run) == [], run
        for requisitos in re.findall(r"-r\s+(\S+)", run):
            assert requisitos.startswith("base/"), run
        if "python" in run:
            assert "PYTHONPATH=base/scripts" in run, run
        assert not re.search(r"\b(bash|sh|source|make)\b|\./", run), run


# ---- bot.yml ------------------------------------------------------------------

def test_bot_gatilhos(bot_wf):
    gatilhos = copy.deepcopy(bot_wf[True])
    entradas = gatilhos.pop("workflow_dispatch")["inputs"]
    assert gatilhos == {
        "issues": {"types": ["opened", "edited", "reopened"]},
        "issue_comment": {"types": ["created"]},
        "pull_request_target": {"types": ["opened", "reopened", "synchronize", "closed"]},
        "push": {"branches": ["main"]},
        "schedule": [{"cron": "17 * * * *"}],
    }
    assert list(entradas) == ["acao", "versao", "notas"]
    assert entradas["acao"]["type"] == "choice"
    assert entradas["acao"]["options"] == ["publicar", "importar", "reconciliar"]
    for nome in ("versao", "notas"):
        assert entradas[nome]["type"] == "string" and entradas[nome]["required"] is False
    for e in entradas.values():
        assert e["description"].strip()


# Só entram no grupo de concorrência os eventos que o bot trata: comentários numa PR com um `/` (os comandos começam
# por `/`), issues com a etiqueta `sugestão`, e todos os outros eventos.
FILTRO_BOT = ("(github.event_name != 'issue_comment' || (github.event.issue.pull_request && "
              "contains(github.event.comment.body, '/'))) && (github.event_name != 'issues' || "
              "contains(github.event.issue.labels.*.name, 'sugestão'))")


def test_bot_permissoes_e_concorrencia(bot_wf):
    assert bot_wf["permissions"] == {"actions": "write", "contents": "write", "pull-requests": "write",
                                     "issues": "write", "statuses": "write"}
    # a concorrência é do trabalho, não do workflow: um evento filtrado pelo `if` não entra no grupo (o GitHub só
    # guarda uma execução pendente por grupo, e um comentário qualquer descartaria um evento que importava)
    assert "concurrency" not in bot_wf
    [job] = bot_wf["jobs"].values()
    assert job["concurrency"] == {"group": "secclass-bot", "cancel-in-progress": False}
    assert job["if"] == FILTRO_BOT
    assert job["timeout-minutes"] == 30


def test_bot_passos(bot_wf):
    [job] = bot_wf["jobs"].values()
    assert job["name"] != "validar"  # o estado `validar` das PRs do bot é posto pelo próprio bot
    p = job["steps"]
    assert [x.get("uses") for x in p] == ["actions/checkout@v4", "actions/setup-python@v5", None, None, None]
    # só o ramo por omissão, nunca uma ref de PR; com o histórico e as etiquetas todas
    assert p[0]["with"] == {"ref": "${{ github.event.repository.default_branch }}", "fetch-depth": 0}
    assert p[1]["with"] == {"python-version": "3.12"}
    assert p[2]["run"].strip() == "pip install -r requirements.txt"
    assert [l.strip() for l in p[3]["run"].strip().splitlines()] == list(IDENTIDADE)
    assert p[4]["run"].strip() == "python -m secclass.bot"
    assert p[4]["env"] == {
        "PYTHONPATH": "scripts",
        "GITHUB_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "ACAO": "${{ inputs.acao }}",
        "VERSAO": "${{ inputs.versao }}",
        "NOTAS": "${{ inputs.notas }}",
    }


def test_bot_nao_corre_nada_da_pr(bot_wf):
    sem_diretorio_de_trabalho(bot_wf)
    [co] = checkouts(bot_wf)
    assert "path" not in co["with"] and "repository" not in co["with"]
    for run in corridas(bot_wf):
        assert caminhos_pr(run) == [], run
        assert not re.search(r"refs/pull|pull_request|head_ref|refs/secclass|\bgh\b", run), run


# ---- os dois workflows ------------------------------------------------------------

def test_checkout_nunca_da_cabeca_da_pr(validar, bot_wf):
    for wf in (validar, bot_wf):
        assert checkouts(wf)
        for co in checkouts(wf):
            ref = str((co.get("with") or {}).get("ref", ""))
            assert "pull_request.head" not in ref and "head_ref" not in ref, co


def test_deteta_injecao_no_shell():
    assert interpola_dados_do_evento('echo "${{ github.event.issue.title }}"') == ["github.event.issue.title"]
    assert interpola_dados_do_evento("git switch ${{github.head_ref}}") == ["github.head_ref"]
    assert interpola_dados_do_evento("echo ${{ github.event.comment.body }} ${{ inputs.notas }}") == [
        "github.event.comment.body", "inputs.notas"]
    assert interpola_dados_do_evento('echo "$TITULO" ${{ runner.temp }}') == []


@pytest.mark.parametrize("nome", sorted({"validar.yml", "bot.yml"} | {p.name for p in WORKFLOWS.glob("*.yml")}))
def test_run_sem_dados_do_evento_interpolados(nome):
    """Os dados do evento chegam aos scripts pelo `GITHUB_EVENT_PATH` ou por `env:`, nunca escritos no shell."""
    for run in corridas(carregar(nome)):
        assert interpola_dados_do_evento(run) == [], run


# ---- python -m secclass.bot ----------------------------------------------------------

TRATADORES = ["tratar_issue", "tratar_comentario", "tratar_pr_fechado", "tratar_pr_manual", "atualizar_abertos",
              "lancar_se_necessario", "encher_fila", "publicar", "importar", "reconciliar"]
HOJE = date(2026, 12, 7)
EMPURRAR = ["atualizar_abertos", "lancar_se_necessario", "encher_fila"]


class _Data(date):
    @classmethod
    def today(cls):
        return HOJE


@pytest.fixture
def chamadas(monkeypatch, tmp_path):
    """Os tratadores do bot substituídos por gravadores; GitHub e git falsos; o ambiente do Actions."""
    feitas: list[tuple] = []
    falhar: set[str] = set()
    for nome in TRATADORES:
        def tratador(*args, _nome=nome):
            feitas.append((_nome, *args))
            if _nome in falhar:
                raise RuntimeError(f"{_nome} rebentou")
        monkeypatch.setattr(bot, nome, tratador)
    monkeypatch.setattr(bot, "GitHub", lambda token, repo: ("gh", token, repo))
    monkeypatch.setattr(bot, "RepoGit", lambda raiz: ("git", Path(raiz)))
    monkeypatch.setattr(bot, "date", _Data)
    monkeypatch.setenv("GITHUB_TOKEN", "segredo")
    monkeypatch.setenv("GITHUB_REPOSITORY", "dono/tabelas")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    for v in ("ACAO", "VERSAO", "NOTAS"):
        monkeypatch.delenv(v, raising=False)
    return feitas, falhar


def correr(monkeypatch, tmp_path, nome: str, evento: dict, entradas: dict | None = None) -> int:
    caminho = tmp_path / "evento.json"
    caminho.write_text(json.dumps(evento, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_NAME", nome)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(caminho))
    for k, v in (entradas or {}).items():
        monkeypatch.setenv(k, v)
    return bot.main()


PUSH_MAIN = {"ref": "refs/heads/main", "after": "abc"}
CASOS = [
    pytest.param("issues", {"action": "opened", "issue": {"number": 1}}, {}, (), [("tratar_issue", "EVENTO")], 0,
                 id="issue-aberta"),
    pytest.param("issues", {"action": "edited", "issue": {"number": 1}}, {}, (), [("tratar_issue", "EVENTO")], 0,
                 id="issue-editada"),
    pytest.param("issues", {"action": "reopened", "issue": {"number": 1}}, {}, (), [("tratar_issue", "EVENTO")], 0,
                 id="issue-reaberta"),
    pytest.param("issue_comment", {"action": "created", "comment": {"body": "/rejeitar Pr_15 «não»"}}, {}, (),
                 [("tratar_comentario", "EVENTO")], 0, id="comentario"),
    pytest.param("pull_request_target", {"action": "closed", "pull_request": {"number": 5}}, {}, (),
                 [("tratar_pr_fechado", "EVENTO")], 0, id="pr-fechada"),
    pytest.param("pull_request_target", {"action": "opened", "pull_request": {"number": 5}}, {}, (),
                 [("tratar_pr_manual", "EVENTO")], 0, id="pr-aberta"),
    pytest.param("pull_request_target", {"action": "reopened", "pull_request": {"number": 5}}, {}, (),
                 [("tratar_pr_manual", "EVENTO")], 0, id="pr-reaberta"),
    pytest.param("pull_request_target", {"action": "synchronize", "pull_request": {"number": 5}}, {}, (),
                 [("tratar_pr_manual", "EVENTO")], 0, id="pr-sincronizada"),
    pytest.param("push", PUSH_MAIN, {}, (), [(n,) for n in EMPURRAR], 0, id="push-main"),
    pytest.param("push", PUSH_MAIN, {}, {"atualizar_abertos"}, [(n,) for n in EMPURRAR], 1,
                 id="push-main-primeiro-falha"),
    pytest.param("push", PUSH_MAIN, {}, {"atualizar_abertos", "encher_fila"}, [(n,) for n in EMPURRAR], 1,
                 id="push-main-dois-falham"),
    pytest.param("push", {"ref": "refs/heads/sugestao/issue-12"}, {}, (), [], 0, id="push-outro-ramo"),
    pytest.param("push", {"ref": "refs/tags/v2.1"}, {}, (), [], 0, id="push-etiqueta"),
    pytest.param("schedule", {"schedule": "17 * * * *"}, {}, (), [("reconciliar",)], 0, id="horario"),
    pytest.param("workflow_dispatch", {"inputs": {}}, {"ACAO": "publicar", "VERSAO": " 2.1 ", "NOTAS": "Notas."}, (),
                 [("publicar", "2.1", "Notas.", HOJE)], 0, id="publicar"),
    pytest.param("workflow_dispatch", {"inputs": {}}, {"ACAO": "publicar", "VERSAO": "", "NOTAS": ""}, (),
                 [("publicar", None, "", HOJE)], 0, id="publicar-sem-versao"),
    pytest.param("workflow_dispatch", {"inputs": {}}, {"ACAO": "publicar"}, (),
                 [("publicar", None, "", HOJE)], 0, id="publicar-sem-entradas"),
    pytest.param("workflow_dispatch", {"inputs": {}}, {"ACAO": "importar"}, (), [("importar",)], 0, id="importar"),
    pytest.param("workflow_dispatch", {"inputs": {}}, {"ACAO": "reconciliar"}, (), [("reconciliar",)], 0,
                 id="reconciliar"),
    pytest.param("workflow_dispatch", {"inputs": {}}, {"ACAO": "apagar"}, (), [], 1, id="acao-desconhecida"),
    pytest.param("issues", {"action": "opened", "issue": {"number": 1}}, {}, {"tratar_issue"},
                 [("tratar_issue", "EVENTO")], 1, id="falha-inesperada"),
    pytest.param("watch", {"action": "started"}, {}, (), [], 0, id="evento-ignorado"),
]


@pytest.mark.parametrize("nome, evento, entradas, falham, esperado, codigo", CASOS)
def test_main_despacha_por_evento(monkeypatch, tmp_path, capsys, chamadas, nome, evento, entradas, falham,
                                  esperado, codigo):
    feitas, falhar = chamadas
    falhar.update(falham)

    assert correr(monkeypatch, tmp_path, nome, evento, entradas) == codigo

    ctx = bot.Contexto(("gh", "segredo", "dono/tabelas"), ("git", tmp_path))
    assert [f[0] for f in feitas] == [e[0] for e in esperado]
    for feita, e in zip(feitas, esperado):
        assert feita[1] == ctx
        assert list(feita[2:]) == [evento if x == "EVENTO" else x for x in e[1:]]
    erro = capsys.readouterr().err
    if codigo:  # uma linha em português antes do traceback
        assert any(l.startswith("secclass: ") and f"«{nome}»" in l for l in erro.splitlines()), erro
    else:
        assert erro == ""


def test_main_push_relanca_a_primeira_falha(monkeypatch, tmp_path, capsys, chamadas):
    _, falhar = chamadas
    falhar.update({"lancar_se_necessario", "encher_fila"})

    assert correr(monkeypatch, tmp_path, "push", PUSH_MAIN) == 1

    linhas = capsys.readouterr().err.splitlines()
    assert any("lancar_se_necessario rebentou" in l for l in linhas)
    ultima = [l for l in linhas if l.startswith("secclass: o bot falhou")]
    assert len(ultima) == 1 and "lancar_se_necessario rebentou" in ultima[0]


def test_main_sem_workspace_usa_a_pasta_atual(monkeypatch, tmp_path, chamadas):
    feitas, _ = chamadas
    monkeypatch.delenv("GITHUB_WORKSPACE")
    pasta = tmp_path / "checkout"
    pasta.mkdir()
    monkeypatch.chdir(pasta)

    assert correr(monkeypatch, tmp_path, "schedule", {}) == 0
    assert feitas == [("reconciliar", bot.Contexto(("gh", "segredo", "dono/tabelas"), ("git", pasta)))]


def test_main_sem_token_falha_com_mensagem(monkeypatch, tmp_path, capsys, chamadas):
    feitas, _ = chamadas
    monkeypatch.delenv("GITHUB_TOKEN")

    assert correr(monkeypatch, tmp_path, "schedule", {}) == 1
    assert feitas == []
    assert "GITHUB_TOKEN" in capsys.readouterr().err.splitlines()[0]


def test_modulo_executavel(tmp_path):
    """`python -m secclass.bot` corre `main`: 0 num evento ignorado, 1 sem token (sem tocar na rede)."""
    caminho = tmp_path / "evento.json"
    caminho.write_text(json.dumps({"ref": "refs/heads/outro"}), encoding="utf-8")
    ambiente = {**os.environ, "PYTHONPATH": str(RAIZ / "scripts"), "GITHUB_EVENT_NAME": "push",
                "GITHUB_EVENT_PATH": str(caminho), "GITHUB_TOKEN": "x", "GITHUB_REPOSITORY": "dono/tabelas",
                "GITHUB_WORKSPACE": str(tmp_path)}

    def correr_modulo(**mudar):
        amb = {k: v for k, v in {**ambiente, **mudar}.items() if v is not None}
        return subprocess.run([sys.executable, "-m", "secclass.bot"], env=amb, cwd=tmp_path, capture_output=True,
                              text=True)

    r = correr_modulo()
    assert r.returncode == 0, r.stderr
    r = correr_modulo(GITHUB_TOKEN=None)
    assert r.returncode == 1 and "GITHUB_TOKEN" in r.stderr.splitlines()[0], r.stderr


# ---- o site (GitHub Pages) -----------------------------------------------------------

def test_site_gatilhos_permissoes_e_concorrencia():
    wf = carregar("site.yml")
    assert wf["name"] == "Site"
    assert set(wf[True]) == {"push", "workflow_dispatch"}
    assert wf[True]["push"] == {"branches": ["main"]}
    assert wf["permissions"] == {"contents": "read", "pages": "write", "id-token": "write",
                                 "pull-requests": "read"}
    assert wf["concurrency"] == {"group": "pages", "cancel-in-progress": True}
    assert set(wf["jobs"]) == {"construir", "publicar"}
    assert wf["jobs"]["publicar"]["needs"] == "construir"
    assert wf["jobs"]["publicar"]["environment"]["name"] == "github-pages"
    assert any(p.get("uses") == "actions/deploy-pages@v4" for p in wf["jobs"]["publicar"]["steps"])
    assert any(p.get("uses") == "actions/upload-pages-artifact@v3" and p["with"]["path"] == "_site"
               for p in wf["jobs"]["construir"]["steps"])


def test_site_nunca_publica_repositorio_privado():
    wf = carregar("site.yml")
    for nome, job in wf["jobs"].items():
        assert job["if"] == "github.event.repository.private == false", nome


def test_site_checkout_com_historia_e_etiquetas():
    wf = carregar("site.yml")
    [co] = checkouts(wf)
    assert co["with"]["fetch-depth"] == 0
    assert any("python -m secclass.site" in r and "PYTHONPATH=scripts" in r for r in corridas(wf))
    [gerar] = [p for p in passos(wf) if "secclass.site" in p.get("run", "")]
    assert gerar["env"]["GITHUB_TOKEN"] == "${{ github.token }}"


def test_bot_pode_despachar_workflows():
    assert carregar("bot.yml")["permissions"]["actions"] == "write"
