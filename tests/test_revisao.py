"""Revisão linguística da v2.0: leitura do Excel, lotes, importação e fila de PRs de lote."""
import copy
import json
import subprocess
from collections import Counter
from dataclasses import asdict
from functools import cache
from pathlib import Path

import openpyxl
import pytest
from ajudas import remove

from secclass.bot import atualizar_abertos, encher_fila, importar, sincronizar, tratar_pr_fechado
from secclass.dados import Tabela, pai, prefixo_de, segmentos
from secclass.ficticio import criar_revisao
from secclass.importar_v2 import importar_v2
from secclass.registo import Item, Registo, aplicar, corpo_pr, ler_corpo_pr
from secclass.revisao import (FONTE, ORDEM_TIPOS, RAMO_ESTRUTURAL, ROTULO_TIPO, criar_lotes, gravar_lotes,
                              ingleses_alterados, ler_lotes, ler_revisao, proximos_lotes, ramo_lote,
                              registo_estrutural, rotulos_lote, tabelas_novas, titulo_lote)
from secclass.validar import validar_alteracoes

XLSX_REVISAO = "Tabelas.SECClasS.V2.0_revisao.xlsx"
NOVO = "Novo código Uniclass 2026-10"
ESCRITAS = {"criar_pr", "editar_pr", "fechar_pr", "comentar", "reagir", "rotular", "retirar_rotulo",
            "estado_commit", "fechar_issue", "criar_issue"}


# ---- ajudas ---------------------------------------------------------------------

@pytest.fixture
def xlsx_mini(tmp_path):
    caminho = tmp_path / "revisao.xlsx"
    criar_revisao(caminho)
    return caminho


def montar_revisao(repo_git, dados_mini, **opcoes):
    """Como o repositório publicado: o Excel da revisão em `fontes/` e os lotes em `importacao/lotes/`
    (sobre os mesmos dados que a `main` de `ctx`); o bot corre na raiz do repositório."""
    xlsx = repo_git.raiz / "fontes" / XLSX_REVISAO
    criar_revisao(xlsx)
    pasta = repo_git.raiz / "importacao" / "lotes"
    gravar_lotes(criar_lotes(ler_revisao(xlsx, dados_mini), dados_mini, **opcoes), pasta)
    return xlsx, pasta


@pytest.fixture
def mini_revisao(repo_git, dados_mini):
    return montar_revisao(repo_git, dados_mini)


def titulo(codigo, para, de, tipo="Brasileirismo", prioridade="Alta", racional=""):
    return Item("titulo", codigo, para, de=de, fonte=FONTE, tipo_problema=tipo, prioridade=prioridade,
                racional=racional)


def escritas(ctx):
    return [c for c in ctx.gh.chamadas if c[0] in ESCRITAS]


def prs_de(ctx, ramo):
    return [p for p in ctx.gh.prs.values() if p["head"]["ref"] == ramo]


def lotes_abertos(ctx):
    """Número do lote → PR, das PRs de lote abertas."""
    return {ler_corpo_pr(p["body"]).lote: p for p in ctx.gh.prs.values()
            if p["state"] == "open" and p["head"]["ref"].startswith("revisao/lote-")}


def rotulos_de(ctx, n):
    return [r["name"] for r in ctx.gh._item(n)["labels"]]


def textos(ctx, n):
    return [c["texto"] for c in ctx.gh.comentarios if c["numero"] == n]


def cabeca(ctx, ramo):
    ctx.git.buscar()
    return ctx.git.sha(f"origin/{ramo}")


def fundir(ctx, numero_pr):
    """Faz *Merge* da PR (merge commit real) e, como o GitHub, fecha-a; devolve o evento `closed`."""
    ramo = ctx.gh.prs[numero_pr]["head"]["ref"]

    def git(*args):
        subprocess.run(["git", "-C", str(ctx.git.raiz), "-c", "user.name=joana",
                        "-c", "user.email=1+joana@users.noreply.github.com", *args], check=True, capture_output=True)

    git("fetch", "-q", "origin")
    git("checkout", "-q", "-B", "main", "origin/main")
    git("merge", "-q", "--no-ff", "-m", f"Merge {ramo}", f"origin/{ramo}")
    git("push", "-q", "origin", "main")
    ctx.git.buscar()
    ctx.gh.prs[numero_pr].update(state="closed", merged=True, merged_at="2026-12-07T12:00:00Z")
    return {"action": "closed", "pull_request": copy.deepcopy(ctx.gh.prs[numero_pr])}


def fechar(ctx, numero_pr):
    """O administrador fecha a PR sem *Merge*; devolve o evento `closed`."""
    ctx.gh.prs[numero_pr]["state"] = "closed"
    return {"action": "closed", "pull_request": copy.deepcopy(ctx.gh.prs[numero_pr])}


# ---- valores fixos ----------------------------------------------------------------

def test_tipos_e_rotulos():
    assert ORDEM_TIPOS == [
        "Por traduzir", "Brasileirismo", "Ortografia (AO90)", "Formatação (espaços/caracteres)",
        "Gralha / concordância", "Tradução incorreta ou imprecisa", "Termo não corrente em Portugal",
        "Inconsistência interna", "Desatualizado face ao Uniclass 2026-10", "Novo código Uniclass 2026-10"]
    assert [ROTULO_TIPO[t] for t in ORDEM_TIPOS] == [
        "tipo:por-traduzir", "tipo:brasileirismo", "tipo:ortografia-ao90", "tipo:formatação", "tipo:gralha",
        "tipo:tradução-incorreta", "tipo:termo-não-corrente", "tipo:inconsistência",
        "tipo:desatualizado-uniclass", "tipo:novo-código"]
    assert set(ROTULO_TIPO) == set(ORDEM_TIPOS)
    assert FONTE == "Revisão linguística v2.0 (assistida por IA)"


def test_tabelas_novas():
    assert tabelas_novas() == [
        Tabela("PC", "Propriedades e características", "PC-Propriedades", "Propriedades e características", 14),
        Tabela("RK", "Risco", "RK-Risco", "Risco", 15)]


# ---- leitura da revisão ---------------------------------------------------------

def test_ler_revisao_mini(xlsx_mini, dados_mini):
    itens = ler_revisao(xlsx_mini, dados_mini)
    titulos = {i.codigo: i for i in itens if i.tipo == "titulo"}
    novos = [i for i in itens if i.tipo == "novo"]

    assert sorted(titulos) == ["Co_20_10", "Co_20_60_99", "Pr_15_31_04_03", "Pr_20_85", "Pr_20_85_12", "SL_20_10_30"]
    assert titulos["Co_20_10"] == Item(
        "titulo", "Co_20_10", "Complexos educativos", de="Complexos de ensino", fonte=FONTE,
        tipo_problema="Tradução incorreta ou imprecisa", prioridade="Alta",
        racional="Education designa o setor, não apenas o ensino.")
    # `de` é o título da v2.0 tal como está, com o espaço a mais
    assert titulos["Pr_15_31_04_03"].de == dados_mini.termo("Pr_15_31_04_03").titulo_pt \
        == "Tijolos cerâmicos maciços "
    assert titulos["Pr_15_31_04_03"].para == "Tijolos cerâmicos maciços"

    assert [i.codigo for i in novos] == [
        "Co_20_60_10", "SL_20_20", "Pr_15_31_04_04",
        "PC_10", "PC_10_10", "PC_10_10_10", "PC_10_10_20", "PC_10_20", "PC_10_20_10",
        "RK_10", "RK_10_10", "RK_10_10_10"]
    assert novos[3] == Item("novo", "PC_10", "Dimensões", titulo_en="Dimensions", origem="uniclass", fonte=FONTE,
                            tipo_problema=NOVO, racional="")
    assert all(i.fonte == FONTE and i.autor == "" and i.autor_id is None for i in itens)
    assert all(i.origem == "uniclass" and i.titulo_en and i.prioridade == "" for i in novos)


def test_ler_revisao_procura_as_folhas_pelo_nome(tmp_path, xlsx_mini, dados_mini):
    wb = openpyxl.load_workbook(xlsx_mini)
    wb.move_sheet("RK-Risco (novo)", offset=-4)
    wb.move_sheet("Todas_Tabelas", offset=3)
    wb.create_sheet("Introdução", 0)
    wb.save(tmp_path / "baralhada.xlsx")
    assert ler_revisao(tmp_path / "baralhada.xlsx", dados_mini) == ler_revisao(xlsx_mini, dados_mini)


def test_ler_revisao_cabecalho_diferente_falha(tmp_path, xlsx_mini, dados_mini):
    wb = openpyxl.load_workbook(xlsx_mini)
    wb["Todas_Tabelas"]["I1"] = "Outra coluna"
    wb.save(tmp_path / "mudada.xlsx")
    with pytest.raises(ValueError, match="Todas_Tabelas"):
        ler_revisao(tmp_path / "mudada.xlsx", dados_mini)


def test_ler_revisao_codigo_inexistente_na_v2_falha(xlsx_mini, dados_mini):
    v2 = remove(remove(dados_mini, "Co_20_10"), "Pr_20_85")
    with pytest.raises(ValueError) as erro:
        ler_revisao(xlsx_mini, v2)
    assert "Co_20_10" in str(erro.value) and "Pr_20_85" in str(erro.value)


def test_ingleses_alterados_mini(xlsx_mini):
    assert ingleses_alterados(xlsx_mini) == [("Pr_20_85", "Timber panel products", "Wood-based panel products")]


# ---- lotes ------------------------------------------------------------------------

def test_criar_lotes_mini_pela_ordem_da_revisao(xlsx_mini, dados_mini):
    lotes = criar_lotes(ler_revisao(xlsx_mini, dados_mini), dados_mini)

    assert [(l.itens[0].tipo_problema, [i.codigo for i in l.itens]) for l in lotes] == [
        ("Brasileirismo", ["SL_20_10_30"]),
        ("Formatação (espaços/caracteres)", ["Pr_15_31_04_03"]),
        ("Gralha / concordância", ["Pr_20_85_12"]),
        ("Tradução incorreta ou imprecisa", ["Co_20_10"]),
        ("Termo não corrente em Portugal", ["Co_20_60_99"]),
        ("Desatualizado face ao Uniclass 2026-10", ["Pr_20_85"]),
        # novos códigos: Pr primeiro, depois as outras tabelas pelo nome (Complexos, Espaços/ locais), depois PC e RK
        (NOVO, ["Pr_15_31_04_04"]),
        (NOVO, ["Co_20_60_10"]),
        (NOVO, ["SL_20_20"]),
        (NOVO, ["PC_10", "PC_10_10", "PC_10_10_10", "PC_10_10_20", "PC_10_20", "PC_10_20_10"]),
        (NOVO, ["RK_10", "RK_10_10", "RK_10_10_10"]),
    ]
    assert [(l.tipo, l.lote, l.total_lotes) for l in lotes] == [("revisao", k, 11) for k in range(1, 12)]


def test_criar_lotes_corta_cada_grupo_em_blocos_de_50(dados_mini):
    pr = [titulo(f"Pr_30_{k:02d}", f"Título {k}", f"Antigo {k}") for k in range(120, 0, -1)]
    co = [titulo(f"Co_30_{k:02d}", f"Título {k}", f"Antigo {k}") for k in range(1, 4)]
    lotes = criar_lotes(co + pr, dados_mini)

    assert [len(l.itens) for l in lotes] == [50, 50, 20, 3]  # Pr primeiro; os grupos nunca se misturam
    assert [i.codigo for l in lotes[:3] for i in l.itens] == sorted(i.codigo for i in pr)
    assert {prefixo_de(i.codigo) for i in lotes[3].itens} == {"Co"}
    assert [len(l.itens) for l in criar_lotes(pr, dados_mini, max_itens=40)] == [40, 40, 40]


def test_racional_longo_parte_o_lote(dados_mini):
    itens = [titulo(f"Pr_30_{k:02d}", f"Título revisto {k}", f"Título {k}", racional="r" * 2000)
             for k in range(1, 51)]
    assert len(corpo_pr(Registo("revisao", itens, lote=1, total_lotes=1))) > 60_000

    lotes = criar_lotes(itens, dados_mini)

    assert len(lotes) > 1
    assert all(len(corpo_pr(l)) <= 60_000 for l in lotes)
    assert [i for l in lotes for i in l.itens] == itens  # todas, uma vez, pela mesma ordem
    assert [(l.lote, l.total_lotes) for l in lotes] == [(k, len(lotes)) for k in range(1, len(lotes) + 1)]
    assert all(ler_corpo_pr(corpo_pr(l)).itens[0].racional == "r" * 2000 for l in lotes)  # o registo guarda tudo


def test_proposta_que_nao_cabe_sozinha_falha(dados_mini):
    with pytest.raises(ValueError, match="Pr_30_01"):
        criar_lotes([titulo("Pr_30_01", "Novo", "Antigo", racional="r" * 70_000)], dados_mini)


def test_tipo_ou_tabela_desconhecidos_falham(dados_mini):
    with pytest.raises(ValueError, match="Outro problema"):
        criar_lotes([titulo("Pr_30_01", "Novo", "Antigo", tipo="Outro problema")], dados_mini)
    with pytest.raises(ValueError, match="Xx"):
        criar_lotes([titulo("Xx_30_01", "Novo", "Antigo")], dados_mini)


def test_lotes_ida_e_volta(tmp_path, xlsx_mini, dados_mini):
    lotes = criar_lotes(ler_revisao(xlsx_mini, dados_mini), dados_mini)
    pasta = tmp_path / "lotes"
    pasta.mkdir()
    (pasta / "099.json").write_text("{}", encoding="utf-8")  # de uma montagem anterior: é apagado

    gravar_lotes(lotes, pasta)

    assert sorted(f.name for f in pasta.iterdir()) == [f"{k:03d}.json" for k in range(1, 12)]
    assert json.loads((pasta / "010.json").read_text(encoding="utf-8")) == asdict(lotes[9])
    assert "Dimensões" in (pasta / "010.json").read_text(encoding="utf-8")  # UTF-8, sem escapes
    assert ler_lotes(pasta) == lotes


def test_ler_lotes_sem_pasta_falha(tmp_path):
    with pytest.raises(ValueError, match="lotes"):
        ler_lotes(tmp_path / "nada")


def test_titulo_e_rotulos_do_lote(dados_mini):
    nomes = {"Pr": "Produtos", "PC": "Propriedades e características"}
    varios = Registo("revisao", [
        titulo("Pr_30_01", "A", "a", tipo="Gralha / concordância", prioridade="Baixa"),
        titulo("Pr_30_02", "B", "b", tipo="Gralha / concordância", prioridade="Média"),
    ], lote=7, total_lotes=160)
    assert titulo_lote(varios, nomes) == \
        "Revisão v2.0 · lote 007/160 · Produtos · Gralha / concordância (2 propostas)"
    assert rotulos_lote(varios) == ["revisão-v2.0", "tabela:Pr", "tipo:gralha", "prioridade:média"]

    um = Registo("revisao", [Item("novo", "PC_10", "Dimensões", titulo_en="Dimensions", origem="uniclass",
                                  fonte=FONTE, tipo_problema=NOVO)], lote=158, total_lotes=160)
    assert titulo_lote(um, nomes) == \
        "Revisão v2.0 · lote 158/160 · Propriedades e características · Novo código Uniclass 2026-10 (1 proposta)"
    assert rotulos_lote(um) == ["revisão-v2.0", "tabela:PC", "tipo:novo-código"]  # sem prioridade

    alta = Registo("revisao", [titulo("Pr_30_01", "A", "a", prioridade="Baixa"),
                               titulo("Pr_30_02", "B", "b", prioridade="Alta")], lote=1, total_lotes=1)
    assert rotulos_lote(alta)[-1] == "prioridade:alta"


def test_proximos_lotes(xlsx_mini, dados_mini):
    lotes = criar_lotes(ler_revisao(xlsx_mini, dados_mini), dados_mini)
    # os lotes de PC e RK esperam até as tabelas existirem em main (Merge da PR estrutural)
    assert [l.lote for l in proximos_lotes(lotes, {2, 5}, dados_mini)] == [1, 3, 4, 6, 7, 8, 9]
    com_novas = copy.deepcopy(dados_mini)
    com_novas.metadados += tabelas_novas()
    assert [l.lote for l in proximos_lotes(lotes, {2, 5}, com_novas)] == [1, 3, 4, 6, 7, 8, 9, 10, 11]
    assert ramo_lote(7) == "revisao/lote-007"


# ---- dados reais ------------------------------------------------------------------

@cache
def _reais(fontes: Path):
    v2 = importar_v2(fontes / "Tabelas.SECClasS.V2.0.xlsx")
    return v2, ler_revisao(fontes / XLSX_REVISAO, v2)


@pytest.mark.dados_reais
def test_contagens_reais(fontes):
    v2, itens = _reais(fontes)
    titulos = [i for i in itens if i.tipo == "titulo"]
    assert len(titulos) == 7527
    assert Counter(i.prioridade for i in titulos) == Counter({"Alta": 5361, "Média": 1584, "Baixa": 582})
    atuais = {t.codigo: t.titulo_pt for ts in v2.tabelas.values() for t in ts}
    assert all(i.de == atuais[i.codigo] and i.para != i.de for i in titulos)  # `de` tal como está na v2.0

    wb = openpyxl.load_workbook(fontes / XLSX_REVISAO, read_only=True)
    try:
        NOVOS_POR_PREFIXO = Counter(prefixo_de(linha[1]) for linha in
                                    wb["Novos_Uniclass_2026-10"].iter_rows(min_row=2, values_only=True) if linha[1])
    finally:
        wb.close()
    assert sum(NOVOS_POR_PREFIXO.values()) == 194
    assert Counter(prefixo_de(i.codigo) for i in itens if i.tipo == "novo") == \
        Counter({"PC": 1317, "RK": 302}) + NOVOS_POR_PREFIXO
    assert all(i.fonte == FONTE and i.autor == "" for i in itens)
    assert len(ingleses_alterados(fontes / XLSX_REVISAO)) == 61


@pytest.mark.dados_reais
def test_lotes_reais(fontes):
    v2, itens = _reais(fontes)
    lotes = criar_lotes(itens, v2)

    assert sorted(i.codigo for l in lotes for i in l.itens) == sorted(i.codigo for i in itens)  # cada uma, uma vez
    assert max(len(l.itens) for l in lotes) <= 50 and max(len(corpo_pr(l)) for l in lotes) <= 60_000
    assert [(l.lote, l.total_lotes) for l in lotes] == [(k, len(lotes)) for k in range(1, len(lotes) + 1)]
    vistos = {t.codigo for ts in v2.tabelas.values() for t in ts}
    for l in lotes:  # pais antes dos filhos (no mesmo lote, mais acima, ou num lote anterior)
        for i in l.itens:
            if i.tipo == "novo":
                assert pai(i.codigo) in vistos or segmentos(i.codigo) == 2
                vistos.add(i.codigo)
    assert lotes[0].itens[0].tipo_problema == "Por traduzir" and prefixo_de(lotes[0].itens[0].codigo) == "Pr"
    chaves = [(ORDEM_TIPOS.index(l.itens[0].tipo_problema), prefixo_de(l.itens[0].codigo)) for l in lotes]
    assert [t for t, _ in chaves] == sorted(t for t, _ in chaves)
    # novos códigos: Pr, depois as outras tabelas pelo nome (Actividades, Agentes, CAD, …), depois PC e RK
    assert list(dict.fromkeys(p for t, p in chaves if ORDEM_TIPOS[t] == NOVO)) == \
        ["Pr", "Ac", "Ro", "Zz", "Co", "EF", "En", "SL", "FI", "PM", "Ss", "PC", "RK"]
    nomes = {m.prefixo: m.nome for m in v2.metadados + tabelas_novas()}
    for l in lotes:  # cada lote tem um só tipo e uma só tabela, e todos os rótulos são conhecidos
        assert len({(i.tipo_problema, prefixo_de(i.codigo)) for i in l.itens}) == 1
        assert len(titulo_lote(l, nomes)) <= 256
        assert set(rotulos_lote(l)) <= {"revisão-v2.0", *ROTULO_TIPO.values(), *(f"tabela:{p}" for p in nomes),
                                        "prioridade:alta", "prioridade:média", "prioridade:baixa"}


@pytest.mark.dados_reais
def test_lotes_pc_rk_reais_validam_por_ordem(fontes):
    # depois do Merge da PR estrutural, cada lote de PC e RK, fundido por ordem, passa a validação; inclui os
    # 37 códigos PC com 5 grupos de dois dígitos (lotes 230, 235, 239, 241, 249 e 250)
    v2, itens = _reais(fontes)
    base = aplicar(registo_estrutural(), v2).dados
    verificados = []
    for lote in criar_lotes(itens, v2):
        if prefixo_de(lote.itens[0].codigo) not in ("PC", "RK"):
            continue
        ap = aplicar(lote, base)
        assert ap.erros == [] and validar_alteracoes(base, ap.dados) == [], lote.lote
        assert all(i.estado == "proposta" for i in ap.registo.itens)
        base = ap.dados
        verificados.append(lote.lote)
    assert {230, 235, 239, 241, 249, 250} <= set(verificados) and len(verificados) == 34
    assert sum(len(t.codigo.split("_")) == 6 for t in base.tabelas["PC"]) == 37


# ---- bot: importação e fila ---------------------------------------------------------

def test_fila_parada_antes_de_importar(ctx, mini_revisao):
    forjado = corpo_pr(Registo("revisao", [titulo("Pr_15", "Forjado", "Produtos de cerâmica")], lote=1, total_lotes=1))
    humana = ctx.gh.registar_pr(60, "Revisão v2.0 · lote 001/011", forjado, "revisao/lote-001", "maria", 33)
    humana["labels"] = [{"name": "revisão-v2.0"}]
    ctx.gh.registar_pr(61, "Lote", forjado, "revisao/lote-001", "maria", 33, repo_cabeca="maria/secclass")
    # uma PR do bot sem registo de lote, só com o rótulo, também não conta
    n = ctx.gh.criar_pr("Outra", "outra", "Sem registo.")
    ctx.gh.prs[n]["labels"] = [{"name": "revisão-v2.0"}]
    ctx.gh.chamadas.clear()

    encher_fila(ctx)

    assert escritas(ctx) == []
    assert len(ctx.gh.prs) == 3


def test_importar_sem_lotes_falha_sem_escrever(ctx, tmp_path, xlsx_mini):
    with pytest.raises(ValueError, match="lotes"):
        importar(ctx, tmp_path / "nada", xlsx_mini)
    assert escritas(ctx) == []


def test_importar_e_fila(ctx, mini_revisao):
    _, pasta = mini_revisao
    importar(ctx)  # os caminhos por omissão, relativos à raiz do repositório

    [estr] = prs_de(ctx, RAMO_ESTRUTURAL)
    assert estr["title"] == "Criar tabelas PC – Propriedades e características e RK – Risco"
    assert rotulos_de(ctx, estr["number"]) == ["estrutural", "revisão-v2.0"]
    reg = ler_corpo_pr(estr["body"])
    assert (reg.tipo, reg.itens, reg.tabelas_novas) == ("estrutural", [], [asdict(t) for t in tabelas_novas()])
    sha = cabeca(ctx, RAMO_ESTRUTURAL)
    assert ctx.gh.estados[sha][0] == "success"
    assert [m.prefixo for m in ctx.git.ler_dados(sha).metadados] == ["Co", "SL", "Pr", "PC", "RK"]

    [issue] = ctx.gh.issues.values()
    assert issue["title"] == "Títulos ingleses alterados no Uniclass 2026-10 (1)"
    assert [r["name"] for r in issue["labels"]] == ["estrutural"]
    assert "| Pr_20_85 | Timber panel products | Wood-based panel products |" in issue["body"]

    # os lotes 1-9 abrem; os de PC e RK (10 e 11) esperam pelo Merge da PR estrutural
    abertos = lotes_abertos(ctx)
    assert sorted(abertos) == list(range(1, 10))
    um = abertos[1]
    assert um["head"]["ref"] == "revisao/lote-001"
    assert um["title"] == "Revisão v2.0 · lote 001/011 · Espaços/ locais · Brasileirismo (1 proposta)"
    assert rotulos_de(ctx, um["number"]) == ["revisão-v2.0", "tabela:SL", "tipo:brasileirismo", "prioridade:baixa"]
    assert abertos[7]["title"] == \
        "Revisão v2.0 · lote 007/011 · Produtos · Novo código Uniclass 2026-10 (1 proposta)"
    assert rotulos_de(ctx, abertos[7]["number"]) == ["revisão-v2.0", "tabela:Pr", "tipo:novo-código"]
    for n, pr in abertos.items():
        assert ler_corpo_pr(pr["body"]) == ler_lotes(pasta)[n - 1]
        assert ctx.gh.estados[cabeca(ctx, ramo_lote(n))][0] == "success"
    # o commit do bot não credita ninguém (a revisão não tem autor no GitHub)
    assert "Co-authored-by" not in subprocess.run(
        ["git", "-C", str(ctx.git.raiz), "log", "-1", "--format=%B", "origin/revisao/lote-001"],
        check=True, capture_output=True, text=True).stdout

    # repetir não abre nada de novo nem escreve nada
    ctx.gh.chamadas.clear()
    importar(ctx)
    encher_fila(ctx)
    assert escritas(ctx) == []


def test_fechar_lote_abre_o_seguinte(ctx, mini_revisao):
    importar(ctx)
    [estr] = prs_de(ctx, RAMO_ESTRUTURAL)
    tratar_pr_fechado(ctx, fundir(ctx, estr["number"]))
    assert sorted(lotes_abertos(ctx)) == list(range(1, 10))  # a PR estrutural não é um lote
    encher_fila(ctx)  # o push para main, depois do Merge da PR estrutural

    abertos = lotes_abertos(ctx)
    assert sorted(abertos) == list(range(1, 11))
    pc = abertos[10]
    assert pc["title"].startswith("Revisão v2.0 · lote 010/011 · Propriedades e características · ")
    assert ctx.gh.estados[cabeca(ctx, ramo_lote(10))][0] == "success"

    tratar_pr_fechado(ctx, fechar(ctx, abertos[1]["number"]))  # fechado sem Merge: não volta a abrir
    assert sorted(lotes_abertos(ctx)) == list(range(2, 12))
    tratar_pr_fechado(ctx, fundir(ctx, abertos[2]["number"]))
    assert sorted(lotes_abertos(ctx)) == list(range(3, 12))  # já não há lotes por abrir
    assert all(len(prs_de(ctx, ramo_lote(n))) == 1 for n in range(1, 12))


def test_fila_nunca_passa_de_10(ctx, repo_git, dados_mini):
    montar_revisao(repo_git, dados_mini, max_itens=1)  # 18 lotes
    importar(ctx)
    assert sorted(lotes_abertos(ctx)) == list(range(1, 10))
    [estr] = prs_de(ctx, RAMO_ESTRUTURAL)
    fundir(ctx, estr["number"])

    maximo = 0
    for _ in range(3):
        encher_fila(ctx)
        maximo = max(maximo, len(lotes_abertos(ctx)))
    assert sorted(lotes_abertos(ctx)) == list(range(1, 11))
    for _ in range(9):
        primeiro = min(lotes_abertos(ctx))
        tratar_pr_fechado(ctx, fechar(ctx, lotes_abertos(ctx)[primeiro]["number"]))
        maximo = max(maximo, len(lotes_abertos(ctx)))
        encher_fila(ctx)
        maximo = max(maximo, len(lotes_abertos(ctx)))

    assert maximo == 10
    assert sorted(lotes_abertos(ctx)) == list(range(10, 19))
    assert all(len(prs_de(ctx, ramo_lote(n))) == 1 for n in range(1, 19))


def test_rotulagem_falhada_nao_reabre_o_lote(ctx, mini_revisao, monkeypatch):
    original = ctx.gh.rotular

    def falha_no_primeiro_lote(n, rotulos):
        if n in ctx.gh.prs and ctx.gh.prs[n]["head"]["ref"] == "revisao/lote-001":
            raise RuntimeError("GitHub indisponível")
        original(n, rotulos)

    monkeypatch.setattr(ctx.gh, "rotular", falha_no_primeiro_lote)
    with pytest.raises(RuntimeError):
        importar(ctx)
    [um] = prs_de(ctx, "revisao/lote-001")
    assert rotulos_de(ctx, um["number"]) == []

    monkeypatch.setattr(ctx.gh, "rotular", original)
    encher_fila(ctx)  # o push seguinte: o lote 1 conta pelo registo e pelo ramo, não pelos rótulos

    assert len(prs_de(ctx, "revisao/lote-001")) == 1
    assert sorted(lotes_abertos(ctx)) == list(range(1, 10))
    atualizar_abertos(ctx)  # e a atualização repõe os rótulos em falta
    assert rotulos_de(ctx, um["number"]) == ["revisão-v2.0", "tabela:SL", "tipo:brasileirismo", "prioridade:baixa"]
    assert rotulos_de(ctx, prs_de(ctx, RAMO_ESTRUTURAL)[0]["number"]) == ["estrutural", "revisão-v2.0"]
    assert textos(ctx, um["number"]) == []


def test_lote_com_corpo_crlf_continua_a_contar_e_e_reparado(ctx, mini_revisao):
    """Um corpo gravado pelo editor web (`\\r\\n`) não tira o lote da fila: sem isto, `encher_fila` deixava de o contar
    e tentava abrir de novo o mesmo ramo (422 no GitHub) em todas as execuções."""
    importar(ctx)
    um = lotes_abertos(ctx)[1]
    um["body"] = um["body"].replace("\n", "\r\n")
    ctx.gh.chamadas.clear()

    encher_fila(ctx)
    assert [c for c in ctx.gh.chamadas if c[0] == "criar_pr"] == []
    assert sorted(lotes_abertos(ctx)) == list(range(1, 10))

    atualizar_abertos(ctx)  # a sincronização seguinte volta a gravar o corpo, com `\n`
    assert "\r" not in ctx.gh.prs[um["number"]]["body"]
    assert ler_corpo_pr(ctx.gh.prs[um["number"]]["body"]).lote == 1


# ---- §6.11: a validação indica o lote do código-pai em falta ------------------------------------------

def _lotes_pai_e_filho(pasta=None):
    """Lote 1 com um código novo; lote 2 com um filho dele. Gravados em `pasta` (a `importacao/lotes` do repositório)."""
    def novo(codigo, pt, en):
        return Item("novo", codigo, pt, titulo_en=en, origem="uniclass", fonte=FONTE, tipo_problema=NOVO)
    lotes = [Registo("revisao", [novo("Pr_15_31_77", "Blocos", "Blocks")], lote=1, total_lotes=2),
             Registo("revisao", [novo("Pr_15_31_77_10", "Blocos de vidro", "Glass blocks")], lote=2, total_lotes=2)]
    if pasta is not None:
        gravar_lotes(lotes, pasta)
    return lotes


PAI_NO_LOTE_1 = ("[pai-inexistente] O código Pr_15_31_77_10 não tem o código-pai Pr_15_31_77 "
                 "(o código-pai está no lote 001).")


def test_lote_com_o_filho_antes_do_pai_indica_o_lote_do_pai(ctx):
    lotes = _lotes_pai_e_filho(ctx.git.raiz / "importacao" / "lotes")

    n = sincronizar(ctx, None, ramo_lote(2), "Lote 2", lotes[1])

    assert ctx.gh.estados[cabeca(ctx, ramo_lote(2))] == ("failure", PAI_NO_LOTE_1)
    [comentario] = textos(ctx, n)
    assert PAI_NO_LOTE_1 in comentario


def test_sem_pasta_de_lotes_a_mensagem_fica_sem_o_lote(ctx):
    lotes = _lotes_pai_e_filho()  # o repositório não tem importacao/lotes/

    sincronizar(ctx, None, ramo_lote(2), "Lote 2", lotes[1])

    estado, descricao = ctx.gh.estados[cabeca(ctx, ramo_lote(2))]
    assert (estado, descricao) == ("failure", "[pai-inexistente] O código Pr_15_31_77_10 não tem o código-pai "
                                              "Pr_15_31_77.")
