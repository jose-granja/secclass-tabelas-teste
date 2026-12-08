"""Publicação de versões: histórico, alterações, ficheiros da release, PR de versão e lançamento."""
import dataclasses
import itertools
import subprocess
from datetime import date
from pathlib import Path

import pytest
from ajudas import adiciona, nova_tabela, remove, troca
from openpyxl import load_workbook

from secclass.bot import atualizar_abertos, lancar_se_necessario, publicar, regenerar_versao, sincronizar
from secclass.dados import Termo, ficheiros_de_dados
from secclass.publicar import (MESES, Alteracao, Atribuicao, atribuicoes, calcular_alteracoes, corpo_release,
                               corpo_versao, data_utc, entrada_historico, escrever_alteracoes, ficheiros_release,
                               preparar_versao, problemas_versao, proxima_versao)
from secclass.registo import Item, Registo, corpo_pr, ler_corpo_pr

HOJE = date(2026, 12, 7)
FUSAO = "2999-01-01T00:00:00Z"  # as fusões dos testes são sempre posteriores à etiqueta v2.0 (criada agora)
_SEGUNDOS = itertools.count(1)
FICHEIROS_21 = ["Tabelas.SECClasS.V2.1.xlsx", "Tabelas.SECClasS.V2.1.csv", "Alteracoes.V2.1.md", "Alteracoes.V2.1.xlsx"]
CORTICA = Termo("Pr_20_85_12_50", "Painéis de cortiça", "Cork panels", 5, "secclass", "")


# ---- ajudas -------------------------------------------------------------------

def git(ctx, *args):
    return subprocess.run(["git", "-C", str(ctx.git.raiz), "-c", "user.name=joana",
                           "-c", "user.email=9+joana@users.noreply.github.com", *args],
                          check=True, capture_output=True, text=True).stdout


def fundir(ctx, ramo, n, por="joana"):
    """*Merge* do ramo para `main` (merge commit real) e, como o GitHub, a PR fica fundida por `por`.

    Cada fusão é um segundo depois da anterior (todas depois da etiqueta v2.0, criada agora); devolve o commit."""
    git(ctx, "fetch", "-q", "origin")
    git(ctx, "checkout", "-q", "-B", "main", "origin/main")
    git(ctx, "merge", "-q", "--no-ff", "-m", f"Merge {ramo}", f"origin/{ramo}")
    git(ctx, "push", "-q", "origin", "main")
    ctx.git.buscar()
    sha = ctx.git.sha("origin/main")
    k = next(_SEGUNDOS)
    ctx.gh.fundir_pr(n, por, f"2999-01-01T{k // 3600:02d}:{k // 60 % 60:02d}:{k % 60:02d}Z", sha)
    return sha


def aceitar(ctx, ramo, itens):
    """Uma sugestão do bot aberta e fundida."""
    n = sincronizar(ctx, None, ramo, f"Sugestão {ramo}", Registo("manual", itens))
    fundir(ctx, ramo, n)
    return n


def main_atual(ctx):
    ctx.git.buscar()
    return ctx.git.ler_dados("origin/main")


def escrever_main(ctx, d):
    """Outra alteração chega a `main` (por exemplo, uma PR estrutural de um administrador)."""
    ctx.git.escrever_ramo("main", "origin/main", ficheiros_de_dados(d), "outra")
    ctx.git.buscar()


def etiquetar(ctx, tag="v2.0"):
    ctx.git.etiquetar(tag, "origin/main", f"SECClasS {tag[1:]}")


def lancar_versao(ctx, versao=None, notas=""):
    """O administrador corre «Publicar versão» e faz Merge da PR «Versão X»; devolve (PR, commit da fusão)."""
    n = publicar(ctx, versao, notas, HOJE)
    return n, fundir(ctx, ctx.gh.prs[n]["head"]["ref"], n)


def nomes(release):
    return [a["name"] for a in release["assets"]]


def comentarios(ctx, n):
    return [c["texto"] for c in ctx.gh.comentarios if c["numero"] == n]


def tags(ctx):
    return git(ctx, "tag", "-l").split()


def rotulos_de(ctx, n):
    return [r["name"] for r in ctx.gh.prs[n]["labels"]]


def abertas(ctx):
    return [p for p in ctx.gh.prs.values() if p["state"] == "open"]


def alt(codigo="Pr_15", tipo="título", antes="Produtos de cerâmica", depois="Produtos cerâmicos", **kw):
    campos = dict(prefixo="Pr", tabela="Produtos", codigo=codigo, tipo=tipo, antes=antes, depois=depois,
                  titulo_en="Ceramic products", proponente="ana", aprovado_por="joana", pr=21)
    return Alteracao(**{**campos, **kw})


# ---- histórico e preparação ---------------------------------------------------------

def test_meses():
    assert MESES == ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro",
                     "Outubro", "Novembro", "Dezembro"]


def test_entrada_historico_formato(dados_mini):
    e = entrada_historico(dados_mini, "2.1", "Revisão de Produtos\n- Novos termos", date(2026, 12, 7))
    assert e.splitlines()[:3] == ["Versão 2.1 - Dezembro 2026", "- Revisão de Produtos", "- Novos termos"]
    assert "\nTabelas (3 tabelas, " in e and e.endswith("termos") and " termos) : \n" in e
    assert e == ("Versão 2.1 - Dezembro 2026\n- Revisão de Produtos\n- Novos termos\n\n"
                 "Tabelas (3 tabelas, 15 termos) : \n"
                 "Co - Complexos - 4 termos\n"
                 "SL - Espaços/ locais - 3 termos\n"
                 "Pr - Produtos - 8 termos")


def test_entrada_historico_tabelas_por_nome_e_notas_vazias(dados_mini):
    d = dados_mini
    d.metadados = [dataclasses.replace(m, nome="Artigos") if m.prefixo == "Pr" else m for m in d.metadados]
    e = entrada_historico(d, "3.0", "  \nUma nota  \n\n", date(2027, 1, 31))
    assert e.splitlines() == ["Versão 3.0 - Janeiro 2027", "- Uma nota", "", "Tabelas (3 tabelas, 15 termos) : ",
                              "Pr - Artigos - 8 termos", "Co - Complexos - 4 termos", "SL - Espaços/ locais - 3 termos"]
    sem_notas = entrada_historico(d, "3.0", "", date(2027, 1, 31))
    assert sem_notas.startswith("Versão 3.0 - Janeiro 2027\n\nTabelas (3 tabelas, 15 termos) : \n")


def test_preparar_preenche_adicionado_so_nos_vazios(dados_mini):
    d = adiciona(dados_mini, CORTICA)
    p = preparar_versao(d, "2.1", "Notas", date(2026, 3, 2))
    assert p.termo("Pr_20_85_12_50").adicionado == "Março 2026"
    assert p.termo("Co_20_60_99").adicionado == "Julho 2025"  # já publicado na v2.0
    assert p.termo("Pr_15").adicionado == ""  # termos do Uniclass não têm data
    assert p.versao == "2.1"
    assert p.historico == [entrada_historico(d, "2.1", "Notas", date(2026, 3, 2))] + d.historico
    assert d.termo("Pr_20_85_12_50").adicionado == "" and d.versao == "2.0" and len(d.historico) == 2  # original intacto


def test_proxima_versao():
    assert proxima_versao("2.0") == "2.1" and proxima_versao("2.9") == "2.10"
    assert proxima_versao("3") == "3.1"
    with pytest.raises(ValueError, match="inválida"):
        proxima_versao("dois")


def test_data_utc():
    assert data_utc("2022-07-01T12:00:00+01:00") == "2022-07-01T11:00:00Z"
    assert data_utc("2025-07-21T14:03:39Z") == "2025-07-21T14:03:39Z"


# ---- atribuições e alterações -----------------------------------------------------------

def _pr(n, fundida_em, itens, por="joana"):
    return {"number": n, "merged_at": fundida_em, "merged_by": {"login": por} if por else None,
            "body": corpo_pr(Registo("manual", itens))}


def test_atribuicao_mais_recente_ganha():
    a = Item("titulo", "Pr_15", "A", de="x", autor="ana", autor_id=7, fonte="#12")
    b = Item("titulo", "Pr_15", "B", de="A", autor="rui", autor_id=8, fonte="#14")
    rejeitada = Item("titulo", "Co_20", "C", de="y", autor="eva", fonte="#15", estado="rejeitada")
    desatualizada = Item("titulo", "Co_20_10", "C", de="y", autor="eva", fonte="#15", estado="desatualizada")
    alterada = Item("titulo", "SL_20", "D", de="z", autor="eva", fonte="#15", estado="alterada")
    revisao = Item("titulo", "SL_20_10", "E", de="w", fonte="Revisão linguística v2.0 (assistida por IA)")
    prs = [_pr(31, "2026-12-09T10:00:00Z", [b], por="rita"),  # a lista não vem ordenada por fusão
           _pr(30, "2026-12-08T10:00:00Z", [a, rejeitada, desatualizada, alterada]),
           _pr(32, "2026-12-10T10:00:00Z", [revisao], por=None),
           {"number": 33, "merged_at": "2026-12-11T10:00:00Z", "merged_by": {"login": "x"}, "body": "sem registo"}]
    atr = atribuicoes(prs)
    assert atr == {
        "Pr_15": Atribuicao("rui", "#14", "rita", 31),
        "SL_20": Atribuicao("eva", "#15", "joana", 30),
        "SL_20_10": Atribuicao("", "Revisão linguística v2.0 (assistida por IA)", "—", 32),
    }


def test_alteracoes_com_atribuicao_e_sem(dados_mini):
    antes = dados_mini
    depois = troca(antes, "Pr_15", titulo_pt="Produtos cerâmicos")
    depois = troca(depois, "Co_20", titulo_pt="Complexos de serviço público")
    depois = troca(depois, "SL_20", titulo_en="Public spaces")  # só o título PT conta
    depois = troca(depois, "Co_20_60_99", adicionado="Dezembro 2026")  # carimbo da publicação: não é alteração
    depois = remove(depois, "Pr_15_31_04_03")  # remoção estrutural: não é alteração
    depois = adiciona(depois, dataclasses.replace(CORTICA, adicionado="Dezembro 2026"))
    depois = adiciona(nova_tabela(depois, "PC"), Termo("PC_10", "Propriedades gerais", "General properties", 2,
                                                       "uniclass", ""))
    atr = {"Pr_15": Atribuicao("ana", "#12", "joana", 21),
           "Co_20": Atribuicao("", "Revisão linguística v2.0 (assistida por IA)", "rita", 30),
           "Pr_15_31": Atribuicao("rui", "#13", "rita", 22)}  # atribuição sem alteração nos dados: não aparece
    alts = calcular_alteracoes(antes, depois, atr)
    assert [(a.codigo, a.tipo) for a in alts] == [("Co_20", "título"), ("Pr_15", "título"),
                                                  ("Pr_20_85_12_50", "novo código"), ("PC_10", "novo código")]
    co, pr15, cortica, pc = alts
    assert pr15 == Alteracao("Pr", "Produtos", "Pr_15", "título", "Produtos de cerâmica", "Produtos cerâmicos",
                             "Ceramic products", "ana", "joana", 21)
    assert (co.proponente, co.aprovado_por, co.pr) == ("Revisão linguística v2.0 (assistida por IA)", "rita", 30)
    assert cortica == Alteracao("Pr", "Produtos", "Pr_20_85_12_50", "novo código", "", "Painéis de cortiça",
                                "Cork panels", "—", "—", None)
    assert (pc.prefixo, pc.tabela, pc.proponente) == ("PC", "Tabela PC", "—")


def test_escrever_alteracoes_markdown_e_excel(tmp_path):
    alts = [alt(codigo="Co_20", prefixo="Co", tabela="Complexos", depois="Complexos | públicos", pr=None,
                proponente="—", aprovado_por="—"),
            alt(depois="=SOMA(A1:A3)", antes="+351 tijolos"),
            alt(codigo="Pr_20_85_12_50", tipo="novo código", antes="", depois="@Painéis", titulo_en="-Cork",
                proponente="rui", pr=22)]
    md, xlsx = escrever_alteracoes(alts, "2.1", tmp_path)
    assert (md.name, xlsx.name) == ("Alteracoes.V2.1.md", "Alteracoes.V2.1.xlsx")
    texto = md.read_text(encoding="utf-8")
    assert texto.startswith("# Alterações da versão 2.1\n")
    assert "| Co - Complexos | título | 1 |" in texto
    assert "| Pr - Produtos | título | 1 |" in texto and "| Pr - Produtos | novo código | 1 |" in texto
    assert "| **Total** | | **3** |" in texto
    assert "| Co - Complexos | Co_20 | título | Produtos de cerâmica | Complexos \\| públicos | Ceramic products | — | — | — |" in texto
    assert "| Pr - Produtos | Pr_15 | título | +351 tijolos | =SOMA(A1:A3) | Ceramic products | ana | joana | #21 |" in texto

    wb = load_workbook(xlsx)  # sem data_only: as fórmulas apareceriam como tal
    ws = wb["Alterações"]
    assert [c.value for c in ws[1]] == ["Tabela", "Código", "Tipo", "Antes", "Depois", "Título EN", "Proposto por",
                                        "Aprovado por", "PR"]
    assert [c.value for c in ws[3]] == ["Pr - Produtos", "Pr_15", "título", "+351 tijolos", "=SOMA(A1:A3)",
                                        "Ceramic products", "ana", "joana", "#21"]
    perigosos = [c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value[:1] in "=+-@"]
    assert {c.value for c in perigosos} == {"=SOMA(A1:A3)", "+351 tijolos", "@Painéis", "-Cork"}
    assert all(c.data_type == "s" for c in perigosos)  # Review Focus 4: texto, nunca fórmula
    totais = [tuple(c.value for c in row) for row in wb["Totais"].iter_rows()]
    assert totais == [("Tabela", "Tipo", "Alterações"), ("Co - Complexos", "título", 1), ("Pr - Produtos", "título", 1),
                      ("Pr - Produtos", "novo código", 1), ("Total", None, 3)]


def test_escrever_alteracoes_com_ligacoes(tmp_path):
    md, xlsx = escrever_alteracoes([alt()], "2.1", tmp_path, repo="dono/secclass")
    assert "| [#21](https://github.com/dono/secclass/pull/21) |" in md.read_text(encoding="utf-8")
    celula = load_workbook(xlsx)["Alterações"]["I2"]
    assert celula.value == "#21" and celula.hyperlink.target == "https://github.com/dono/secclass/pull/21"


def test_ficheiros_release(tmp_path, dados_mini):
    d = preparar_versao(adiciona(dados_mini, CORTICA), "2.1", "", HOJE)
    ficheiros = ficheiros_release(d, "2.1", [alt()], tmp_path / "dist")
    assert [f.name for f in ficheiros] == FICHEIROS_21 and all(f.parent == tmp_path / "dist" for f in ficheiros)
    assert all(f.exists() for f in ficheiros)
    assert ficheiros[1].read_bytes().startswith(b"\xef\xbb\xbfTabela,Codigo,")  # CSV com BOM
    todas = load_workbook(ficheiros[0])["Todas_Tabelas"]
    linha = next(r for r in todas.iter_rows(values_only=True) if r[1] == "Pr_20_85_12_50")
    assert linha[4] == "Termo introduzido pelo SECCLASS em Dezembro 2026 (Cork panels)"


def test_corpo_versao_curto_mostra_tudo():
    registo = Registo("versao", [], versao="2.1", notas="Notas")
    corpo = corpo_versao(registo, "Versão 2.1 - Dezembro 2026\n- Notas", [alt(), alt(codigo="Pr_20")], "2.0")
    assert ler_corpo_pr(corpo) == registo
    assert "Versão 2.1 - Dezembro 2026\n- Notas" in corpo
    assert "| Pr - Produtos | Pr_15 | título | Produtos de cerâmica | Produtos cerâmicos | ana | #21 |" in corpo
    assert "2 alterações" in corpo and "Mostradas" not in corpo


def test_corpo_versao_fica_abaixo_do_limite():
    longo = "Título muito comprido " * 40
    alts = [alt(codigo=f"Pr_{k:02d}_{j:02d}", antes=longo, depois=longo + "!") for k in range(10, 40)
            for j in range(10, 50)]
    registo = Registo("versao", [], versao="2.1")
    corpo = corpo_versao(registo, "Versão 2.1 - Dezembro 2026", alts, "2.0")
    assert len(corpo) < 60_000 and ler_corpo_pr(corpo) == registo
    linhas = [l for l in corpo.splitlines() if l.startswith("| Pr - Produtos | Pr_")]
    assert 0 < len(linhas) < 200
    assert f"{len(alts)} alterações" in corpo and f"Mostradas as primeiras {len(linhas)}" in corpo
    poucas = corpo_versao(registo, "Versão 2.1", [alt(codigo=f"Pr_{k}") for k in range(300)], "2.0")
    assert len([l for l in poucas.splitlines() if l.startswith("| Pr - Produtos | Pr_")]) == 200
    assert "Mostradas as primeiras 200 de 300 alterações" in poucas


# ---- bot: PR de versão --------------------------------------------------------------

TITULO_15 = Item("titulo", "Pr_15", "Produtos cerâmicos", de="Produtos de cerâmica", autor="ana", autor_id=7,
                 fonte="#12")
NOVO_CORTICA = Item("novo", "Pr_20_85_12_50", "Painéis de cortiça", titulo_en="Cork panels", origem="secclass",
                    autor="rui", autor_id=8, fonte="#13")


def test_publicar_abre_pr_versao_e_lancar_cria_tag_e_release(ctx, repo_git, tmp_path, monkeypatch):
    etiquetar(ctx)
    a = aceitar(ctx, "sugestao/issue-12", [TITULO_15])
    b = aceitar(ctx, "sugestao/issue-13", [NOVO_CORTICA])

    n = publicar(ctx, None, "Revisão de Produtos", HOJE)
    pr = ctx.gh.prs[n]
    assert (pr["title"], pr["head"]["ref"], pr["state"]) == ("Versão 2.1", "versao/v2.1", "open")
    assert sorted(rotulos_de(ctx, n)) == ["estrutural", "versão"]
    assert ler_corpo_pr(pr["body"]) == Registo("versao", [], versao="2.1", notas="Revisão de Produtos")
    assert "Versão 2.1 - Dezembro 2026\n- Revisão de Produtos\n\nTabelas (3 tabelas, 16 termos) : " in pr["body"]
    assert f"| Pr_15 | título | Produtos de cerâmica | Produtos cerâmicos | ana | #{a} |" in pr["body"]
    assert f"| Pr_20_85_12_50 | novo código |  | Painéis de cortiça | rui | #{b} |" in pr["body"]
    assert len(pr["body"]) < 60_000
    ctx.git.buscar()
    sha = ctx.git.sha("origin/versao/v2.1")
    assert ctx.gh.estados[sha][0] == "success"
    assert git(ctx, "log", "-1", "--format=%an|%B", sha).strip() == "github-actions[bot]|Versão 2.1"
    ramo = ctx.git.ler_dados("origin/versao/v2.1")
    assert ramo.versao == "2.1" and ramo.historico[0].startswith("Versão 2.1 - Dezembro 2026\n- Revisão de Produtos")
    assert ramo.termo("Pr_20_85_12_50").adicionado == "Dezembro 2026"
    assert ramo.termo("Pr_15").titulo_pt == "Produtos cerâmicos"

    fusao = fundir(ctx, "versao/v2.1", n)
    monkeypatch.chdir(tmp_path)
    lancar_se_necessario(ctx)

    assert ctx.git.ultima_tag() == "v2.1"
    assert git(ctx, "rev-parse", "v2.1^{commit}").strip() == fusao
    assert "refs/tags/v2.1" in git(ctx, "ls-remote", "--tags", "origin")
    [release] = ctx.gh.releases
    assert (release["tag_name"], release["name"], release["draft"]) == ("v2.1", "SECClasS 2.1", False)
    assert nomes(release) == FICHEIROS_21
    assert release["body"].startswith(ramo.historico[0] + "\n\n")
    assert "| Pr - Produtos | título | 1 |" in release["body"] and "| Pr - Produtos | novo código | 1 |" in release["body"]
    md = (tmp_path / "dist" / "Alteracoes.V2.1.md").read_text(encoding="utf-8")
    assert (f"| Pr - Produtos | Pr_15 | título | Produtos de cerâmica | Produtos cerâmicos | Ceramic products | ana | "
            f"joana | [#{a}](https://github.com/dono/secclass/pull/{a}) |") in md
    assert f"| Painéis de cortiça | Cork panels | rui | joana | [#{b}]" in md
    todas = load_workbook(tmp_path / "dist" / "Tabelas.SECClasS.V2.1.xlsx")["Todas_Tabelas"]
    linha = next(r for r in todas.iter_rows(values_only=True) if r[1] == "Pr_20_85_12_50")
    assert linha[4] == "Termo introduzido pelo SECCLASS em Dezembro 2026 (Cork panels)"


def test_publicar_versao_indicada_e_mesma_versao_regenera_a_mesma_pr(ctx):
    etiquetar(ctx)
    n = publicar(ctx, "2.5", "Primeira nota", HOJE)
    assert ctx.gh.prs[n]["head"]["ref"] == "versao/v2.5"
    assert publicar(ctx, "2.5", "Nota corrigida", HOJE) == n
    assert len(ctx.gh.prs) == 1 and ler_corpo_pr(ctx.gh.prs[n]["body"]).notas == "Nota corrigida"
    assert publicar(ctx, " 2.5 ", "", HOJE) == n  # sem notas: mantém as anteriores
    assert publicar(ctx, "2.5", None, HOJE) == n
    assert ler_corpo_pr(ctx.gh.prs[n]["body"]).notas == "Nota corrigida"
    assert ctx.git.ler_dados("origin/versao/v2.5").historico[0].startswith("Versão 2.5 - Dezembro 2026\n- Nota corrigida")


def test_publicar_com_pr_de_outra_versao_aberta_falha(ctx):
    etiquetar(ctx)
    n = publicar(ctx, "2.1", "", HOJE)
    with pytest.raises(ValueError, match=rf"Já existe uma pull request de versão aberta \(#{n}, «Versão 2\.1»\)"):
        publicar(ctx, "2.2", "", HOJE)
    assert [p["number"] for p in abertas(ctx)] == [n]


@pytest.mark.parametrize("versao, mensagem", [("2.0", "não é posterior à versão atual"),
                                              ("1.9", "não é posterior à versão atual"),
                                              ("v2.1", "inválida"), ("2.1 beta", "inválida")])
def test_publicar_versao_invalida_falha(ctx, versao, mensagem):
    etiquetar(ctx)
    with pytest.raises(ValueError, match=mensagem):
        publicar(ctx, versao, "", HOJE)
    assert ctx.gh.prs == {}


def test_publicar_sem_etiqueta_falha(ctx):
    with pytest.raises(ValueError, match="etiqueta"):
        publicar(ctx, None, "", HOJE)
    assert ctx.gh.prs == {}


def test_pr_de_versao_reconstruida_quando_main_muda(ctx):
    etiquetar(ctx)
    n = publicar(ctx, None, "Notas", HOJE)
    escrever_main(ctx, troca(main_atual(ctx), "Co_20", titulo_pt="Complexos de serviço público"))

    atualizar_abertos(ctx)

    assert [p["number"] for p in abertas(ctx)] == [n]
    ramo = ctx.git.ler_dados("origin/versao/v2.1")
    assert ramo.termo("Co_20").titulo_pt == "Complexos de serviço público"
    assert ramo.versao == "2.1" and len(ramo.historico) == 3 and ramo.historico[0].startswith("Versão 2.1 - ")
    assert git(ctx, "rev-parse", "origin/versao/v2.1~1").strip() == ctx.git.sha("origin/main")
    assert "| Co_20 | título | Complexos de serviços públicos | Complexos de serviço público | — | — |" in \
        ctx.gh.prs[n]["body"]
    assert ctx.gh.estados[ctx.git.sha("origin/versao/v2.1")][0] == "success"


def test_atualizar_pr_de_versao_sem_mudancas_nao_escreve(ctx):
    etiquetar(ctx)
    n = publicar(ctx, None, "", HOJE)
    sha = ctx.git.sha("origin/versao/v2.1")
    ctx.gh.chamadas.clear()
    regenerar_versao(ctx, n, ler_corpo_pr(ctx.gh.prs[n]["body"]), hoje=HOJE)
    assert ctx.git.sha("origin/versao/v2.1") == sha
    escritas = {"criar_pr", "editar_pr", "comentar", "rotular", "estado_commit", "fechar_pr"}
    assert [c for c in ctx.gh.chamadas if c[0] in escritas] == []


# ---- bot: lançamento --------------------------------------------------------------------

ESCRITAS_RELEASE = {"criar_rascunho_release", "enviar_ficheiro_release", "apagar_ficheiro_release",
                    "publicar_release", "comentar", "editar_pr"}


def escritas_release(ctx):
    return [c for c in ctx.gh.chamadas if c[0] in ESCRITAS_RELEASE]


def test_despachar_workflow_usa_o_endpoint_e_aceita_204():
    from secclass.github_api import GitHub

    pedidos = []

    class Resposta:
        status_code, headers, content = 204, {}, b""

    gh = GitHub("t", "dono/secclass")
    gh._sessao.request = lambda metodo, url, **kw: pedidos.append((metodo, url, kw["json"])) or Resposta()

    assert gh.despachar_workflow("site.yml") is None
    assert pedidos == [("POST", "https://api.github.com/repos/dono/secclass/actions/workflows/site.yml/dispatches",
                        {"ref": "main"})]


def test_lancar_pede_reconstrucao_do_site(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    lancar_versao(ctx)

    lancar_se_necessario(ctx)

    [release] = ctx.gh.releases
    assert release["draft"] is False
    nomes_chamadas = [c[0] for c in ctx.gh.chamadas]
    assert [c[1] for c in ctx.gh.chamadas if c[0] == "despachar_workflow"] == [("site.yml", "main")]
    assert nomes_chamadas.index("despachar_workflow") > nomes_chamadas.index("publicar_release")


def test_lancar_continua_se_o_despacho_falhar(ctx, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    lancar_versao(ctx)
    ctx.gh.falha_despacho = RuntimeError("403 Resource not accessible")

    lancar_se_necessario(ctx)  # não levanta

    [release] = ctx.gh.releases
    assert (release["tag_name"], release["draft"]) == ("v2.1", False)
    assert ("Aviso: não foi possível pedir a reconstrução do site: 403 Resource not accessible"
            in capsys.readouterr().out)


def test_lancar_nao_repete_se_tag_existe(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    lancar_versao(ctx)
    lancar_se_necessario(ctx)
    assert [r["tag_name"] for r in ctx.gh.releases] == ["v2.1"]
    ctx.gh.chamadas.clear()

    lancar_se_necessario(ctx)  # release publicada com os 4 ficheiros: nada a fazer

    assert [r["tag_name"] for r in ctx.gh.releases] == ["v2.1"] and tags(ctx) == ["v2.0", "v2.1"]
    assert [c[0] for c in ctx.gh.chamadas] == ["listar_releases"]


def test_lancar_sem_etiqueta_nao_faz_nada(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    escrever_main(ctx, preparar_versao(main_atual(ctx), "2.1", "", HOJE))
    lancar_se_necessario(ctx)
    assert ctx.gh.releases == [] and ctx.git.ultima_tag() is None and not (tmp_path / "dist").exists()
    assert ctx.gh.chamadas == []


@pytest.mark.parametrize("tag, versao, lanca", [("v2.0", "2.0", False), ("v2.10", "2.9", False), ("v2.9", "2.10", True)])
def test_lancar_so_quando_versao_e_posterior_a_etiqueta(ctx, tmp_path, monkeypatch, tag, versao, lanca):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx, tag)
    if lanca:
        lancar_versao(ctx, versao)
    else:
        d = main_atual(ctx)
        d.versao = versao
        escrever_main(ctx, d)
    lancar_se_necessario(ctx)
    assert [r["tag_name"] for r in ctx.gh.releases] == ([f"v{versao}"] if lanca else [])
    assert ctx.git.ultima_tag() == (f"v{versao}" if lanca else tag)


def test_lancar_atribuicao_cai_para_traco_sem_pr_confiavel(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    escrever_main(ctx, troca(main_atual(ctx), "Pr_15", titulo_pt="Produtos cerâmicos"))
    # uma PR de uma pessoa com um registo forjado no corpo não conta para a atribuição
    forjado = corpo_pr(Registo("manual", [dataclasses.replace(TITULO_15, autor="mallory", fonte="#66")]))
    ctx.gh.registar_pr(66, "Forjada", forjado, "patch-1", "mallory", 66)
    ctx.gh.fundir_pr(66, "joana", FUSAO, None)
    lancar_versao(ctx)

    lancar_se_necessario(ctx)

    md = (tmp_path / "dist" / "Alteracoes.V2.1.md").read_text(encoding="utf-8")
    assert "| Pr - Produtos | Pr_15 | título | Produtos de cerâmica | Produtos cerâmicos | Ceramic products | — | — | — |" in md
    assert "mallory" not in md
    assert not any(c[0] == "obter_pr" and c[1] == (66,) for c in ctx.gh.chamadas)


def _falha_uma_vez(monkeypatch, gh, metodo, quando=lambda *a: True, antes=lambda *a: None):
    """`gh.<metodo>` falha na primeira chamada em que `quando(*args)` é verdade (depois de `antes(*args)`)."""
    original, falhou = getattr(gh, metodo), []

    def talvez_falhar(*args):
        if not falhou and quando(*args):
            falhou.append(args)
            antes(*args)
            raise RuntimeError(f"{metodo} falhou")
        return original(*args)

    monkeypatch.setattr(gh, metodo, talvez_falhar)
    return falhou


@pytest.mark.parametrize("passo", ["criar_rascunho_release", "enviar_ficheiro_release", "publicar_release"])
def test_lancar_retoma_release_interrompida(ctx, tmp_path, monkeypatch, passo):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    n, fusao = lancar_versao(ctx)
    gh = ctx.gh
    if passo == "enviar_ficheiro_release":
        def meio_ficheiro(release, ficheiro):
            # como no GitHub: um envio interrompido deixa o ficheiro na release, num estado diferente de `uploaded`
            r = next(x for x in gh.releases if x["id"] == release["id"])
            r["assets"].append({"id": 900, "name": Path(ficheiro).name, "state": "starter"})
        falhou = _falha_uma_vez(monkeypatch, gh, passo, quando=lambda r, f: Path(f).name == "Alteracoes.V2.1.md",
                                antes=meio_ficheiro)
    else:
        falhou = _falha_uma_vez(monkeypatch, gh, passo)

    with pytest.raises(RuntimeError, match="falhou"):
        lancar_se_necessario(ctx)
    assert falhou and tags(ctx) == ["v2.0", "v2.1"]  # a etiqueta já foi criada
    assert all(r["draft"] for r in gh.releases)  # nada publicado a meio
    gh.chamadas.clear()

    lancar_se_necessario(ctx)  # a execução seguinte (push ou reconciliação) termina a mesma release

    [release] = gh.releases
    assert (release["tag_name"], release["draft"]) == ("v2.1", False)
    assert sorted(nomes(release)) == sorted(FICHEIROS_21)
    assert all(a["state"] == "uploaded" for a in release["assets"])
    assert tags(ctx) == ["v2.0", "v2.1"] and git(ctx, "rev-parse", "v2.1^{commit}").strip() == fusao
    enviados = [c[1][1] for c in gh.chamadas if c[0] == "enviar_ficheiro_release"]
    if passo == "criar_rascunho_release":
        assert enviados == FICHEIROS_21
    elif passo == "enviar_ficheiro_release":
        assert enviados == ["Alteracoes.V2.1.md", "Alteracoes.V2.1.xlsx"]  # só os que faltam
        assert [c[1] for c in gh.chamadas if c[0] == "apagar_ficheiro_release"] == [(900,)]
    else:
        assert enviados == []
    assert [c[0] for c in gh.chamadas].count("criar_rascunho_release") == (1 if passo == "criar_rascunho_release" else 0)


@pytest.mark.parametrize("com_release", [True, False])
def test_lancar_nao_toca_nas_versoes_historicas(ctx, tmp_path, monkeypatch, com_release):
    """As etiquetas v1.0 e v2.0 não vêm de uma PR de versão; a release da v2.0 tem só o ficheiro original."""
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx, "v1.0")
    etiquetar(ctx, "v2.0")
    if com_release:
        historica = ctx.gh.criar_rascunho_release("v2.0", "SECClasS 2.0", "notas")
        ctx.gh.releases[0]["assets"].append({"id": 1, "name": "Tabelas.SECClasS.V2.0.xlsx", "state": "uploaded"})
        ctx.gh.publicar_release(historica["id"])
    ctx.gh.chamadas.clear()

    lancar_se_necessario(ctx)

    assert len(ctx.gh.releases) == (1 if com_release else 0) and tags(ctx) == ["v1.0", "v2.0"]
    if com_release:
        assert nomes(ctx.gh.releases[0]) == ["Tabelas.SECClasS.V2.0.xlsx"] and not ctx.gh.releases[0]["draft"]
    assert escritas_release(ctx) == [] and not (tmp_path / "dist").exists()


def test_lancar_etiqueta_o_commit_da_fusao_da_versao(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    aceitar(ctx, "sugestao/issue-12", [TITULO_15])
    n, fusao = lancar_versao(ctx)
    # outra sugestão é aceite depois da fusão da PR de versão, antes de o bot correr
    eva = {"autor": "eva", "autor_id": 9, "fonte": "#14"}
    depois = aceitar(ctx, "sugestao/issue-14", [
        Item("titulo", "Co_20", "Complexos de serviço público", de="Complexos de serviços públicos", **eva),
        Item("titulo", "Pr_15", "Produtos de barro", de="Produtos cerâmicos", **eva)])
    assert ctx.git.sha("origin/main") != fusao

    lancar_se_necessario(ctx)

    assert git(ctx, "rev-parse", "v2.1^{commit}").strip() == fusao
    md = (tmp_path / "dist" / "Alteracoes.V2.1.md").read_text(encoding="utf-8")
    assert "| Pr_15 | título | Produtos de cerâmica | Produtos cerâmicos | Ceramic products | ana | joana |" in md
    assert "Co_20" not in md and "barro" not in md and "eva" not in md and f"#{depois}" not in md
    todas = load_workbook(tmp_path / "dist" / "Tabelas.SECClasS.V2.1.xlsx")["Todas_Tabelas"]
    linha = next(r for r in todas.iter_rows(values_only=True) if r[1] == "Co_20")
    assert linha[2] == "Complexos de serviços públicos"
    assert [r["tag_name"] for r in ctx.gh.releases] == ["v2.1"] and comentarios(ctx, n) == []


def test_lancar_versao_fundida_desatualizada_falha_e_avisa_uma_vez(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    n = publicar(ctx, None, "Notas da 2.1", HOJE)
    # um termo nacional novo é aceite e a PR de versão é fundida antes de o bot a reconstruir
    aceitar(ctx, "sugestao/issue-13", [NOVO_CORTICA])
    fundir(ctx, "versao/v2.1", n)
    assert ctx.git.ler_dados("origin/main").termo("Pr_20_85_12_50").adicionado == ""

    for _ in range(2):  # cada push e cada reconciliação voltam a tentar
        with pytest.raises(ValueError, match="`main` mudou antes do Merge") as erro:
            lancar_se_necessario(ctx)
    assert "Pr_20_85_12_50" in str(erro.value) and "Publicar versão" in str(erro.value)
    assert tags(ctx) == ["v2.0"] and ctx.gh.releases == []
    [aviso] = comentarios(ctx, n)
    assert "Pr_20_85_12_50" in aviso and "`main` mudou antes do Merge" in aviso

    # o administrador publica de novo: a versão sugerida continua a ser a 2.1, ainda por lançar
    m, fusao = lancar_versao(ctx)
    assert m != n and ctx.gh.prs[m]["title"] == "Versão 2.1"
    lancar_se_necessario(ctx)

    assert tags(ctx) == ["v2.0", "v2.1"] and git(ctx, "rev-parse", "v2.1^{commit}").strip() == fusao
    d = ctx.git.ler_dados("v2.1")
    assert d.termo("Pr_20_85_12_50").adicionado == "Dezembro 2026"
    assert [h.split(" - ")[0] for h in d.historico] == ["Versão 2.1", "Versão 2.0", "Versão 1.0"]
    assert d.historico[0].startswith("Versão 2.1 - Dezembro 2026\n- Notas da 2.1\n\nTabelas (3 tabelas, 16 termos)")
    assert len(comentarios(ctx, n)) == 1


def test_lancar_sem_pr_de_versao_falha(ctx, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    etiquetar(ctx)
    escrever_main(ctx, preparar_versao(main_atual(ctx), "2.1", "", HOJE))  # VERSAO mudada sem PR de versão
    with pytest.raises(ValueError, match="não há nenhuma pull request «Versão 2.1»"):
        lancar_se_necessario(ctx)
    assert tags(ctx) == ["v2.0"] and ctx.gh.releases == [] and ctx.gh.comentarios == []


# ---- verificação da versão preparada --------------------------------------------------------

def test_problemas_versao(dados_mini):
    pronta = preparar_versao(adiciona(dados_mini, CORTICA), "2.1", "Notas", HOJE)
    assert problemas_versao(pronta, "2.1") == []
    assert any("VERSAO" in p for p in problemas_versao(pronta, "2.2"))
    sem_data = adiciona(pronta, dataclasses.replace(CORTICA, codigo="Pr_20_85_12_60"))
    assert [p for p in problemas_versao(sem_data, "2.1") if "Pr_20_85_12_60" in p]
    assert [p for p in problemas_versao(sem_data, "2.1") if "contagens" in p]  # 17 termos, a entrada diz 16
    antiga = preparar_versao(dados_mini, "2.1", "", HOJE)
    antiga.historico = antiga.historico[1:]
    assert any("HISTORICO" in p for p in problemas_versao(antiga, "2.1"))


def test_corpo_release_exige_a_entrada_da_versao(dados_mini):
    pronta = preparar_versao(dados_mini, "2.1", "", HOJE)
    assert corpo_release(pronta, "2.1", []).startswith(pronta.historico[0] + "\n\n")
    with pytest.raises(ValueError, match="histórico"):
        corpo_release(dados_mini, "2.1", [])


def test_preparar_mesma_versao_substitui_a_entrada(dados_mini):
    primeira = preparar_versao(dados_mini, "2.1", "Notas originais", HOJE)
    de_novo = preparar_versao(adiciona(primeira, CORTICA), "2.1", "", date(2027, 1, 4))
    assert len(de_novo.historico) == len(primeira.historico)
    assert de_novo.historico[0].startswith("Versão 2.1 - Janeiro 2027\n- Notas originais\n\nTabelas (3 tabelas, 16 termos)")
    outras = preparar_versao(primeira, "2.1", "Notas novas", HOJE)
    assert outras.historico[0].splitlines()[1:2] == ["- Notas novas"]
