"""Bot: sugestões da comunidade (issue → PR do bot) e fecho das issues."""
import copy
import subprocess

import pytest
from ajudas import troca

import secclass.bot as bot
from secclass.bot import (e_admin, lancar_se_necessario, mensagem_commit,
                          sincronizar, tratar_issue, tratar_pr_fechado)
from secclass.dados import ficheiros_de_dados
from secclass.registo import Item, Registo, corpo_pr, ler_corpo_pr

TIT = ["sugestão", "sugestão:título"]
NOVO = ["sugestão", "sugestão:novo-código"]
RAMO = "sugestao/issue-12"
TODAS = "Todas as propostas desta sugestão foram rejeitadas ou ficaram desatualizadas."
OBRIGADO = "Obrigado! A sugestão foi aceite e entrará na próxima versão."


def corpo_titulo(codigo="Pr_15", titulo="Produtos cerâmicos", just="Termo mais usado."):
    return f"### Código\n\n{codigo}\n\n### Novo título em português\n\n{titulo}\n\n### Justificação\n\n{just}\n"


def corpo_novo(codigo="Pr_15_31_77", pt="Blocos de vidro", en="Glass blocks", origem="Termo nacional SECClasS"):
    return (f"### Código\n\n{codigo}\n\n### Título em português\n\n{pt}\n\n### Título em inglês\n\n{en}\n\n"
            f"### Origem\n\n{origem}\n\n### Justificação\n\n_No response_\n")


# ---- eventos com a forma dos payloads do GitHub ----------------------------

def abrir(ctx, n=12, corpo=None, rotulos=TIT, autor="ana", autor_id=7):
    issue = ctx.gh.registar_issue(n, f"Sugestão {n}", corpo or corpo_titulo(), rotulos, autor, autor_id)
    return {"action": "opened", "issue": copy.deepcopy(issue)}


def editar(ctx, n, corpo):
    ctx.gh.issues[n]["body"] = corpo
    return {"action": "edited", "issue": copy.deepcopy(ctx.gh.issues[n])}


def fechar(ctx, numero_pr, fundida):
    pr = ctx.gh.prs[numero_pr]
    pr.update(state="closed", merged=fundida)
    return {"action": "closed", "pull_request": copy.deepcopy(pr)}


# ---- inspeção ---------------------------------------------------------------

def git(ctx, *args):
    return subprocess.run(["git", "-C", str(ctx.git.raiz), *args],
                          check=True, capture_output=True, text=True).stdout


def abertas(ctx):
    return [p for p in ctx.gh.prs.values() if p["state"] == "open"]


def textos(ctx, n):
    return [c["texto"] for c in ctx.gh.comentarios if c["numero"] == n]


def rotulos_de(ctx, n):
    return [r["name"] for r in ctx.gh._item(n)["labels"]]


def chamadas(ctx, nome):
    return [c for c in ctx.gh.chamadas if c[0] == nome]


def ramos_remotos(ctx):
    return git(ctx, "ls-remote", "--heads", "origin")


def cabeca(ctx, ramo=RAMO):
    ctx.git.buscar()
    return ctx.git.sha(f"origin/{ramo}")


@pytest.fixture
def evento_issue(ctx):
    return abrir(ctx)


@pytest.fixture
def evento_issue_invalida(ctx):
    return abrir(ctx, corpo=corpo_titulo(codigo="pr 15 99"))


@pytest.fixture
def evento_issue_editada(evento_issue):
    issue = copy.deepcopy(evento_issue["issue"])
    issue["body"] = corpo_titulo(codigo="Pr_20", titulo="Produtos de madeira e derivados")
    return {"action": "edited", "issue": issue}


# ---- issues -----------------------------------------------------------------

def test_issue_valida_abre_pr_com_diff_de_uma_linha(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)

    [pr] = abertas(ctx)
    n = pr["number"]
    assert pr["head"]["ref"] == RAMO and pr["base"]["ref"] == "main"
    assert pr["title"] == "Sugestão #12 · Pr_15 · novo título PT"
    assert rotulos_de(ctx, n) == ["sugestão", "sugestão:título"]
    assert "Resolve #12" in pr["body"]
    reg = ler_corpo_pr(pr["body"])
    assert reg.tipo == "comunidade" and reg.issue == 12
    [item] = reg.itens
    assert (item.tipo, item.codigo, item.de, item.para) == ("titulo", "Pr_15", "Produtos de cerâmica", "Produtos cerâmicos")
    assert (item.autor, item.autor_id, item.fonte, item.estado) == ("ana", 7, "#12", "proposta")

    sha = cabeca(ctx)
    assert git(ctx, "rev-parse", f"{sha}^").strip() == ctx.git.sha("origin/main")
    assert ctx.gh.estados == {sha: ("success", ctx.gh.estados[sha][1])}
    # uma única linha alterada, só em tabelas/Pr.csv
    assert git(ctx, "diff", "--numstat", f"origin/main..origin/{RAMO}") == "1\t1\ttabelas/Pr.csv\n"
    linhas = [l for l in git(ctx, "diff", "--unified=0", f"origin/main..origin/{RAMO}").splitlines()
              if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    assert len(linhas) == 2
    assert linhas[0].startswith("-Pr_15,Produtos de cerâmica,") and linhas[1].startswith("+Pr_15,Produtos cerâmicos,")
    # crédito ao autor, sem outros trailers
    assert git(ctx, "log", "-1", "--format=%B", sha).strip() == (
        "Sugestão #12 · Pr_15 · novo título PT\n\nCo-authored-by: ana <7+ana@users.noreply.github.com>")
    # a issue recebe a ligação para a PR; nenhum erro comentado na PR
    [aviso] = textos(ctx, 12)
    assert f"#{n}" in aviso and "pull request" in aviso
    assert textos(ctx, n) == []
    assert "sugestão-inválida" not in rotulos_de(ctx, 12)


def test_issue_novo_codigo_abre_pr(ctx):
    tratar_issue(ctx, abrir(ctx, 12, corpo_novo(), NOVO, autor="rui", autor_id=9))

    [pr] = abertas(ctx)
    assert pr["title"] == "Sugestão #12 · Pr_15_31_77 · novo código"
    assert rotulos_de(ctx, pr["number"]) == ["sugestão", "sugestão:novo-código"]
    sha = cabeca(ctx)
    assert ctx.gh.estados[sha][0] == "success"
    assert git(ctx, "diff", "--numstat", f"origin/main..origin/{RAMO}") == "1\t0\ttabelas/Pr.csv\n"
    t = ctx.git.ler_dados(sha).termo("Pr_15_31_77")
    assert (t.titulo_pt, t.titulo_en, t.nivel, t.origem, t.adicionado) == \
        ("Blocos de vidro", "Glass blocks", 4, "secclass", "")
    assert "Co-authored-by: rui <9+rui@users.noreply.github.com>" in git(ctx, "log", "-1", "--format=%B", sha)


def test_issue_invalida_comenta_e_rotula(ctx, evento_issue_invalida):
    tratar_issue(ctx, evento_issue_invalida)

    assert ctx.gh.prs == {}
    assert "sugestão-inválida" in rotulos_de(ctx, 12)
    [texto] = textos(ctx, 12)
    assert "Pr_15_99" in texto and "não existe" in texto
    assert "corrigir" in texto and "Edite" in texto
    assert ctx.gh.estados == {}
    assert RAMO not in ramos_remotos(ctx)


def test_issue_editada_atualiza_o_mesmo_pr(ctx, evento_issue, evento_issue_editada):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    tratar_issue(ctx, evento_issue_editada)

    assert list(ctx.gh.prs) == [n] and ctx.gh.prs[n]["state"] == "open"
    assert len(chamadas(ctx, "criar_pr")) == 1
    pr = ctx.gh.prs[n]
    assert pr["title"] == "Sugestão #12 · Pr_20 · novo título PT"
    [item] = ler_corpo_pr(pr["body"]).itens
    assert (item.codigo, item.de, item.para) == ("Pr_20", "Produtos de madeira", "Produtos de madeira e derivados")
    # o ramo é reconstruído a partir de main: a alteração antiga (Pr_15) desaparece
    sha = cabeca(ctx)
    ramo, main = ctx.git.ler_dados(sha), ctx.git.ler_dados("origin/main")
    assert ramo.termo("Pr_20").titulo_pt == "Produtos de madeira e derivados"
    assert ramo.termo("Pr_15") == main.termo("Pr_15")
    assert git(ctx, "diff", "--numstat", f"origin/main..{sha}") == "1\t1\ttabelas/Pr.csv\n"
    assert ctx.gh.estados[sha][0] == "success"
    assert len(textos(ctx, 12)) == 1  # a ligação para a PR só é comentada da primeira vez


def test_issue_editada_para_invalida_marca_falha(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(titulo="A aguardar tradução")))

    assert list(ctx.gh.prs) == [n] and ctx.gh.prs[n]["state"] == "open"
    assert "sugestão-inválida" in rotulos_de(ctx, 12)
    na_issue, na_pr = textos(ctx, 12)[-1], textos(ctx, n)[-1]
    assert "provisório" in na_issue
    assert "provisório" in na_pr and "#12" in na_pr
    sha = cabeca(ctx)
    estado, descricao = ctx.gh.estados[sha]
    assert estado == "failure" and "provisório" in descricao and len(descricao) <= 140

    # corrigida → mesma PR, rótulo retirado, de novo verde
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(titulo="Produtos em cerâmica")))
    assert list(ctx.gh.prs) == [n] and ctx.gh.prs[n]["state"] == "open"
    assert "sugestão-inválida" not in rotulos_de(ctx, 12)
    assert ler_corpo_pr(ctx.gh.prs[n]["body"]).itens[0].para == "Produtos em cerâmica"
    novo = cabeca(ctx)
    assert novo != sha and ctx.gh.estados[novo][0] == "success"


def test_descricao_do_estado_tem_no_maximo_140(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    tratar_issue(ctx, editar(ctx, 12, corpo_titulo(codigo="Pr_" + "_".join(["15"] * 60))))

    estado, descricao = ctx.gh.estados[cabeca(ctx)]
    assert estado == "failure" and len(descricao) == 140 and descricao.endswith("…")


def test_issue_valida_sem_diferencas_comenta(ctx, evento_issue, monkeypatch):
    monkeypatch.setattr(ctx.git, "escrever_ramo", lambda *a, **k: None)
    tratar_issue(ctx, evento_issue)

    assert ctx.gh.prs == {}
    [texto] = textos(ctx, 12)
    assert "não altera nada" in texto
    assert ctx.gh.issues[12]["state"] == "open"


@pytest.mark.parametrize("mudar", [
    lambda e: e["issue"].update(state="closed"),
    lambda e: e["issue"].update(labels=[{"name": "sugestão:título"}]),
    lambda e: e.update(action="labeled"),
], ids=["fechada", "sem-rotulo-sugestao", "outra-acao"])
def test_eventos_de_issue_ignorados(ctx, evento_issue, mudar):
    mudar(evento_issue)
    tratar_issue(ctx, evento_issue)

    assert ctx.gh.chamadas == []
    assert RAMO not in ramos_remotos(ctx)


def test_duas_sugestoes_mesmo_codigo_ligadas(ctx):
    tratar_issue(ctx, abrir(ctx, 12, corpo_titulo(titulo="Produtos cerâmicos")))
    tratar_issue(ctx, abrir(ctx, 20, corpo_titulo(titulo="Cerâmica"), autor="rui", autor_id=9))
    tratar_issue(ctx, abrir(ctx, 30, corpo_titulo(codigo="Pr_20", titulo="Madeira")))

    por_issue = {ler_corpo_pr(p["body"]).issue: p["number"] for p in abertas(ctx)}
    a, b, c = por_issue[12], por_issue[20], por_issue[30]
    [em_a] = textos(ctx, a)
    [em_b] = textos(ctx, b)
    assert f"#{b}" in em_a and "Pr_15" in em_a
    assert f"#{a}" in em_b and "Pr_15" in em_b
    assert textos(ctx, c) == []


# ---- PRs fechadas -----------------------------------------------------------

def test_pr_fundido_fecha_issue_concluida(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    tratar_pr_fechado(ctx, fechar(ctx, n, fundida=True))

    assert (ctx.gh.issues[12]["state"], ctx.gh.issues[12]["state_reason"]) == ("closed", "completed")
    assert textos(ctx, 12)[-1] == OBRIGADO


def test_pr_fechado_fecha_issue_nao_planeada(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    reg = ler_corpo_pr(ctx.gh.prs[n]["body"])
    reg.itens[0].estado, reg.itens[0].motivo = "rejeitada", "Primeiro motivo."
    reg.itens.append(Item("titulo", "Pr_20", "Madeira", de="Produtos de madeira", estado="rejeitada",
                          motivo="Já existe um termo equivalente.", decidido_por="joana"))
    ctx.gh.prs[n]["body"] = corpo_pr(reg)
    tratar_pr_fechado(ctx, fechar(ctx, n, fundida=False))

    assert (ctx.gh.issues[12]["state"], ctx.gh.issues[12]["state_reason"]) == ("closed", "not_planned")
    ultimo = textos(ctx, 12)[-1]
    assert f"#{n}" in ultimo and "Já existe um termo equivalente." in ultimo
    assert "Primeiro motivo." not in ultimo


def test_issue_reaberta_volta_a_abrir_pr(ctx, evento_issue):
    """Um administrador reabre a issue de uma sugestão recusada: é tratada como uma nova submissão."""
    tratar_issue(ctx, evento_issue)
    [antiga] = list(ctx.gh.prs)
    tratar_pr_fechado(ctx, fechar(ctx, antiga, fundida=False))
    ctx.gh.issues[12].update(state="open", state_reason="reopened")

    tratar_issue(ctx, {"action": "reopened", "issue": copy.deepcopy(ctx.gh.issues[12])})

    [pr] = abertas(ctx)
    assert pr["number"] != antiga and pr["head"]["ref"] == RAMO
    assert ler_corpo_pr(pr["body"]).issue == 12
    assert ctx.gh.estados[cabeca(ctx)][0] == "success"
    assert f"#{pr['number']}" in textos(ctx, 12)[-1]


def test_pr_fechado_sem_motivo(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    tratar_pr_fechado(ctx, fechar(ctx, n, fundida=False))

    assert ctx.gh.issues[12]["state_reason"] == "not_planned"
    ultimo = textos(ctx, 12)[-1]
    assert f"#{n}" in ultimo and "Motivo" not in ultimo


def _pr_a_mao(**alteracoes):
    reg = Registo("comunidade", [Item("titulo", "Pr_15", "Outro", de="Produtos de cerâmica")], issue=12)
    pr = {"number": 40, "merged": True, "body": corpo_pr(reg),
          "head": {"ref": RAMO, "sha": "abc", "repo": {"full_name": "dono/secclass"}},
          "base": {"ref": "main", "repo": {"full_name": "dono/secclass"}},
          "user": {"login": "github-actions[bot]", "type": "Bot"}}
    pr.update(alteracoes)
    return {"action": "closed", "pull_request": pr}


def test_pr_confiavel_fecha_issue(ctx):
    ctx.gh.registar_issue(12, "Sugestão", corpo_titulo(), TIT, "ana", 7)
    tratar_pr_fechado(ctx, _pr_a_mao())
    assert ctx.gh.issues[12]["state_reason"] == "completed"


@pytest.mark.parametrize("alteracoes", [
    {"user": {"login": "maria", "type": "User"}},
    {"head": {"ref": RAMO, "sha": "abc", "repo": {"full_name": "maria/secclass"}}},
    {"head": {"ref": RAMO, "sha": "abc", "repo": None}},
    {"head": {"ref": "sugestao/issue-99", "sha": "abc", "repo": {"full_name": "dono/secclass"}}},
    {"head": {"ref": "main", "sha": "abc", "repo": {"full_name": "dono/secclass"}}},
    {"merged": False, "user": {"login": "maria", "type": "User"}},
], ids=["autor-humano", "fork", "fork-apagado", "ramo-de-outra-issue", "ramo-alheio", "fechada-por-humano"])
def test_pr_nao_confiavel_nao_toca_em_issues(ctx, alteracoes):
    ctx.gh.registar_issue(12, "Sugestão", corpo_titulo(), TIT, "ana", 7)
    ctx.gh.registar_issue(99, "Outra", corpo_titulo(), TIT, "ana", 7)
    tratar_pr_fechado(ctx, _pr_a_mao(**alteracoes))

    assert ctx.gh.chamadas == []
    assert ctx.gh.issues[12]["state"] == ctx.gh.issues[99]["state"] == "open"


def test_lote_de_revisao_fechado_enche_fila(ctx, monkeypatch):
    chamados = []
    monkeypatch.setattr(bot, "encher_fila", lambda c, *a, **k: chamados.append(c))
    reg = Registo("revisao", [Item("titulo", "Pr_15", "Produtos cerâmicos", de="Produtos de cerâmica")],
                  lote=1, total_lotes=3)
    n = ctx.gh.criar_pr("Revisão v2.0 · lote 1 de 3", "revisao/lote-001", corpo_pr(reg))
    tratar_pr_fechado(ctx, fechar(ctx, n, fundida=True))

    assert chamados == [ctx]
    assert chamadas(ctx, "comentar") == [] and chamadas(ctx, "fechar_issue") == []


# ---- sincronizar --------------------------------------------------------------

def test_tudo_rejeitado_fecha_pr(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    pr = ctx.gh.prs[n]
    reg = ler_corpo_pr(pr["body"])
    reg.itens[0].estado, reg.itens[0].motivo = "rejeitada", "Não se justifica."

    assert sincronizar(ctx, n, RAMO, pr["title"], reg) is None
    assert ctx.gh.prs[n]["state"] == "closed"
    assert textos(ctx, n)[-1] == TODAS
    assert ler_corpo_pr(ctx.gh.prs[n]["body"]).itens[0].estado == "rejeitada"
    assert RAMO not in ramos_remotos(ctx)
    # fechar com GITHUB_TOKEN não dispara `closed`: a issue é fechada aqui
    assert ctx.gh.issues[12]["state_reason"] == "not_planned"
    assert "Não se justifica." in textos(ctx, 12)[-1]


def test_desatualizada_fecha_pr(ctx, evento_issue, dados_mini):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    # outra sugestão para Pr_15 foi aceite entretanto
    ctx.git.escrever_ramo("main", "origin/main",
                          ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Cerâmicas")), "outra")
    pr = ctx.gh.prs[n]

    assert sincronizar(ctx, n, RAMO, pr["title"], ler_corpo_pr(pr["body"])) is None
    assert ctx.gh.prs[n]["state"] == "closed" and textos(ctx, n)[-1] == TODAS
    item = ler_corpo_pr(ctx.gh.prs[n]["body"]).itens[0]
    assert item.estado == "desatualizada" and "Cerâmicas" in item.motivo
    assert RAMO not in ramos_remotos(ctx)


def test_sem_diferencas_fecha_pr_existente(ctx, evento_issue):
    tratar_issue(ctx, evento_issue)
    [n] = list(ctx.gh.prs)
    igual = Item("titulo", "Pr_15", "Produtos de cerâmica", de="Produtos de cerâmica", autor="ana", autor_id=7)

    assert sincronizar(ctx, n, RAMO, ctx.gh.prs[n]["title"], Registo("comunidade", [igual], issue=12)) is None
    assert ctx.gh.prs[n]["state"] == "closed"
    assert "já não altera nada" in textos(ctx, n)[-1]
    assert RAMO not in ramos_remotos(ctx)


def test_registo_estrutural_sem_itens_nao_se_fecha(ctx):
    nova = {"prefixo": "PC", "nome": "Propriedades", "folha": "PC-Propriedades",
            "descricao": "Propriedades e características (teste)", "ordem": 9}
    reg = Registo("estrutural", [], tabelas_novas=[nova])
    ramo = "revisao/estrutural-pc-rk"

    n = sincronizar(ctx, None, ramo, "Alteração estrutural · tabela PC", reg, estrutural=True, rotulos=["estrutural"])
    assert n is not None and ctx.gh.prs[n]["state"] == "open"
    assert rotulos_de(ctx, n) == ["estrutural"]
    sha = cabeca(ctx, ramo)
    assert ctx.gh.estados[sha][0] == "success"
    assert ctx.git.ler_dados(sha).metadado("PC") is not None
    assert sincronizar(ctx, n, ramo, "Alteração estrutural · tabela PC", reg, estrutural=True) == n
    assert ctx.gh.prs[n]["state"] == "open"
    assert chamadas(ctx, "fechar_pr") == [] and TODAS not in textos(ctx, n)


def test_erros_comentados_so_quando_mudam(ctx):
    def reg(para):
        return Registo("comunidade", [Item("titulo", "Pr_15", para, de="Produtos de cerâmica",
                                           autor="ana", autor_id=7)], issue=12)
    titulo = "Sugestão #12 · Pr_15 · novo título PT"

    n = sincronizar(ctx, None, RAMO, titulo, reg("A aguardar tradução"), rotulos=TIT)
    assert sincronizar(ctx, n, RAMO, titulo, reg("A aguardar tradução")) == n
    [erro] = textos(ctx, n)
    assert "[placeholder]" in erro
    estado, descricao = ctx.gh.estados[cabeca(ctx)]
    assert estado == "failure" and descricao.startswith("[placeholder]")
    assert ler_corpo_pr(ctx.gh.prs[n]["body"]) == reg("A aguardar tradução")

    sincronizar(ctx, n, RAMO, titulo, reg("Produtos  cerâmicos"))
    assert len(textos(ctx, n)) == 2 and "[espacos]" in textos(ctx, n)[-1]

    sincronizar(ctx, n, RAMO, titulo, reg("Produtos cerâmicos"))
    assert len(textos(ctx, n)) == 2
    assert ctx.gh.estados[cabeca(ctx)][0] == "success"
    assert "secclass-erros" not in ctx.gh.prs[n]["body"]


# ---- auxiliares ---------------------------------------------------------------

def test_mensagem_commit_credita_autores_aplicados():
    itens = [
        Item("titulo", "Pr_15", "A", autor="ana", autor_id=7),
        Item("titulo", "Pr_20", "B", autor="ana", autor_id=7),
        Item("novo", "Pr_15_31_77", "C", autor="rui", autor_id=9, estado="alterada"),
        Item("titulo", "Pr_20_85", "D", autor="ze", autor_id=3, estado="rejeitada"),
        Item("titulo", "Pr_20_85_12", "E", autor="eva", autor_id=4, estado="desatualizada"),
        Item("titulo", "SL_20", "F", autor="Revisão linguística v2.0 (assistida por IA)"),
    ]
    assert mensagem_commit("Sugestão #1 · Pr_15 · novo título PT", Registo("manual", itens)) == (
        "Sugestão #1 · Pr_15 · novo título PT\n\n"
        "Co-authored-by: ana <7+ana@users.noreply.github.com>\n"
        "Co-authored-by: rui <9+rui@users.noreply.github.com>")
    assert mensagem_commit("Só título", Registo("estrutural", [])) == "Só título"


def test_e_admin(ctx):
    ctx.gh.permissoes.update(joana="admin", rui="maintain", ana="write", ze="read", tia="triage")
    assert [e_admin(ctx, u) for u in ("joana", "rui", "ana", "ze", "tia", "anonimo")] == \
        [True, True, True, False, False, False]


def test_lancar_sem_etiquetas_nao_faz_nada(ctx):
    # os ganchos já estão todos preenchidos: `regenerar_versao` e `lancar_se_necessario` (testes em
    # test_publicar.py), `encher_fila` (testes em test_revisao.py); sem etiquetas `v*`, como neste
    # repositório, `lancar_se_necessario` não faz nada
    assert lancar_se_necessario(ctx) is None
    assert ctx.gh.chamadas == []
