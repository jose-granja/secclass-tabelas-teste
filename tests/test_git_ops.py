import subprocess

import pytest
from ajudas import troca

from secclass.dados import ficheiros_de_dados
from secclass.git_ops import RAMOS_DO_BOT, RepoGit
from secclass.github_api import ErroGitHub, GitHub


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo.raiz), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def test_ler_dados_em_ref_sem_checkout(repo_git, dados_mini):
    assert repo_git.ler_dados("origin/main") == dados_mini


def test_escrever_ramo_e_sem_diferencas(repo_git, dados_mini):
    ficheiros = ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Novo"))
    sha = repo_git.escrever_ramo("sugestao/issue-1", "origin/main", ficheiros, "Sugestão #1")
    assert repo_git.ler_dados(sha).termo("Pr_15").titulo_pt == "Novo"
    assert repo_git.escrever_ramo("x", "origin/main", ficheiros_de_dados(dados_mini), "nada") is None
    # empurrado para a origem, com a identidade do bot, e sem worktrees pendentes
    repo_git.buscar()
    assert repo_git.sha("origin/sugestao/issue-1") == sha
    assert _git(repo_git, "log", "-1", "--format=%an <%ae>", sha) == \
        "github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>"
    assert _git(repo_git, "worktree", "list").count("\n") == 0
    # o ramo "x" nunca foi criado
    assert "x" not in _git(repo_git, "ls-remote", "--heads", "origin")
    repo_git.apagar_ramo("sugestao/issue-1")
    assert "sugestao/issue-1" not in _git(repo_git, "ls-remote", "--heads", "origin")


def test_escrever_ramo_substitui_tabelas(repo_git, dados_mini):
    ficheiros = ficheiros_de_dados(dados_mini)
    removido = next(k for k in ficheiros if k.endswith(".csv"))
    del ficheiros[removido]
    sha = repo_git.escrever_ramo("r", "origin/main", ficheiros, "sem csv")
    assert removido not in repo_git.ler_ficheiros(sha)


def test_ramos_em_so_os_ramos_do_bot_na_origem(repo_git, dados_mini):
    """`ramos_em(sha, RAMOS_DO_BOT)`: os ramos `sugestao/`, `revisao/` e `versao/` da origem cuja ponta é `sha`."""
    assert RAMOS_DO_BOT == ("sugestao/", "revisao/", "versao/")
    sha = repo_git.escrever_ramo("sugestao/issue-1", "origin/main",
                                 ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Novo")), "s")
    outro = repo_git.escrever_ramo("revisao/lote-001", "origin/main",
                                   ficheiros_de_dados(troca(dados_mini, "Pr_20", titulo_pt="Madeira")), "r")
    for ramo in ("versao/v2.1", "sugestaoX/y", "feature/sugestao/z"):
        _git(repo_git, "push", "origin", f"{sha}:refs/heads/{ramo}")
    _git(repo_git, "update-ref", "refs/heads/sugestao/local", outro)  # um ramo local não conta
    repo_git.buscar()

    assert repo_git.ramos_em(sha, RAMOS_DO_BOT) == ["refs/remotes/origin/sugestao/issue-1",
                                                     "refs/remotes/origin/versao/v2.1"]
    assert repo_git.ramos_em(outro, RAMOS_DO_BOT) == ["refs/remotes/origin/revisao/lote-001"]
    assert repo_git.ramos_em(repo_git.sha("origin/main"), RAMOS_DO_BOT) == []


def test_ficheiros_alterados_e_merge_base(repo_git, dados_mini):
    base = repo_git.sha("origin/main")
    ficheiros = ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Novo"))
    sha = repo_git.escrever_ramo("sugestao/issue-2", "origin/main", ficheiros, "m")
    assert repo_git.ficheiros_alterados("origin/main", sha) == ["tabelas/Pr.csv"]
    assert repo_git.merge_base("origin/main", sha) == base


def test_buscar_pr_traz_a_cabeca_sem_checkout(repo_git, dados_mini):
    origem = _git(repo_git, "remote", "get-url", "origin")
    # como no GitHub: a cabeça da PR #7 só existe na origem, em refs/pull/7/head
    sha = repo_git.escrever_ramo("tmp-7", "origin/main",
                                 ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Novo")), "pr 7")
    subprocess.run(["git", "-C", origem, "update-ref", "refs/pull/7/head", sha], check=True)
    repo_git.apagar_ramo("tmp-7")
    cabeca = _git(repo_git, "rev-parse", "HEAD")

    assert repo_git.buscar_pr(7) == sha
    assert repo_git.sha("refs/secclass/pr-7") == sha
    assert repo_git.ler_dados("refs/secclass/pr-7").termo("Pr_15").titulo_pt == "Novo"
    assert _git(repo_git, "rev-parse", "HEAD") == cabeca and _git(repo_git, "status", "--porcelain") == ""

    # um push novo para a PR (mesmo reescrevendo o histórico) substitui a ref local
    outro = repo_git.escrever_ramo("tmp-7b", "origin/main",
                                   ficheiros_de_dados(troca(dados_mini, "Pr_20", titulo_pt="Outro")), "pr 7 v2")
    subprocess.run(["git", "-C", origem, "update-ref", "refs/pull/7/head", outro], check=True)
    repo_git.apagar_ramo("tmp-7b")
    assert repo_git.buscar_pr(7) == outro
    assert repo_git.sha("refs/secclass/pr-7") == outro
    # a busca normal (--prune) não apaga a ref local da PR
    repo_git.buscar()
    assert repo_git.sha("refs/secclass/pr-7") == outro


def test_escrever_ramo_reutiliza_commit_igual(repo_git, dados_mini, monkeypatch):
    comandos = []
    original = repo_git._git

    def registar(*args, **kw):
        comandos.append(args[0])
        return original(*args, **kw)

    monkeypatch.setattr(repo_git, "_git", registar)
    ficheiros = ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Novo"))
    sha = repo_git.escrever_ramo("sugestao/issue-3", "origin/main", ficheiros, "Sugestão #3")
    assert "commit" in comandos and "push" in comandos
    # mesma árvore, mesmo pai e mesma mensagem: nada é reescrito (sem force-push a cada atualização)
    comandos.clear()
    assert repo_git.escrever_ramo("sugestao/issue-3", "origin/main", ficheiros, "Sugestão #3") == sha
    assert "commit" not in comandos and "push" not in comandos
    # mensagem diferente (p. ex. outro título ou outros co-autores) → commit novo
    outro = repo_git.escrever_ramo("sugestao/issue-3", "origin/main", ficheiros, "Sugestão #3 · outro")
    assert outro != sha
    repo_git.buscar()
    assert repo_git.sha("origin/sugestao/issue-3") == outro
    # main avançou → commit novo sobre a main nova
    repo_git.escrever_ramo("main", "origin/main", ficheiros_de_dados(troca(dados_mini, "Pr_20", titulo_pt="X")), "m")
    repo_git.buscar()
    novo = repo_git.escrever_ramo("sugestao/issue-3", "origin/main",
                                  ficheiros_de_dados(troca(troca(dados_mini, "Pr_20", titulo_pt="X"),
                                                           "Pr_15", titulo_pt="Novo")), "Sugestão #3 · outro")
    assert novo != outro and _git(repo_git, "rev-parse", f"{novo}^") == repo_git.sha("origin/main")


def test_ler_ficheiros(repo_git, dados_mini):
    f = repo_git.ler_ficheiros("origin/main")
    assert set(f) == {k for k in ficheiros_de_dados(dados_mini) if k.startswith("tabelas/")}


def test_ler_ficheiros_devolve_bytes_se_nao_utf8(repo_git, dados_mini):
    csv_utf8 = ficheiros_de_dados(dados_mini)["tabelas/Pr.csv"]
    _git(repo_git, "checkout", "-q", "-b", "excel", "origin/main")
    (repo_git.raiz / "tabelas" / "Pr.csv").write_bytes(csv_utf8.encode("cp1252"))
    _git(repo_git, "commit", "-q", "-am", "cp1252")

    f = repo_git.ler_ficheiros("excel")
    assert f["tabelas/Pr.csv"] == csv_utf8.encode("cp1252")  # não rebenta: a validação aponta-o
    assert f["tabelas/Co.csv"] == ficheiros_de_dados(dados_mini)["tabelas/Co.csv"]


def test_tags(repo_git):
    assert repo_git.ultima_tag() is None
    repo_git.etiquetar("v1.9", "origin/main", "um")
    repo_git.etiquetar("v1.10", "origin/main", "dois")
    assert repo_git.ultima_tag() == "v1.10"
    assert sorted(repo_git.tags_versao()) == ["v1.10", "v1.9"]
    assert "v1.10" in _git(repo_git, "ls-remote", "--tags", "origin")
    assert repo_git.data_tag("v1.10").startswith("20")


def test_cli_validar(repo_git, dados_mini, capsys):
    from secclass.validar import main

    ok = repo_git.escrever_ramo("ok", "origin/main",
                                ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos")), "ok")
    mau = repo_git.escrever_ramo("mau", "origin/main",
                                 ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_en="Other")), "mau")
    base = ["--repo", str(repo_git.raiz), "--base", "origin/main"]
    assert main([*base, "--head", ok]) == 0
    capsys.readouterr()
    assert main([*base, "--head", mau]) == 1
    linhas = [l for l in capsys.readouterr().out.splitlines() if "campo-bloqueado" in l]
    assert linhas
    assert all(l.startswith("[campo-bloqueado] ") and l.count("[campo-bloqueado]") == 1 for l in linhas)


# ---- cliente GitHub, com `requests` simulado --------------------------------

class Resp:
    def __init__(self, status=200, json=None, headers=None):
        self.status_code, self._json, self.headers = status, json, headers or {}
        self.content = b"x" if json is not None else b""

    def json(self):
        return self._json


@pytest.fixture
def cliente(monkeypatch):
    esperas = []
    gh = GitHub("tok", "o/r", dormir=esperas.append)
    gh.esperas = esperas
    gh.pedidos = []
    gh.respostas = []

    def request(metodo, url, **kw):
        gh.pedidos.append((metodo, url, kw))
        return gh.respostas.pop(0)

    monkeypatch.setattr(gh._sessao, "request", request)
    return gh


def test_github_pagina_e_erro(cliente):
    cliente.respostas = [
        Resp(json=[{"number": 1}, {"number": 2, "pull_request": {}}],
             headers={"Link": '<https://api.github.com/p2>; rel="next", <https://api.github.com/p9>; rel="last"'}),
        Resp(json=[{"number": 3}]),
    ]
    assert [i["number"] for i in cliente.listar_issues("sugestão")] == [1, 3]
    m, url, kw = cliente.pedidos[0]
    assert url == "https://api.github.com/repos/o/r/issues"
    assert kw["params"]["per_page"] == 100 and kw["params"]["labels"] == "sugestão"
    assert kw["headers"]["Authorization"] == "Bearer tok"
    assert kw["headers"]["X-GitHub-Api-Version"] == "2022-11-28" and kw["timeout"] == 30
    assert cliente.pedidos[1][1] == "https://api.github.com/p2"

    cliente.respostas = [Resp(422, {"message": "Validation Failed", "errors": [{"code": "invalid"}]})]
    with pytest.raises(ErroGitHub) as e:
        cliente.criar_pr("t", "ramo", "corpo")
    assert e.value.status == 422
    assert "Validation Failed" in str(e.value) and "POST" in str(e.value) and "422" in str(e.value)


def test_retirar_rotulo_ignora_404_e_codifica(cliente):
    cliente.respostas = [Resp(404, {"message": "Label does not exist"})]
    cliente.retirar_rotulo(5, "sugestão:título")
    assert cliente.pedidos[0][1].endswith("/issues/5/labels/sugest%C3%A3o%3At%C3%ADtulo")


def test_permissao(cliente):
    cliente.respostas = [Resp(404, {"message": "Not Found"})]
    assert cliente.permissao("x") == "none"
    cliente.respostas = [Resp(200, {"permission": "admin"})]
    assert cliente.permissao("y") == "admin"


def test_retry_503_e_retry_after(cliente):
    cliente.respostas = [Resp(503, {"message": "x"}), Resp(200, {"state": "open"})]
    assert cliente.obter_pr(1) == {"state": "open"}
    assert len(cliente.pedidos) == 2 and cliente.esperas
    cliente.esperas.clear()
    cliente.respostas = [Resp(429, {"message": "slow"}, {"Retry-After": "500"}), Resp(200, {"state": "open"})]
    cliente.obter_pr(1)
    assert cliente.esperas == [60]
    cliente.respostas = [Resp(503, {"message": "x"})] * 3
    with pytest.raises(ErroGitHub):
        cliente.obter_pr(1)


def test_estado_commit_trunca(cliente):
    cliente.respostas = [Resp(201, {})]
    cliente.estado_commit("abc", "failure", "x" * 300)
    corpo = cliente.pedidos[0][2]["json"]
    assert len(corpo["description"]) == 140 and corpo["context"] == "validar" and corpo["state"] == "failure"


def test_estado_commit_com_ligacao(cliente):
    cliente.respostas = [Resp(201, {}), Resp(201, {})]
    cliente.estado_commit("abc", "pending", "A validar.", url="https://github.com/o/r/actions/runs/9")
    cliente.estado_commit("abc", "success", "ok")
    com, sem = (p[2]["json"] for p in cliente.pedidos)
    assert com["target_url"] == "https://github.com/o/r/actions/runs/9"
    assert "target_url" not in sem


def test_estado_le_o_contexto_validar(cliente):
    cliente.respostas = [Resp(json={"state": "failure", "statuses": [
        {"context": "outro", "state": "success", "description": "x"},
        {"context": "validar", "state": "failure", "description": "[placeholder] Pr_15"},
    ]})]
    assert cliente.estado("abc") == ("failure", "[placeholder] Pr_15")
    m, url, _ = cliente.pedidos[0]
    assert m == "GET" and url == "https://api.github.com/repos/o/r/commits/abc/status"
    cliente.respostas = [Resp(json={"state": "pending", "statuses": []})]
    assert cliente.estado("abc") is None


def test_prs_fundidos_desde(cliente):
    cliente.respostas = [Resp(json=[
        {"number": 3, "updated_at": "2026-03-02T00:00:00Z", "merged_at": "2026-03-02T00:00:00Z"},
        {"number": 2, "updated_at": "2026-03-01T12:00:00Z", "merged_at": None},
        {"number": 1, "updated_at": "2026-02-01T00:00:00Z", "merged_at": "2026-01-01T00:00:00Z"},
    ])]
    assert [p["number"] for p in cliente.listar_prs_fundidos_desde("2026-03-01T00:00:00Z")] == [3]


def test_release_em_rascunho_ficheiros_e_publicacao(cliente, tmp_path):
    f = tmp_path / "a.xlsx"
    f.write_bytes(b"dados")
    rascunho = {"id": 7, "tag_name": "v2.1", "draft": True, "assets": [],
                "upload_url": "https://uploads.github.com/x/assets{?name,label}"}
    cliente.respostas = [Resp(json=[rascunho])]
    assert cliente.listar_releases() == [rascunho]  # inclui rascunhos (o endpoint por etiqueta não os devolve)
    assert cliente.pedidos[-1][:2] == ("GET", "https://api.github.com/repos/o/r/releases")

    cliente.respostas = [Resp(201, rascunho)]
    assert cliente.criar_rascunho_release("v2.1", "SECClasS 2.1", "notas") == rascunho
    m, url, kw = cliente.pedidos[-1]
    assert (m, url) == ("POST", "https://api.github.com/repos/o/r/releases")
    assert kw["json"] == {"tag_name": "v2.1", "name": "SECClasS 2.1", "body": "notas", "draft": True}

    cliente.respostas = [Resp(201, {})]
    cliente.enviar_ficheiro_release(rascunho, f)
    m, url, kw = cliente.pedidos[-1]
    assert (m, url) == ("POST", "https://uploads.github.com/x/assets") and kw["params"] == {"name": "a.xlsx"}
    assert kw["headers"]["Content-Type"] == "application/octet-stream" and kw["data"] == b"dados"

    cliente.respostas = [Resp(204)]
    cliente.apagar_ficheiro_release(31)
    assert cliente.pedidos[-1][:2] == ("DELETE", "https://api.github.com/repos/o/r/releases/assets/31")

    cliente.respostas = [Resp(200, {**rascunho, "draft": False})]
    cliente.publicar_release(7)
    m, url, kw = cliente.pedidos[-1]
    assert (m, url, kw["json"]) == ("PATCH", "https://api.github.com/repos/o/r/releases/7", {"draft": False})


def test_falso_github_tem_as_mesmas_assinaturas():
    import inspect

    from falso_github import FalsoGitHub

    publicos = [n for n, f in inspect.getmembers(GitHub, inspect.isfunction) if not n.startswith("_")]
    for nome in publicos:
        assert list(inspect.signature(getattr(FalsoGitHub, nome)).parameters) == \
            list(inspect.signature(getattr(GitHub, nome)).parameters), nome
    f = FalsoGitHub()
    assert f.criar_pr("t", "r", "c") == 1 and f.criar_issue("i", "c", ["sugestão"]) == 2
    assert f.permissao("x") == "none"


def test_ficheiros_alterados_lista_origem_e_destino_de_renomeacoes(repo_git):
    raiz = repo_git.raiz
    _git(repo_git, "checkout", "-q", "-b", "ren", "origin/main")
    _git(repo_git, "mv", "tabelas/introducao.md", "tabelas/X.csv")
    _git(repo_git, "commit", "-q", "-m", "mv")
    assert set(repo_git.ficheiros_alterados("origin/main", "ren")) == {"tabelas/introducao.md", "tabelas/X.csv"}
