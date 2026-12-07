"""Revisão linguística da v2.0: leitura do Excel da revisão, lotes de propostas e escolha dos lotes a abrir.

Os lotes calculam-se uma vez (`criar_lotes` + `gravar_lotes`, na montagem do repositório) e ficam em
`importacao/lotes/NNN.json`; o bot abre-os como pull requests, por ordem e poucos de cada vez
(`bot.importar` e `bot.encher_fila`). Aqui só há lógica pura: nada fala com o GitHub nem com o git.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import openpyxl

from secclass.dados import Dados, Tabela, prefixo_de
from secclass.registo import Item, Registo, corpo_pr

FONTE = "Revisão linguística v2.0 (assistida por IA)"
ROTULO_REVISAO = "revisão-v2.0"
RAMO_ESTRUTURAL = "revisao/estrutural-pc-rk"
TITULO_ESTRUTURAL = "Criar tabelas PC – Propriedades e características e RK – Risco"
NOVO_CODIGO = "Novo código Uniclass 2026-10"

# a «Sugestão de sequência de trabalho» da própria revisão (folha «Visão geral»)
ORDEM_TIPOS = [
    "Por traduzir", "Brasileirismo", "Ortografia (AO90)", "Formatação (espaços/caracteres)",
    "Gralha / concordância",
    "Tradução incorreta ou imprecisa", "Termo não corrente em Portugal", "Inconsistência interna",
    "Desatualizado face ao Uniclass 2026-10", NOVO_CODIGO,
]
ROTULO_TIPO = {
    "Por traduzir": "tipo:por-traduzir",
    "Brasileirismo": "tipo:brasileirismo",
    "Ortografia (AO90)": "tipo:ortografia-ao90",
    "Formatação (espaços/caracteres)": "tipo:formatação",
    "Gralha / concordância": "tipo:gralha",
    "Tradução incorreta ou imprecisa": "tipo:tradução-incorreta",
    "Termo não corrente em Portugal": "tipo:termo-não-corrente",
    "Inconsistência interna": "tipo:inconsistência",
    "Desatualizado face ao Uniclass 2026-10": "tipo:desatualizado-uniclass",
    NOVO_CODIGO: "tipo:novo-código",
}
_PRIORIDADES = ["Alta", "Média", "Baixa"]  # da mais alta para a mais baixa

# as folhas procuram-se pelo nome (a ordem e as outras folhas variam), e o cabeçalho confirma as colunas
_TITULOS = "Todas_Tabelas"
_CABECALHO_TITULOS = (
    "Tabela", "Codigo", "Titulo SECClasS", "Nível", "Titulo Uniclass", "Comentário?", "Tipo de problema",
    "Prioridade", "Proposta de revisão", "Racional", "Título Uniclass 2026-10", "Estado face ao Uniclass 2026-10",
)
_NOVOS = ["Novos_Uniclass_2026-10", "PC-Propriedades (novo)", "RK-Risco (novo)"]
_CABECALHO_NOVOS = ("Tabela", "Código", "Nível", "Título Uniclass 2026-10", "Proposta de título SECClasS", "Notas")
_INGLES_ALTERADO = "Título inglês alterado"


def tabelas_novas() -> list[Tabela]:
    return [
        Tabela("PC", "Propriedades e características", "PC-Propriedades", "Propriedades e características", 14),
        Tabela("RK", "Risco", "RK-Risco", "Risco", 15),
    ]


def registo_estrutural() -> Registo:
    """O registo da PR que cria as tabelas PC e RK (vazias)."""
    return Registo("estrutural", [], tabelas_novas=[asdict(t) for t in tabelas_novas()])


def ramo_lote(n: int) -> str:
    return f"revisao/lote-{n:03d}"


# ---- leitura do Excel da revisão ----------------------------------------------------

def _texto(valor) -> str:
    return "" if valor is None else str(valor)


def _linhas(wb, folha: str, cabecalho: tuple[str, ...]) -> list[tuple]:
    """As linhas de dados de `folha`, depois de confirmar que o cabeçalho é o esperado."""
    if folha not in wb.sheetnames:
        raise ValueError(f"O ficheiro da revisão não tem a folha «{folha}».")
    n = len(cabecalho)
    linhas = [tuple(l) + (None,) * (n - len(l)) for l in wb[folha].iter_rows(max_col=n, values_only=True)]
    if not linhas or tuple(_texto(c) for c in linhas[0][:n]) != cabecalho:
        raise ValueError(f"A folha «{folha}» do ficheiro da revisão não tem o cabeçalho esperado: "
                         f"{', '.join(cabecalho)}.")
    return linhas[1:]


def ler_revisao(xlsx: Path, v2: Dados) -> list[Item]:
    """As propostas da revisão: uma por título comentado (com proposta) e uma por código novo.

    O título atual (`de`) é o da v2.0, tal como está (com eventuais espaços a mais); um título comentado
    cujo código não exista na v2.0 é um erro.
    """
    indice = {t.codigo: t for termos in v2.tabelas.values() for t in termos}
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    try:
        itens: list[Item] = []
        em_falta: list[str] = []
        for l in _linhas(wb, _TITULOS, _CABECALHO_TITULOS):
            codigo, proposta = _texto(l[1]), _texto(l[8])
            if not codigo or not proposta:
                continue
            termo = indice.get(codigo)
            if termo is None:
                em_falta.append(codigo)
                continue
            itens.append(Item("titulo", codigo, proposta, de=termo.titulo_pt, fonte=FONTE,
                              tipo_problema=_texto(l[6]), prioridade=_texto(l[7]), racional=_texto(l[9])))
        if em_falta:
            raise ValueError("A revisão propõe títulos para códigos que não existem na v2.0: "
                             f"{', '.join(em_falta)}.")
        for folha in _NOVOS:
            for l in _linhas(wb, folha, _CABECALHO_NOVOS):
                codigo = _texto(l[1])
                if codigo:
                    itens.append(Item("novo", codigo, _texto(l[4]), titulo_en=_texto(l[3]), origem="uniclass",
                                      fonte=FONTE, tipo_problema=NOVO_CODIGO, racional=_texto(l[5])))
        return itens
    finally:
        wb.close()


def ingleses_alterados(xlsx: Path) -> list[tuple[str, str, str]]:
    """`(código, título inglês atual, título inglês no Uniclass 2026-10)` dos títulos ingleses alterados."""
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    try:
        return [(_texto(l[1]), _texto(l[4]), _texto(l[10])) for l in _linhas(wb, _TITULOS, _CABECALHO_TITULOS)
                if _texto(l[11]) == _INGLES_ALTERADO]
    finally:
        wb.close()


def _celula(texto: str) -> str:
    return " ".join(texto.split("\n")).replace("|", "\\|").replace("<", "&lt;")


def titulo_ingleses(linhas: list[tuple[str, str, str]]) -> str:
    return f"Títulos ingleses alterados no Uniclass 2026-10 ({len(linhas)})"


def corpo_ingleses(linhas: list[tuple[str, str, str]]) -> str:
    """Corpo da issue de acompanhamento dos títulos ingleses alterados no Uniclass 2026-10."""
    tabela = [f"| {_celula(c)} | {_celula(atual)} | {_celula(novo)} |" for c, atual, novo in linhas]
    return "\n".join([
        "O Uniclass 2026-10 alterou o título inglês dos códigos abaixo. As sugestões não podem alterar o título "
        "inglês, por isso esta atualização fica para uma alteração estrutural feita por um administrador "
        "(rótulo `estrutural`). Quando a revisão linguística também propõe um novo título em português para "
        "estes códigos, essa proposta está nos lotes da revisão.",
        "",
        "| Código | Título inglês atual | Título inglês no Uniclass 2026-10 |",
        "|---|---|---|",
        *tabela,
    ]) + "\n"


# ---- lotes ------------------------------------------------------------------------------

def _ordem_tabelas(v2: Dados) -> list[str]:
    """`Pr` primeiro, depois as outras tabelas existentes pelo nome, depois as novas (PC, RK)."""
    novas = [t.prefixo for t in tabelas_novas()]
    outras = sorted((m for m in v2.metadados if m.prefixo != "Pr" and m.prefixo not in novas), key=lambda m: m.nome)
    return ["Pr", *(m.prefixo for m in outras), *novas]


def _partir(itens: list[Item], max_corpo: int, pior: int) -> list[list[Item]]:
    """Divide `itens` ao meio até o corpo da PR de cada parte caber em `max_corpo` caracteres."""
    if len(corpo_pr(Registo("revisao", itens, lote=pior, total_lotes=pior))) <= max_corpo:
        return [itens]
    if len(itens) == 1:
        raise ValueError(f"A proposta para {itens[0].codigo} não cabe sozinha no corpo de uma pull request "
                         f"({max_corpo} caracteres).")
    meio = (len(itens) + 1) // 2
    return _partir(itens[:meio], max_corpo, pior) + _partir(itens[meio:], max_corpo, pior)


def criar_lotes(itens: list[Item], v2: Dados, max_itens: int = 50, max_corpo: int = 60_000) -> list[Registo]:
    """Agrupa as propostas por tipo de problema (na ordem da revisão) e por tabela, e corta cada grupo em lotes.

    Cada lote tem no máximo `max_itens` propostas, ordenadas pelo código (os pais vêm antes dos filhos), e o
    corpo da sua PR tem no máximo `max_corpo` caracteres. Os lotes são numerados de 1 a N, pela ordem.
    """
    tabelas = {p: k for k, p in enumerate(_ordem_tabelas(v2))}
    tipos = {t: k for k, t in enumerate(ORDEM_TIPOS)}
    tipos_desconhecidos = sorted({i.tipo_problema for i in itens} - set(tipos))
    if tipos_desconhecidos:
        raise ValueError(f"Tipos de problema desconhecidos: {', '.join(tipos_desconhecidos)}.")
    tabelas_desconhecidas = sorted({prefixo_de(i.codigo) for i in itens} - set(tabelas))
    if tabelas_desconhecidas:
        raise ValueError(f"Propostas para tabelas desconhecidas: {', '.join(tabelas_desconhecidas)}.")

    grupos: dict[tuple[int, int], list[Item]] = defaultdict(list)
    for i in itens:
        grupos[(tipos[i.tipo_problema], tabelas[prefixo_de(i.codigo)])].append(i)
    # o número de um lote nunca passa do número de propostas: medir com ele é medir o pior caso
    pior = len(itens)
    partes: list[list[Item]] = []
    for chave in sorted(grupos):
        grupo = sorted(grupos[chave], key=lambda i: i.codigo)
        for k in range(0, len(grupo), max_itens):
            partes += _partir(grupo[k:k + max_itens], max_corpo, pior)
    return [Registo("revisao", p, lote=k, total_lotes=len(partes)) for k, p in enumerate(partes, 1)]


def gravar_lotes(lotes: list[Registo], pasta: Path) -> None:
    """Grava cada lote em `pasta/NNN.json` (o registo em JSON); os lotes que já lá estavam são apagados."""
    pasta.mkdir(parents=True, exist_ok=True)
    for antigo in pasta.glob("*.json"):
        antigo.unlink()
    for lote in lotes:
        texto = json.dumps(asdict(lote), ensure_ascii=False, indent=1) + "\n"
        (pasta / f"{lote.lote:03d}.json").write_bytes(texto.encode("utf-8"))


def ler_lotes(pasta: Path) -> list[Registo]:
    if not pasta.is_dir():
        raise ValueError(f"Não existe a pasta dos lotes da revisão: {pasta}.")
    lotes = []
    for f in pasta.glob("*.json"):
        dados = json.loads(f.read_bytes().decode("utf-8"))
        itens = [Item(**i) for i in dados.pop("itens")]
        lotes.append(Registo(itens=itens, **dados))
    return sorted(lotes, key=lambda l: l.lote)


# ---- PRs de lote ------------------------------------------------------------------------

def nomes_tabelas(d: Dados) -> dict[str, str]:
    """Prefixo → nome da tabela, para os títulos das PRs (as de `d` e as tabelas novas da revisão)."""
    return {t.prefixo: t.nome for t in [*tabelas_novas(), *d.metadados]}


def titulo_lote(r: Registo, nomes: dict[str, str]) -> str:
    """O título da PR do lote (cada lote é de uma só tabela e de um só tipo de problema)."""
    prefixo = prefixo_de(r.itens[0].codigo)
    k = len(r.itens)
    return (f"Revisão v2.0 · lote {r.lote:03d}/{r.total_lotes:03d} · {nomes.get(prefixo, prefixo)} · "
            f"{r.itens[0].tipo_problema} ({k} {'proposta' if k == 1 else 'propostas'})")


def _unicos(valores) -> list:
    return list(dict.fromkeys(valores))


def rotulos_lote(r: Registo) -> list[str]:
    """`revisão-v2.0`, a tabela, o tipo de problema e a prioridade mais alta (se houver) do lote.

    Calculados com todas as propostas do lote, mesmo as entretanto rejeitadas: assim não mudam.
    """
    tabelas = [f"tabela:{p}" for p in _unicos(prefixo_de(i.codigo) for i in r.itens)]
    tipos = [ROTULO_TIPO[t] for t in _unicos(i.tipo_problema for i in r.itens) if t in ROTULO_TIPO]
    presentes = {i.prioridade for i in r.itens}
    prioridade = next((p for p in _PRIORIDADES if p in presentes), None)
    return [ROTULO_REVISAO, *tabelas, *tipos, *([f"prioridade:{prioridade.lower()}"] if prioridade else [])]


def proximos_lotes(lotes: list[Registo], usados: set[int], main: Dados) -> list[Registo]:
    """Os lotes que ainda não foram abertos, pela ordem.

    Um lote de uma tabela que ainda não existe em `main` (PC e RK, antes do Merge da PR estrutural) espera:
    aberto antes disso, o ramo não teria nenhuma alteração.
    """
    return [l for l in sorted(lotes, key=lambda l: l.lote) if l.lote not in usados
            and all(main.metadado(prefixo_de(i.codigo)) is not None for i in l.itens)]
