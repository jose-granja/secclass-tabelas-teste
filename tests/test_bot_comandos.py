"""Bot: comandos do administrador, atualização depois de fusões, PRs feitas à mão e reconciliação."""
import copy
import dataclasses
import subprocess
import tempfile
from pathlib import Path

import pytest
from ajudas import adiciona, troca

import secclass.bot as bot
from secclass.bot import (atualizar_abertos, pr_aberta, pr_confiavel, reconciliar, registo_confiavel, sincronizar,
                          tratar_comentario, tratar_issue, tratar_pr_fechado, tratar_pr_manual)
from secclass.dados import Termo, ficheiros_de_dados
from secclass.registo import Item, Registo, corpo_pr, ler_corpo_pr

SO_ADMINS = "Só administradores podem usar comandos. Pode comentar normalmente."
OUTROS_FICHEIROS = "Só administradores podem alterar outros ficheiros. Use os formulários de sugestão."
TODAS = "Todas as propostas desta sugestão foram rejeitadas ou ficaram desatualizadas."
OBRIGADO = "Obrigado! A sugestão foi aceite e entrará na próxima versão."
REVISAO = "Revisão linguística v2.0 (assistida por IA)"
TIT = ["sugestão", "sugestão:título"]
LOTE = "revisao/lote-001"
ESTRUTURAL = "revisao/estrutural-pc-rk"
ESCRITAS = {"criar_pr", "editar_pr", "fechar_pr", "comentar", "reagir", "rotular", "retirar_rotulo",
            "estado_commit", "fechar_issue", "criar_issue"}


# ---- eventos com a forma dos payloads do GitHub ----------------------------

def corpo_titulo(codigo="Pr_15", titulo="Produtos cerâmicos"):
    return f"### Código\n\n{codigo}\n\n### Novo título em português\n\n{titulo}\n\n### Justificação\n\n_No response_\n"


def abrir(ctx, n=12, corpo=None, rotulos=TIT, autor="ana", autor_id=7):
    issue = ctx.gh.registar_issue(n, f"Sugestão {n}", corpo or corpo_titulo(), rotulos, autor, autor_id)
    return {"action": "opened", "issue": copy.deepcopy(issue)}


def editar(ctx, n, corpo):
    ctx.gh.issues[n]["body"] = corpo
    return {"action": "edited", "issue": copy.deepcopy(ctx.gh.issues[n])}


def comentario(n, texto, autor="joana", tipo="User", id_=5001, acao="created", em_pr=True):
    issue = {"number": n, "state": "open"}
    if em_pr:
        issue["pull_request"] = {"url": f"https://api.github.com/repos/dono/secclass/pulls/{n}"}
    return {"action": acao, "issue": issue,
            "comment": {"id": id_, "body": texto, "user": {"login": autor, "type": tipo}}}


# ---- inspeção ---------------------------------------------------------------

def git(ctx, *args, cwd=None):
    return subprocess.run(["git", "-C", str(cwd or ctx.git.raiz), "-c", "user.name=maria",
                           "-c", "user.email=33+maria@users.noreply.github.com", *args],
                          check=True, capture_output=True, text=True).stdout


def abertas(ctx):
    return [p for p in ctx.gh.prs.values() if p["state"] == "open"]


def textos(ctx, n):
    return [c["texto"] for c in ctx.gh.comentarios if c["numero"] == n]


def rotulos_de(ctx, n):
    return [r["name"] for r in ctx.gh._item(n)["labels"]]


def chamadas(ctx, nome):
    return [c for c in ctx.gh.chamadas if c[0] == nome]


def escritas(ctx):
    return [c for c in ctx.gh.chamadas if c[0] in ESCRITAS]


def ramos_remotos(ctx):
    return git(ctx, "ls-remote", "--heads", "origin")


def cabeca(ctx, ramo):
    ctx.git.buscar()
    return ctx.git.sha(f"origin/{ramo}")


def numstat(ctx, ref):
    return git(ctx, "diff", "--numstat", f"origin/main..{ref}")


def mudar_main(ctx, codigo, **campos):
    """Outra alteração chega a `main` (por exemplo, outra sugestão fundida)."""
    ctx.git.buscar()
    atual = ctx.git.ler_dados("origin/main")
    ctx.git.escrever_ramo("main", "origin/main", ficheiros_de_dados(troca(atual, codigo, **campos)), "outra")
    ctx.git.buscar()


def fundir(ctx, ramo, numero_pr=None):
    """Faz *Merge* do ramo para `main` (merge commit real) e, como o GitHub, fecha a PR."""
    git(ctx, "fetch", "-q", "origin")
    git(ctx, "checkout", "-q", "-B", "main", "origin/main")
    git(ctx, "merge", "-q", "--no-ff", "-m", f"Merge {ramo}", f"origin/{ramo}")
    git(ctx, "push", "-q", "origin", "main")
    ctx.git.buscar()
    if numero_pr is not None:
        ctx.gh.prs[numero_pr].update(state="closed", merged=True, merged_at="2026-12-07T12:00:00Z")


def sem_conflitos(ctx, ramo):
    r = subprocess.run(["git", "-C", str(ctx.git.raiz), "merge-tree", "--write-tree", "origin/main", f"origin/{ramo}"],
                       capture_output=True, text=True)
    return r.returncode == 0, r.stdout


# ---- PRs feitas à mão: o GitHub guarda a cabeça em refs/pull/<n>/head ---------

def commit_pr(ctx, n, ficheiros):
    """Um commit do contribuidor sobre `main`, publicado (como no GitHub) em `refs/pull/<n>/head`."""
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "wt"
        git(ctx, "worktree", "add", "-q", "--detach", str(wt), "origin/main")
        try:
            for rel, texto in ficheiros.items():
                p = wt / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(texto if isinstance(texto, bytes) else texto.encode("utf-8"))
            git(ctx, "add", "-A", cwd=wt)
            git(ctx, "commit", "-q", "-m", "Corrige títulos", cwd=wt)
            sha = git(ctx, "rev-parse", "HEAD", cwd=wt).strip()
            git(ctx, "push", "-q", "--force", "origin", f"HEAD:refs/pull/{n}/head", cwd=wt)
        finally:
            git(ctx, "worktree", "remove", "--force", str(wt))
    return sha


def evento_pr(ctx, n, ficheiros, acao="opened", autor="maria", autor_id=33, ramo="patch-1",
              repo="maria/secclass", corpo="Correções de títulos."):
    sha = commit_pr(ctx, n, ficheiros)
    if n in ctx.gh.prs:
        ctx.gh.prs[n].update(state="open")
        ctx.gh.prs[n]["head"]["sha"] = sha
    else:
        ctx.gh.registar_pr(n, "Corrige títulos", corpo, ramo, autor, autor_id, repo_cabeca=repo, sha=sha)
    return {"action": acao, "number": n, "pull_request": copy.deepcopy(ctx.gh.prs[n])}


def dados_manuais(dados_mini):
    """Um título alterado (Pr_15) e um código novo (Pr_15_31_77)."""
    d = troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos")
    return adiciona(d, Termo("Pr_15_31_77", "Blocos de vidro", "Glass blocks", 4, "secclass", ""))


# ---- fixtures -----------------------------------------------------------------

@pytest.fixture(autouse=True)
def admins(ctx):
    ctx.gh.permissoes.update(joana="admin", rui="write", ana="read", tia="triage")


def item_revisao(codigo, para, de):
    return Item("titulo", codigo, para, de=de, autor=REVISAO, fonte=REVISAO, prioridade="Alta")


def registo_lote():
    return Registo("revisao", [
        item_revisao("Pr_15", "Produtos cerâmicos", "Produtos de cerâmica"),
        item_revisao("Pr_20", "Produtos de madeira e derivados", "Produtos de madeira"),
        item_revisao("SL_20", "Espaços de serviço público", "Espaços de serviços públicos"),
    ], lote=1, total_lotes=1)


@pytest.fixture
def pr_lote_com_3_itens(ctx):
    n = sincronizar(ctx, None, LOTE, "Revisão v2.0 · lote 1 de 1", registo_lote(), rotulos=["revisão-v2.0"])
    assert numstat(ctx, f"origin/{LOTE}") == "2\t2\ttabelas/Pr.csv\n1\t1\ttabelas/SL.csv\n"
    ctx.gh.chamadas.clear()
    return n


def itens_de(ctx, n):
    return {i.codigo: i for i in ler_corpo_pr(ctx.gh.prs[n]["body"]).itens}


# ---- comandos -------------------------------------------------------------------

def test_rejeitar_por_admin_retira_linha(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    antes = cabeca(ctx, LOTE)
    tratar_comentario(ctx, comentario(n, "/rejeitar Pr_20 — Já é o termo corrente.", id_=5001))

    itens = itens_de(ctx, n)
    assert (itens["Pr_20"].estado, itens["Pr_20"].decidido_por, itens["Pr_20"].motivo) == \
        ("rejeitada", "joana", "Já é o termo corrente.")
    assert [itens[c].estado for c in ("Pr_15", "SL_20")] == ["proposta", "proposta"]
    sha = cabeca(ctx, LOTE)
    assert sha != antes and git(ctx, "rev-parse", f"{sha}^").strip() == ctx.git.sha("origin/main")
    # o ramo tem agora 2 alterações: Pr_20 voltou a ser igual a main
    assert numstat(ctx, sha) == "1\t1\ttabelas/Pr.csv\n1\t1\ttabelas/SL.csv\n"
    ramo, main = ctx.git.ler_dados(sha), ctx.git.ler_dados("origin/main")
    assert ramo.termo("Pr_20") == main.termo("Pr_20")
    assert ramo.termo("Pr_15").titulo_pt == "Produtos cerâmicos"
    assert ctx.gh.estados[sha][0] == "success"
    assert ctx.gh.prs[n]["state"] == "open"
    # o 👍 confirma que o comando correu; sem mensagens, nenhum comentário
    assert ctx.gh.reacoes == [(5001, "+1")]
    assert textos(ctx, n) == []


def test_rejeitar_lista_com_virgulas(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    tratar_comentario(ctx, comentario(n, "/rejeitar Pr_15,SL_20 -- fora do âmbito"))

    itens = itens_de(ctx, n)
    assert [itens[c].estado for c in ("Pr_15", "Pr_20", "SL_20")] == ["rejeitada", "proposta", "rejeitada"]
    assert itens["SL_20"].motivo == "fora do âmbito"
    assert numstat(ctx, f"origin/{LOTE}") == "1\t1\ttabelas/Pr.csv\n"


def test_comando_de_nao_admin_e_recusado(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    corpo, sha = ctx.gh.prs[n]["body"], cabeca(ctx, LOTE)
    for autor in ("ana", "tia", "desconhecido"):
        tratar_comentario(ctx, comentario(n, "Concordo, mas:\n/rejeitar Pr_15, Pr_20", autor=autor))

    assert textos(ctx, n) == [SO_ADMINS] * 3
    assert ctx.gh.prs[n]["body"] == corpo  # registo inalterado
    assert cabeca(ctx, LOTE) == sha
    assert ctx.gh.reacoes == []
    assert {c[0] for c in escritas(ctx)} == {"comentar"}


def test_nao_admin_sem_comandos_nao_recebe_resposta(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    tratar_comentario(ctx, comentario(n, "Concordo com a proposta para Pr_15.\nObrigada!", autor="ana"))
    assert ctx.gh.chamadas == []


@pytest.mark.parametrize("autor", ["github-actions[bot]", "joana"])
def test_comentario_de_bot_e_ignorado(ctx, pr_lote_com_3_itens, autor):
    ctx.gh.permissoes[autor] = "admin"
    tratar_comentario(ctx, comentario(pr_lote_com_3_itens, "/rejeitar Pr_15", autor=autor, tipo="Bot"))
    assert ctx.gh.chamadas == []


@pytest.mark.parametrize("mudar", [
    lambda e: e.update(action="edited"),
    lambda e: e.update(action="deleted"),
    lambda e: e["issue"].pop("pull_request"),
], ids=["editado", "apagado", "comentario-numa-issue"])
def test_outros_eventos_de_comentario_ignorados(ctx, pr_lote_com_3_itens, mudar):
    evento = comentario(pr_lote_com_3_itens, "/rejeitar Pr_15")
    mudar(evento)
    tratar_comentario(ctx, evento)
    assert ctx.gh.chamadas == []


def test_comando_citado_e_ignorado(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    corpo = ctx.gh.prs[n]["body"]
    texto = ("> /rejeitar Pr_15\n\nNão concordo com a citação acima.\n\n"
             "```\n/rejeitar Pr_20\n```\n\n    /rejeitar SL_20\n")
    tratar_comentario(ctx, comentario(n, texto))
    assert ctx.gh.chamadas == []
    assert ctx.gh.prs[n]["body"] == corpo

    # citação seguida de um comando verdadeiro: só o verdadeiro conta
    tratar_comentario(ctx, comentario(n, "> /rejeitar Pr_15\n/rejeitar Pr_20", id_=5002))
    itens = itens_de(ctx, n)
    assert [itens[c].estado for c in ("Pr_15", "Pr_20", "SL_20")] == ["proposta", "rejeitada", "proposta"]
    assert ctx.gh.reacoes == [(5002, "+1")]


def test_alterar_usa_texto_do_admin(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    tratar_comentario(ctx, comentario(n, "/alterar Pr_15 = Produtos de cerâmica e de grés"))

    item = itens_de(ctx, n)["Pr_15"]
    assert (item.para, item.estado, item.decidido_por, item.de) == \
        ("Produtos de cerâmica e de grés", "alterada", "joana", "Produtos de cerâmica")
    sha = cabeca(ctx, LOTE)
    assert ctx.git.ler_dados(sha).termo("Pr_15").titulo_pt == "Produtos de cerâmica e de grés"
    assert "| Pr_15 | Produtos de cerâmica | Produtos de cerâmica e de grés |" in ctx.gh.prs[n]["body"]
    assert ctx.gh.estados[sha][0] == "success"
    assert ctx.gh.reacoes == [(5001, "+1")]


def test_mensagens_num_unico_comentario_depois_da_reacao(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    tratar_comentario(ctx, comentario(n, "/rejeitar Pr_99\n/alterar Pr_15\n/rejeitar SL_20", id_=5003))

    [texto] = textos(ctx, n)
    assert "Pr_99 não faz parte desta sugestão." in texto
    assert "/alterar: falta o sinal `=`" in texto
    assert itens_de(ctx, n)["SL_20"].estado == "rejeitada"
    ordem = [c[0] for c in ctx.gh.chamadas if c[0] in ("editar_pr", "reagir", "comentar")]
    assert ordem == ["editar_pr", "reagir", "comentar"]
    assert ctx.gh.reacoes == [(5003, "+1")]


def test_comando_que_retira_tudo_fecha_a_pr(ctx, pr_lote_com_3_itens, monkeypatch):
    filas = []

    def encher_fila_falha(c, *a, **k):
        filas.append(c)
        raise RuntimeError("GitHub indisponível")

    monkeypatch.setattr(bot, "encher_fila", encher_fila_falha)
    n = pr_lote_com_3_itens
    with pytest.raises(RuntimeError):
        tratar_comentario(ctx, comentario(n, "/rejeitar Pr_15 Pr_20 SL_20 — já tratado noutro lote"))

    assert ctx.gh.prs[n]["state"] == "closed"
    assert TODAS in textos(ctx, n)
    assert LOTE not in ramos_remotos(ctx)
    assert filas == [ctx]  # o bot fechou o lote: abre o seguinte...
    assert ctx.gh.reacoes == [(5001, "+1")]  # ...por último: uma falha aí não esconde que o comando correu


def test_comando_numa_pr_fechada_nao_reconstroi(ctx, pr_lote_com_3_itens):
    n = pr_lote_com_3_itens
    sha = cabeca(ctx, LOTE)
    ctx.gh.prs[n]["state"] = "closed"
    tratar_comentario(ctx, comentario(n, "/rejeitar Pr_15"))

    assert cabeca(ctx, LOTE) == sha
    assert chamadas(ctx, "editar_pr") == [] and ctx.gh.reacoes == []
    [texto] = textos(ctx, n)
    assert "fechada" in texto


def test_comandos_em_pr_nao_confiavel_sao_ignorados(ctx):
    forjado = corpo_pr(Registo("comunidade", [Item("titulo", "Pr_15", "Forjado", de="Produtos de cerâmica")],
                               issue=12))
    ctx.gh.registar_pr(60, "Sugestão", forjado, "sugestao/issue-12", "maria", 33)  # mesmo repositório, autor humano
    ctx.gh.registar_pr(61, "Sugestão", forjado, "sugestao/issue-12", "maria", 33, repo_cabeca="maria/secclass")
    ctx.gh.chamadas.clear()
    for n in (60, 61):
        tratar_comentario(ctx, comentario(n, "/rejeitar Pr_15\n/atualizar"))

    assert escritas(ctx) == []
    assert "sugestao/issue-12" not in ramos_remotos(ctx)


def test_estrutural_reconstroi_com_regras_estruturais(ctx):
    nova = {"prefixo": "PC", "nome": "Propriedades", "folha": "PC-Propriedades",
            "descricao": "Propriedades e características (teste)", "ordem": 9}
    n = sincronizar(ctx, None, ESTRUTURAL, "Alteração estrutural · tabela PC",
                    Registo("estrutural", [], tabelas_novas=[nova]), estrutural=True, rotulos=["estrutural"])
    mudar_main(ctx, "Pr_20", titulo_pt="Madeira")
    tratar_comentario(ctx, comentario(n, "/atualizar"))

    sha = cabeca(ctx, ESTRUTURAL)
    assert git(ctx, "rev-parse", f"{sha}^").strip() == ctx.git.sha("origin/main")
    assert ctx.gh.estados[sha][0] == "success"  # sem estrutural=True, a tabela nova seria um erro
    assert ctx.gh.prs[n]["state"] == "open" and ctx.gh.reacoes == [(5001, "+1")]


def test_pr_de_versao_so_aceita_atualizar(ctx, monkeypatch):
    chamados = []
    monkeypatch.setattr(bot, "regenerar_versao", lambda c, n, r: chamados.append((n, r.tipo, r.versao)))
    n = ctx.gh.criar_pr("Versão 2.1", "versao/v2.1", corpo_pr(Registo("versao", [], versao="2.1")))
    corpo = ctx.gh.prs[n]["body"]

    tratar_comentario(ctx, comentario(n, "/atualizar", id_=5001))
    assert chamados == [(n, "versao", "2.1")]
    assert ctx.gh.reacoes == [(5001, "+1")] and textos(ctx, n) == []

    tratar_comentario(ctx, comentario(n, "/rejeitar Pr_15", id_=5002))
    assert chamados == [(n, "versao", "2.1")]
    [texto] = textos(ctx, n)
    assert "/atualizar" in texto and "versão" in texto
    assert ctx.gh.reacoes == [(5001, "+1")]
    assert ctx.gh.prs[n]["body"] == corpo


# ---- atualização depois de mudanças em main ------------------------------------

def test_fusao_de_lote_adjacente_nao_gera_conflito(ctx, repo_git):
    a = sincronizar(ctx, None, "revisao/lote-001", "Revisão v2.0 · lote 1 de 2", Registo("revisao", [
        item_revisao("Pr_15_31_04_02", "Tijolos cerâmicos perfurados", "Tijolos cerâmicos furados")],
        lote=1, total_lotes=2))
    b = sincronizar(ctx, None, "revisao/lote-002", "Revisão v2.0 · lote 2 de 2", Registo("revisao", [
        item_revisao("Pr_15_31_04_03", "Tijolos cerâmicos maciços", "Tijolos cerâmicos maciços ")],
        lote=2, total_lotes=2))
    # as duas alterações estão em linhas consecutivas de Pr.csv
    linhas = git(ctx, "show", "origin/main:tabelas/Pr.csv").splitlines()
    i = next(k for k, l in enumerate(linhas) if l.startswith("Pr_15_31_04_02,"))
    assert linhas[i + 1].startswith("Pr_15_31_04_03,")

    fundir(ctx, "revisao/lote-001", a)
    ok, saida = sem_conflitos(ctx, "revisao/lote-002")
    assert not ok and "CONFLICT" in saida  # sem atualização, o admin teria um conflito

    atualizar_abertos(ctx)

    ok, saida = sem_conflitos(ctx, "revisao/lote-002")
    assert ok, saida
    sha = cabeca(ctx, "revisao/lote-002")
    assert git(ctx, "rev-parse", f"{sha}^").strip() == ctx.git.sha("origin/main")
    final = ctx.git.ler_dados(sha)
    assert final.termo("Pr_15_31_04_02").titulo_pt == "Tijolos cerâmicos perfurados"
    assert final.termo("Pr_15_31_04_03").titulo_pt == "Tijolos cerâmicos maciços"
    assert numstat(ctx, sha) == "1\t1\ttabelas/Pr.csv\n"
    assert ctx.gh.estados[sha][0] == "success"
    assert ctx.gh.prs[b]["state"] == "open" and textos(ctx, b) == []


def test_mesmo_codigo_aceite_noutra_sugestao_fica_desatualizado(ctx):
    tratar_issue(ctx, abrir(ctx, 12, corpo_titulo(titulo="Produtos cerâmicos")))
    [a] = [p["number"] for p in abertas(ctx)]
    b = sincronizar(ctx, None, LOTE, "Revisão v2.0 · lote 1 de 1", Registo("revisao", [
        item_revisao("Pr_15", "Cerâmica", "Produtos de cerâmica"),
        item_revisao("Pr_20", "Produtos de madeira e derivados", "Produtos de madeira")], lote=1, total_lotes=1))

    fundir(ctx, "sugestao/issue-12", a)  # a sugestão da comunidade para Pr_15 foi aceite primeiro
    atualizar_abertos(ctx)

    assert ctx.gh.prs[b]["state"] == "open"
    itens = itens_de(ctx, b)
    assert itens["Pr_15"].estado == "desatualizada" and "Produtos cerâmicos" in itens["Pr_15"].motivo
    assert itens["Pr_20"].estado == "proposta"
    sha = cabeca(ctx, LOTE)
    ramo, main = ctx.git.ler_dados(sha), ctx.git.ler_dados("origin/main")
    assert ramo.termo("Pr_15") == main.termo("Pr_15") and main.termo("Pr_15").titulo_pt == "Produtos cerâmicos"
    assert numstat(ctx, sha) == "1\t1\ttabelas/Pr.csv\n"
    [aviso] = textos(ctx, b)
    assert "Pr_15" in aviso and "desatualizad" in aviso and "/repor" in aviso

    # nova atualização: nada muda e o aviso não se repete
    atualizar_abertos(ctx)
    assert len(textos(ctx, b)) == 1 and cabeca(ctx, LOTE) == sha

    # o admin repõe a proposta: `de` passa a ser o título atual e volta ao ramo
    tratar_comentario(ctx, comentario(b, "/repor Pr_15"))
    item = itens_de(ctx, b)["Pr_15"]
    assert (item.estado, item.de, item.para) == ("proposta", "Produtos cerâmicos", "Cerâmica")
    assert ctx.git.ler_dados(cabeca(ctx, LOTE)).termo("Pr_15").titulo_pt == "Cerâmica"


def test_atualizar_abertos_reconstroi_e_encaminha(ctx, monkeypatch):
    versoes = []
    monkeypatch.setattr(bot, "regenerar_versao", lambda c, n, r: versoes.append((n, r.versao)))
    lote = sincronizar(ctx, None, LOTE, "Revisão v2.0 · lote 1 de 1", registo_lote())
    nova = {"prefixo": "PC", "nome": "Propriedades", "folha": "PC-Propriedades",
            "descricao": "Propriedades e características (teste)", "ordem": 9}
    estr = sincronizar(ctx, None, ESTRUTURAL, "Alteração estrutural · tabela PC",
                       Registo("estrutural", [], tabelas_novas=[nova]), estrutural=True)
    versao = ctx.gh.criar_pr("Versão 2.1", "versao/v2.1", corpo_pr(Registo("versao", [], versao="2.1")))
    forjado = corpo_pr(Registo("revisao", [item_revisao("Pr_20", "Forjado", "Produtos de madeira")]))
    ctx.gh.registar_pr(60, "Forjada", forjado, "revisao/lote-009", "maria", 33)
    sem_registo = ctx.gh.criar_pr("Outra", "outra", "Sem registo.")
    mudar_main(ctx, "SL_20_10", titulo_pt="Espaços de receção")
    ctx.gh.chamadas.clear()

    atualizar_abertos(ctx)

    main = ctx.git.sha("origin/main")
    for ramo in (LOTE, ESTRUTURAL):
        sha = cabeca(ctx, ramo)
        assert git(ctx, "rev-parse", f"{sha}^").strip() == main
        assert ctx.gh.estados[sha][0] == "success"
    assert ctx.git.ler_dados(cabeca(ctx, LOTE)).termo("SL_20_10").titulo_pt == "Espaços de receção"
    assert versoes == [(versao, "2.1")]
    assert {c[1][0] for c in chamadas(ctx, "editar_pr")} <= {lote, estr}
    assert "revisao/lote-009" not in ramos_remotos(ctx) and "outra" not in ramos_remotos(ctx)
    assert all(c[1][0] not in (60, sem_registo, versao) for c in escritas(ctx))


def test_atualizar_abertos_mantem_vermelha_pr_de_issue_invalida(ctx):
    tratar_issue(ctx, abrir(ctx, 12))
    [n] = list(ctx.gh.prs)
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(titulo="A aguardar tradução")))
    sha, corpo = cabeca(ctx, "sugestao/issue-12"), ctx.gh.prs[n]["body"]
    ctx.gh.estados[sha] = ("success", "alguém pôs verde")  # mesmo que o estado se perca, a atualização repõe-no
    mudar_main(ctx, "Pr_20", titulo_pt="Madeira")

    atualizar_abertos(ctx)

    assert cabeca(ctx, "sugestao/issue-12") == sha  # não foi reconstruída a partir do registo antigo
    estado, descricao = ctx.gh.estados[sha]
    assert estado == "failure" and "#12" in descricao and len(descricao) <= 140
    assert ctx.gh.prs[n]["body"] == corpo and ctx.gh.prs[n]["state"] == "open"

    # corrigida a issue, volta a ser sincronizada normalmente
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(titulo="Produtos em cerâmica")))
    novo = cabeca(ctx, "sugestao/issue-12")
    assert novo != sha and ctx.gh.estados[novo][0] == "success"
    assert git(ctx, "rev-parse", f"{novo}^").strip() == ctx.git.sha("origin/main")


def test_atualizar_abertos_continua_depois_de_uma_falha(ctx, monkeypatch):
    primeiro = sincronizar(ctx, None, LOTE, "Lote 1", Registo("revisao", [
        item_revisao("Pr_15", "Produtos cerâmicos", "Produtos de cerâmica")], lote=1, total_lotes=2))
    segundo = sincronizar(ctx, None, "revisao/lote-002", "Lote 2", Registo("revisao", [
        item_revisao("Pr_20", "Produtos de madeira e derivados", "Produtos de madeira")], lote=2, total_lotes=2))
    mudar_main(ctx, "SL_20", titulo_pt="Serviços públicos")
    original = bot.sincronizar

    def falha_no_primeiro(c, numero, *a, **k):
        if numero == primeiro:
            raise RuntimeError("falha simulada")
        return original(c, numero, *a, **k)

    monkeypatch.setattr(bot, "sincronizar", falha_no_primeiro)
    with pytest.raises(RuntimeError, match="falha simulada"):
        atualizar_abertos(ctx)
    sha = cabeca(ctx, "revisao/lote-002")
    assert git(ctx, "rev-parse", f"{sha}^").strip() == ctx.git.sha("origin/main")
    assert ctx.gh.prs[segundo]["state"] == "open"


# ---- PRs feitas à mão -----------------------------------------------------------

def test_pr_manual_valido_convertido(ctx, dados_mini):
    dados = dados_manuais(dados_mini)
    cabeca_clone = git(ctx, "rev-parse", "HEAD")
    evento = evento_pr(ctx, 50, ficheiros_de_dados(dados))
    tratar_pr_manual(ctx, evento)

    [nova] = abertas(ctx)
    m = nova["number"]
    assert nova["head"]["ref"] == "sugestao/pr-50" and pr_confiavel(nova)
    assert nova["title"] == "Sugestão (PR #50) · 2 alterações"
    assert rotulos_de(ctx, m) == ["sugestão", "sugestão:título", "sugestão:novo-código"]
    reg = ler_corpo_pr(nova["body"])
    assert (reg.tipo, reg.pr_origem, reg.issue) == ("manual", 50, None)
    assert [(i.tipo, i.codigo, i.de, i.para, i.titulo_en, i.origem, i.autor, i.autor_id, i.fonte, i.estado)
            for i in reg.itens] == [
        ("titulo", "Pr_15", "Produtos de cerâmica", "Produtos cerâmicos", None, None, "maria", 33, "#50", "proposta"),
        ("novo", "Pr_15_31_77", None, "Blocos de vidro", "Glass blocks", "secclass", "maria", 33, "#50", "proposta"),
    ]
    sha = cabeca(ctx, "sugestao/pr-50")
    assert ctx.git.ler_dados(sha).tabelas == dados.tabelas
    assert git(ctx, "rev-parse", f"{sha}^").strip() == ctx.git.sha("origin/main")
    assert ctx.gh.estados[sha][0] == "success"
    assert git(ctx, "log", "-1", "--format=%B", sha).strip() == (
        "Sugestão (PR #50) · 2 alterações\n\nCo-authored-by: maria <33+maria@users.noreply.github.com>")
    # a PR original recebe a ligação e é fechada
    [aviso] = textos(ctx, 50)
    assert f"#{m}" in aviso
    assert ctx.gh.prs[50]["state"] == "closed"
    ordem = [(c[0], c[1][0]) for c in ctx.gh.chamadas if c[0] in ("comentar", "fechar_pr") and c[1][0] == 50]
    assert ordem == [("comentar", 50), ("fechar_pr", 50)]
    # o conteúdo da PR só foi lido como objetos git: nada foi extraído para a árvore de trabalho
    assert ctx.git.sha("refs/secclass/pr-50") == evento["pull_request"]["head"]["sha"]
    assert git(ctx, "rev-parse", "HEAD") == cabeca_clone
    assert git(ctx, "status", "--porcelain") == ""


def test_pr_manual_reaberto_reutiliza_a_sugestao(ctx, dados_mini):
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(dados_manuais(dados_mini))))
    [m] = [p["number"] for p in abertas(ctx)]

    # o contribuidor muda a proposta e reabre a PR
    so_pr20 = troca(dados_mini, "Pr_20", titulo_pt="Produtos de madeira e derivados")
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(so_pr20), acao="reopened"))

    assert len(chamadas(ctx, "criar_pr")) == 1
    assert [p["number"] for p in abertas(ctx)] == [m]
    assert ctx.gh.prs[m]["title"] == "Sugestão (PR #50) · 1 alteração"
    [item] = ler_corpo_pr(ctx.gh.prs[m]["body"]).itens
    assert (item.codigo, item.de, item.para) == ("Pr_20", "Produtos de madeira", "Produtos de madeira e derivados")
    assert numstat(ctx, cabeca(ctx, "sugestao/pr-50")) == "1\t1\ttabelas/Pr.csv\n"
    assert ctx.gh.prs[50]["state"] == "closed"


def test_pr_manual_com_outros_ficheiros_comenta(ctx, dados_mini):
    ficheiros = ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos"))
    ficheiros[".github/workflows/bot.yml"] = "on: push\n"
    ficheiros["scripts/secclass/bot.py"] = "print('olá')\n"
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros))

    [texto] = textos(ctx, 50)
    assert texto.startswith(OUTROS_FICHEIROS)
    assert ".github/workflows/bot.yml" in texto and "scripts/secclass/bot.py" in texto
    assert ctx.gh.prs[50]["state"] == "open"
    assert chamadas(ctx, "criar_pr") == [] and ctx.gh.estados == {}
    assert "sugestao/pr-50" not in ramos_remotos(ctx)


def test_pr_manual_que_altera_tabelas_yml_comenta(ctx, dados_mini):
    d = copy.deepcopy(dados_mini)
    d.metadados[0] = dataclasses.replace(d.metadados[0], descricao="Outra descrição")
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(d)))

    [texto] = textos(ctx, 50)
    assert texto.startswith(OUTROS_FICHEIROS) and "tabelas/tabelas.yml" in texto
    assert chamadas(ctx, "criar_pr") == []


def test_pr_manual_invalido_fica_aberto_com_explicacao(ctx, dados_mini):
    mau = troca(dados_mini, "Pr_15", titulo_pt="A aguardar tradução", titulo_en="Ceramics")
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(mau)))

    [texto] = textos(ctx, 50)
    assert "[placeholder]" in texto and "[campo-bloqueado]" in texto and "titulo_en" in texto
    assert "Pr_15" in texto
    assert ctx.gh.prs[50]["state"] == "open"
    assert chamadas(ctx, "criar_pr") == [] and chamadas(ctx, "fechar_pr") == []
    assert "sugestao/pr-50" not in ramos_remotos(ctx)


def test_pr_manual_com_csv_malformado_comenta_sem_rebentar(ctx, dados_mini):
    ficheiros = ficheiros_de_dados(dados_mini)
    ficheiros["tabelas/Pr.csv"] = ficheiros["tabelas/Pr.csv"].replace(",4,", ",quatro,", 1)
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros))

    [texto] = textos(ctx, 50)
    assert "[csv-invalido]" in texto and "tabelas/Pr.csv" in texto
    assert ctx.gh.prs[50]["state"] == "open" and chamadas(ctx, "criar_pr") == []


def test_pr_manual_com_csv_nao_utf8_comenta_sem_rebentar(ctx, dados_mini):
    # o caso mais provável: um CSV gravado pelo Excel em Windows-1252
    ficheiros = ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos"))
    ficheiros["tabelas/Pr.csv"] = ficheiros["tabelas/Pr.csv"].encode("cp1252")
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros))

    [texto] = textos(ctx, 50)
    assert "[csv-invalido]" in texto and "tabelas/Pr.csv" in texto and "UTF-8" in texto
    assert ctx.gh.prs[50]["state"] == "open"
    assert chamadas(ctx, "criar_pr") == [] and chamadas(ctx, "fechar_pr") == []
    assert "sugestao/pr-50" not in ramos_remotos(ctx)


def _pr_ignorada(ctx, **mudar):
    pr = ctx.gh.registar_pr(50, "Corrige", "", mudar.pop("ramo", "patch-1"), mudar.pop("autor", "maria"), 33,
                            repo_cabeca=mudar.pop("repo", "maria/secclass"), base=mudar.pop("base", "main"))
    return {"action": mudar.pop("acao", "opened"), "number": 50, "pull_request": copy.deepcopy(pr)}


@pytest.mark.parametrize("mudar", [
    {"autor": "github-actions[bot]"},
    {"ramo": "sugestao/issue-12", "repo": "dono/secclass"},
    {"ramo": "revisao/lote-001", "repo": "dono/secclass"},
    {"ramo": "versao/v2.1", "repo": "dono/secclass"},
    {"autor": "joana"},
    {"autor": "rui", "ramo": "corrige-pr", "repo": "dono/secclass"},
    {"acao": "closed"},
    {"acao": "labeled"},
    {"base": "outro"},
], ids=["autor-bot", "ramo-sugestao", "ramo-revisao", "ramo-versao", "admin", "admin-write", "fechada", "rotulada",
        "outra-base"])
def test_prs_manuais_ignoradas(ctx, mudar):
    tratar_pr_manual(ctx, _pr_ignorada(ctx, **mudar))

    assert escritas(ctx) == []
    assert git(ctx, "for-each-ref", "refs/secclass") == ""
    assert ctx.gh.prs[50]["state"] == "open"


def test_fork_com_ramo_sugestao_e_tratado_como_pr_manual(ctx, dados_mini):
    ctx.gh.registar_issue(12, "Sugestão", corpo_titulo(), TIT, "ana", 7)
    forjado = corpo_pr(Registo("comunidade", [Item("titulo", "Pr_20", "Forjado", de="Produtos de madeira")],
                               issue=12))
    evento = evento_pr(ctx, 50, ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos")),
                       ramo="sugestao/issue-12", repo="maria/secclass", corpo=forjado)
    fork = ctx.gh.prs[50]
    assert not pr_confiavel(fork) and registo_confiavel(fork) is None
    assert pr_aberta(ctx, "sugestao/issue-12") is None

    tratar_pr_manual(ctx, evento)

    # convertida a partir do diff (Pr_15), nunca a partir do registo forjado (Pr_20)
    [nova] = abertas(ctx)
    assert nova["head"]["ref"] == "sugestao/pr-50"
    [item] = ler_corpo_pr(nova["body"]).itens
    assert (item.codigo, item.para, item.autor) == ("Pr_15", "Produtos cerâmicos", "maria")
    assert pr_aberta(ctx, "sugestao/issue-12") is None
    # comandos e fecho na PR do fork não têm efeito
    ctx.gh.chamadas.clear()
    tratar_comentario(ctx, comentario(50, "/rejeitar Pr_20"))
    tratar_pr_fechado(ctx, {"action": "closed", "pull_request": {**copy.deepcopy(fork), "merged": True}})
    assert escritas(ctx) == []
    assert ctx.gh.issues[12]["state"] == "open"


# ---- reconciliação ------------------------------------------------------------------

def test_reconciliar_abre_pr_para_issue_sem_pr(ctx, monkeypatch):
    ganchos = []
    monkeypatch.setattr(bot, "lancar_se_necessario", lambda c: ganchos.append("lancar"))
    monkeypatch.setattr(bot, "encher_fila", lambda c, *a, **k: ganchos.append("fila"))
    ctx.gh.registar_issue(12, "Sugestão", corpo_titulo(), TIT, "ana", 7)  # o evento `opened` perdeu-se
    ctx.gh.registar_issue(13, "Inválida", corpo_titulo(codigo="Pr_15_99"), TIT + ["sugestão-inválida"], "rui", 9)
    ctx.gh.registar_issue(14, "Dúvida", corpo_titulo(codigo="Pr_20"), ["dúvida"], "eva", 4)

    reconciliar(ctx)

    [pr] = abertas(ctx)
    n = pr["number"]
    assert pr["head"]["ref"] == "sugestao/issue-12" and ler_corpo_pr(pr["body"]).issue == 12
    assert rotulos_de(ctx, n) == TIT
    [aviso] = textos(ctx, 12)
    assert f"#{n}" in aviso
    assert textos(ctx, 13) == [] and textos(ctx, 14) == []
    assert ganchos == ["lancar", "fila"]

    # uma segunda passagem não escreve nada: nem PRs, nem comentários, nem force-push
    sha = cabeca(ctx, "sugestao/issue-12")
    ctx.gh.chamadas.clear()
    reconciliar(ctx)
    assert escritas(ctx) == []
    assert cabeca(ctx, "sugestao/issue-12") == sha


def test_reconciliar_fecha_issues_cujas_prs_foram_fechadas(ctx):
    tratar_issue(ctx, abrir(ctx, 12))
    tratar_issue(ctx, abrir(ctx, 13, corpo_titulo(codigo="Pr_20", titulo="Madeira"), autor="rui", autor_id=9))
    por_issue = {ler_corpo_pr(p["body"]).issue: p["number"] for p in abertas(ctx)}
    fundir(ctx, "sugestao/issue-12")
    # os eventos `closed` perderam-se; a listagem de PRs tem `merged_at`, mas não `merged`
    del ctx.gh.prs[por_issue[12]]["merged"]
    ctx.gh.prs[por_issue[12]].update(state="closed", merged_at="2026-12-07T12:00:00Z")
    del ctx.gh.prs[por_issue[13]]["merged"]
    ctx.gh.prs[por_issue[13]].update(state="closed")

    reconciliar(ctx)

    assert (ctx.gh.issues[12]["state"], ctx.gh.issues[12]["state_reason"]) == ("closed", "completed")
    assert textos(ctx, 12)[-1] == OBRIGADO
    assert (ctx.gh.issues[13]["state"], ctx.gh.issues[13]["state_reason"]) == ("closed", "not_planned")
    assert len(chamadas(ctx, "criar_pr")) == 2  # nenhuma PR nova


# ---- correções herdadas da Tarefa 10 ----------------------------------------------

def test_criacao_interrompida_repara_se_na_execucao_seguinte(ctx, monkeypatch):
    original = ctx.gh.rotular

    def rotular_falha_nas_prs(n, rotulos):
        if n in ctx.gh.prs:
            raise RuntimeError("GitHub indisponível")
        original(n, rotulos)

    monkeypatch.setattr(ctx.gh, "rotular", rotular_falha_nas_prs)
    with pytest.raises(RuntimeError):
        tratar_issue(ctx, abrir(ctx, 12))
    [n] = list(ctx.gh.prs)
    assert rotulos_de(ctx, n) == [] and textos(ctx, 12) == []

    monkeypatch.setattr(ctx.gh, "rotular", original)
    reconciliar(ctx)  # a PR já existe: a reconciliação só a atualiza
    assert rotulos_de(ctx, n) == TIT
    [aviso] = textos(ctx, 12)
    assert f"#{n}" in aviso

    reconciliar(ctx)
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(titulo="Produtos em cerâmica")))
    assert len(textos(ctx, 12)) == 1 and len(chamadas(ctx, "criar_pr")) == 1


def test_aviso_na_issue_repara_se_se_o_comentario_falhou(ctx, monkeypatch):
    original = ctx.gh.comentar

    def comentar_falha_na_issue(n, texto):
        if n == 12:
            raise RuntimeError("GitHub indisponível")
        original(n, texto)

    monkeypatch.setattr(ctx.gh, "comentar", comentar_falha_na_issue)
    with pytest.raises(RuntimeError):
        tratar_issue(ctx, abrir(ctx, 12))
    monkeypatch.setattr(ctx.gh, "comentar", original)
    [n] = list(ctx.gh.prs)

    tratar_issue(ctx, editar(ctx, 12, corpo_titulo()))
    [aviso] = textos(ctx, 12)
    assert f"#{n}" in aviso
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo()))
    assert len(textos(ctx, 12)) == 1


def test_issue_invalida_comenta_na_pr_uma_vez_por_conjunto_de_problemas(ctx):
    tratar_issue(ctx, abrir(ctx, 12))
    [n] = list(ctx.gh.prs)

    def avisos():
        return [t for t in textos(ctx, n) if "deixou de ser válida" in t]

    placeholder = corpo_titulo(titulo="A aguardar tradução")
    tratar_issue(ctx, editar(ctx, 12, placeholder))
    tratar_issue(ctx, editar(ctx, 12, placeholder + "\n"))
    assert len(avisos()) == 1
    assert ctx.gh.estados[cabeca(ctx, "sugestao/issue-12")][0] == "failure"

    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(codigo="Pr_15_99")))  # outro problema
    assert len(avisos()) == 2 and "Pr_15_99" in avisos()[-1]

    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(titulo="Produtos em cerâmica")))  # corrigida
    assert ctx.gh.estados[cabeca(ctx, "sugestao/issue-12")][0] == "success"
    tratar_issue(ctx, editar(ctx, 12, placeholder))  # o mesmo problema de antes volta: é um aviso novo
    assert len(avisos()) == 3


def test_ligar_mesmo_codigo_ignora_propostas_retiradas(ctx):
    reg = registo_lote()
    reg.itens[0].estado, reg.itens[0].motivo = "rejeitada", "Não."  # Pr_15
    reg.itens[1].estado = "desatualizada"  # Pr_20
    lote = sincronizar(ctx, None, LOTE, "Revisão v2.0 · lote 1 de 1", reg)

    tratar_issue(ctx, abrir(ctx, 12, corpo_titulo(codigo="Pr_15")))
    tratar_issue(ctx, abrir(ctx, 13, corpo_titulo(codigo="Pr_20", titulo="Madeira")))
    assert textos(ctx, lote) == []

    tratar_issue(ctx, abrir(ctx, 14, corpo_titulo(codigo="SL_20", titulo="Serviços públicos")))
    [em_lote] = textos(ctx, lote)
    assert "SL_20" in em_lote


def test_comando_numa_pr_com_corpo_crlf(ctx, pr_lote_com_3_itens):
    """O corpo editado no site (gravado com `\\r\\n`) não deixa a PR sem registo: o comando corre e o corpo é reparado."""
    n = pr_lote_com_3_itens
    ctx.gh.prs[n]["body"] = ctx.gh.prs[n]["body"].replace("\n", "\r\n")

    tratar_comentario(ctx, comentario(n, "/rejeitar SL_20"))

    assert itens_de(ctx, n)["SL_20"].estado == "rejeitada"
    assert ctx.gh.reacoes == [(5001, "+1")]
    assert "\r" not in ctx.gh.prs[n]["body"]
    assert numstat(ctx, f"origin/{LOTE}") == "2\t2\ttabelas/Pr.csv\n"


# ---- uma edição da issue ou uma PR feita à mão reaberta não desfaz as decisões do administrador (I1) ------------

def corpo_just(codigo="Pr_15", titulo="Produtos cerâmicos", just="Termo mais usado."):
    return f"### Código\n\n{codigo}\n\n### Novo título em português\n\n{titulo}\n\n### Justificação\n\n{just}\n"


def substituidas(ctx, n):
    return [t for t in textos(ctx, n) if "decisões anteriores" in t]


@pytest.fixture
def issue_alterada(ctx):
    """A issue 12 com a PR do bot, em que a joana fez `/alterar Pr_15 = Produtos de cerâmica e de grés`."""
    tratar_issue(ctx, abrir(ctx, 12, corpo_just()))
    [n] = list(ctx.gh.prs)
    tratar_comentario(ctx, comentario(n, "/alterar Pr_15 = Produtos de cerâmica e de grés"))
    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.estado, item.para, item.para_original) == ("alterada", "Produtos de cerâmica e de grés",
                                                           "Produtos cerâmicos")
    return n


def test_editar_so_a_justificacao_mantem_a_alteracao(ctx, issue_alterada):
    n = issue_alterada
    tratar_issue(ctx, editar(ctx, 12, corpo_just(just="É o termo usado nas normas portuguesas.")))

    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.estado, item.para, item.decidido_por, item.para_original) == \
        ("alterada", "Produtos de cerâmica e de grés", "joana", "Produtos cerâmicos")
    assert item.racional == "É o termo usado nas normas portuguesas."
    sha = cabeca(ctx, "sugestao/issue-12")
    assert ctx.git.ler_dados(sha).termo("Pr_15").titulo_pt == "Produtos de cerâmica e de grés"
    assert ctx.gh.estados[sha][0] == "success"
    assert substituidas(ctx, n) == []


def test_editar_so_o_titulo_da_issue_mantem_a_alteracao(ctx, issue_alterada):
    n = issue_alterada
    antes, sha = ctx.gh.prs[n]["body"], cabeca(ctx, "sugestao/issue-12")
    ctx.gh.issues[12]["title"] = "Cerâmica: título mais curto"
    tratar_issue(ctx, {"action": "edited", "issue": copy.deepcopy(ctx.gh.issues[12])})

    assert ctx.gh.prs[n]["body"] == antes
    assert cabeca(ctx, "sugestao/issue-12") == sha  # nem um force-push
    assert ler_corpo_pr(ctx.gh.prs[n]["body"]).itens[0].estado == "alterada"
    assert substituidas(ctx, n) == []


@pytest.mark.parametrize("corpo, codigo, para", [
    (corpo_just(titulo="Cerâmicas"), "Pr_15", "Cerâmicas"),
    (corpo_just(codigo="Pr_20", titulo="Produtos de madeira e derivados"), "Pr_20", "Produtos de madeira e derivados"),
], ids=["outro-titulo", "outro-codigo"])
def test_editar_com_outra_proposta_substitui_a_decisao_e_comenta(ctx, issue_alterada, corpo, codigo, para):
    n = issue_alterada
    tratar_issue(ctx, editar(ctx, 12, corpo))

    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.codigo, item.para, item.estado, item.decidido_por, item.para_original) == \
        (codigo, para, "proposta", "", None)
    assert ctx.git.ler_dados(cabeca(ctx, "sugestao/issue-12")).termo(codigo).titulo_pt == para
    [aviso] = substituidas(ctx, n)
    assert "#12" in aviso and "Pr_15: alterada por joana para «Produtos de cerâmica e de grés»" in aviso
    # a mesma edição repetida (ou a reconciliação) não volta a avisar
    tratar_issue(ctx, editar(ctx, 12, corpo))
    assert len(substituidas(ctx, n)) == 1


def test_registo_antigo_sem_proposta_original(ctx):
    """Um registo de antes da correção (sem `para_original`) continua a funcionar: uma proposta sem decisão mantém-se;
    uma `alterada` sem a proposta original não se pode comparar, por isso é substituída, com aviso."""
    tratar_issue(ctx, abrir(ctx, 12, corpo_just()))
    [n] = list(ctx.gh.prs)
    assert '"para_original"' not in ctx.gh.prs[n]["body"]
    tratar_issue(ctx, editar(ctx, 12, corpo_just(just="Outra justificação.")))
    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.estado, item.racional) == ("proposta", "Outra justificação.")

    reg = ler_corpo_pr(ctx.gh.prs[n]["body"])
    reg.itens[0].para, reg.itens[0].estado, reg.itens[0].decidido_por = "Do administrador", "alterada", "joana"
    ctx.gh.prs[n]["body"] = corpo_pr(reg)  # como o bot antigo o gravava: sem `para_original`
    tratar_issue(ctx, editar(ctx, 12, corpo_just(just="Mais uma.")))
    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.estado, item.para) == ("proposta", "Produtos cerâmicos")
    [aviso] = substituidas(ctx, n)
    assert "Pr_15: alterada por joana para «Do administrador»" in aviso


def test_pr_manual_reaberta_mantem_as_decisoes(ctx, dados_mini):
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(dados_manuais(dados_mini))))
    [m] = [p["number"] for p in abertas(ctx)]
    tratar_comentario(ctx, comentario(m, "/alterar Pr_15 = Produtos de grés\n/rejeitar Pr_15_31_77 — não"))

    # reaberta com o mesmo diff: as duas decisões ficam
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(dados_manuais(dados_mini)), acao="reopened"))
    itens = itens_de(ctx, m)
    assert (itens["Pr_15"].estado, itens["Pr_15"].para) == ("alterada", "Produtos de grés")
    assert (itens["Pr_15_31_77"].estado, itens["Pr_15_31_77"].motivo) == ("rejeitada", "não")
    assert substituidas(ctx, m) == []
    assert ctx.git.ler_dados(cabeca(ctx, "sugestao/pr-50")).termo("Pr_15").titulo_pt == "Produtos de grés"

    # reaberta com outro título para Pr_15: só essa decisão é substituída, com aviso
    outro = troca(dados_manuais(dados_mini), "Pr_15", titulo_pt="Cerâmicas")
    tratar_pr_manual(ctx, evento_pr(ctx, 50, ficheiros_de_dados(outro), acao="reopened"))
    itens = itens_de(ctx, m)
    assert (itens["Pr_15"].estado, itens["Pr_15"].para, itens["Pr_15"].decidido_por) == ("proposta", "Cerâmicas", "")
    assert itens["Pr_15_31_77"].estado == "rejeitada"
    [aviso] = substituidas(ctx, m)
    assert "#50" in aviso and "Pr_15: alterada por joana para «Produtos de grés»" in aviso
    assert "Pr_15_31_77" not in aviso


# ---- a reconciliação relê as issues com PR aberta (edições cujo evento se perdeu) -------------------------------

def test_reconciliar_rele_uma_issue_editada_sem_evento(ctx):
    tratar_issue(ctx, abrir(ctx, 12))
    [n] = list(ctx.gh.prs)
    ctx.gh.issues[12]["body"] = corpo_titulo(titulo="Produtos em cerâmica")  # o evento `edited` perdeu-se

    reconciliar(ctx)

    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.para, item.estado) == ("Produtos em cerâmica", "proposta")
    sha = cabeca(ctx, "sugestao/issue-12")
    assert ctx.git.ler_dados(sha).termo("Pr_15").titulo_pt == "Produtos em cerâmica"
    assert ctx.gh.estados[sha][0] == "success"
    assert len(chamadas(ctx, "criar_pr")) == 1

    ctx.gh.chamadas.clear()  # nada mudou: a passagem seguinte não escreve nada
    reconciliar(ctx)
    assert escritas(ctx) == []
    assert cabeca(ctx, "sugestao/issue-12") == sha


def test_reconciliar_mantem_a_alteracao_do_administrador(ctx):
    tratar_issue(ctx, abrir(ctx, 12, corpo_just()))
    [n] = list(ctx.gh.prs)
    tratar_comentario(ctx, comentario(n, "/alterar Pr_15 = Produtos de cerâmica e de grés"))
    sha = cabeca(ctx, "sugestao/issue-12")
    ctx.gh.issues[12]["body"] = corpo_just(just="Outra justificação.")  # sem evento

    reconciliar(ctx)

    [item] = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens
    assert (item.estado, item.para, item.decidido_por, item.racional) == \
        ("alterada", "Produtos de cerâmica e de grés", "joana", "Outra justificação.")
    assert cabeca(ctx, "sugestao/issue-12") == sha  # o ramo não muda: o racional não está nos dados
    assert substituidas(ctx, n) == []


def test_reconciliar_issue_que_ficou_invalida_sem_evento_avisa_uma_vez(ctx):
    tratar_issue(ctx, abrir(ctx, 12))
    [n] = list(ctx.gh.prs)
    ctx.gh.issues[12]["body"] = corpo_titulo(titulo="A aguardar tradução")  # sem evento

    reconciliar(ctx)
    assert "sugestão-inválida" in rotulos_de(ctx, 12)
    assert ctx.gh.estados[cabeca(ctx, "sugestao/issue-12")][0] == "failure"
    avisos_issue, avisos_pr = len(textos(ctx, 12)), len(textos(ctx, n))

    reconciliar(ctx)  # já marcada como inválida: a reconciliação não volta a comentar
    assert (len(textos(ctx, 12)), len(textos(ctx, n))) == (avisos_issue, avisos_pr)
    assert ctx.gh.estados[cabeca(ctx, "sugestao/issue-12")][0] == "failure"
