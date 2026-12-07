"""Publicação de versões: entrada do histórico, alterações desde a versão anterior e ficheiros da release.

Funções puras sobre `Dados` e PRs (dicionários da API do GitHub); a ligação ao GitHub e ao git está em `bot.py`.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from secclass.dados import Dados
from secclass.excel import _escrever, gerar_csv, gerar_excel
from secclass.registo import Registo, ler_corpo_pr, registo_oculto

MESES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro",
         "Novembro", "Dezembro"]
TITULO = "título"
NOVO = "novo código"
SEM_ATRIBUICAO = "—"
MAX_PREVIA = 200
MAX_CORPO = 60_000
_MARGEM_BOT = 500  # o bot acrescenta marcas ao corpo (impressão dos erros)
_APLICADAS = ("proposta", "alterada")
_MAX_CODIGOS = 20
_CABECALHO = ["Tabela", "Código", "Tipo", "Antes", "Depois", "Título EN", "Proposto por", "Aprovado por", "PR"]


@dataclass
class Atribuicao:
    autor: str
    fonte: str
    aprovado_por: str
    pr: int


@dataclass
class Alteracao:
    prefixo: str
    tabela: str
    codigo: str
    tipo: str
    antes: str
    depois: str
    titulo_en: str
    proponente: str
    aprovado_por: str
    pr: int | None


# ---- versões ----------------------------------------------------------------------

def numeros_versao(versao: str) -> tuple[int, ...]:
    """`"2.10"` → `(2, 10)`, para comparar versões como números (2.10 é posterior a 2.9)."""
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", versao or ""):
        raise ValueError(f"A versão «{versao}» é inválida: use números separados por pontos, por exemplo 2.1.")
    return tuple(int(p) for p in versao.split("."))


def proxima_versao(atual: str) -> str:
    """A versão menor seguinte: `"2.0"` → `"2.1"`, `"2.9"` → `"2.10"`."""
    n = numeros_versao(atual)
    return f"{n[0]}.{(n[1] if len(n) > 1 else 0) + 1}"


def data_utc(iso: str) -> str:
    """Uma data ISO 8601 com fuso (`git log --format=%cI`) no formato UTC do GitHub (`…Z`), comparável como texto."""
    instante = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return instante.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mes(hoje: date) -> str:
    return f"{MESES[hoje.month - 1]} {hoje.year}"


def _contagens(d: Dados) -> str:
    """O fim da entrada do histórico: tabelas e termos, uma linha por tabela (ordenadas por nome)."""
    contagens = [(m, len(d.tabelas.get(m.prefixo, []))) for m in sorted(d.metadados, key=lambda m: m.nome)]
    linhas = [f"Tabelas ({len(contagens)} tabelas, {sum(n for _, n in contagens)} termos) : "]
    return "\n".join(linhas + [f"{m.prefixo} - {m.nome} - {n} termos" for m, n in contagens])


def _cabecalho(versao: str) -> str:
    return f"Versão {versao} - "


def entrada_historico(d: Dados, versao: str, notas: str, hoje: date) -> str:
    """A entrada do `HISTORICO.md` no estilo da v2.0: notas, depois as contagens por tabela (ordenadas por nome)."""
    linhas = [f"{_cabecalho(versao)}{_mes(hoje)}"]
    for linha in notas.splitlines():
        linha = linha.strip()
        if linha:
            linhas.append(linha if linha.startswith("- ") else f"- {linha}")
    return "\n".join(linhas) + "\n\n" + _contagens(d)


def preparar_versao(d: Dados, versao: str, notas: str, hoje: date) -> Dados:
    """Os dados da versão: `adicionado` dos termos nacionais novos, entrada do histórico e `VERSAO`.

    Se o histórico já começar por esta versão (fundida sem ter sido lançada), a entrada é substituída, e sem
    notas novas mantém as notas que tinha.
    """
    novo = copy.deepcopy(d)
    mes = _mes(hoje)
    for prefixo, termos in novo.tabelas.items():
        novo.tabelas[prefixo] = [replace(t, adicionado=mes) if t.origem == "secclass" and not t.adicionado else t
                                 for t in termos]
    repetida = bool(novo.historico) and novo.historico[0].startswith(_cabecalho(versao))
    if repetida and not notas.strip():
        notas = "\n".join(novo.historico[0].split("\n\n", 1)[0].splitlines()[1:])
    novo.historico = [entrada_historico(novo, versao, notas, hoje)] + novo.historico[1 if repetida else 0:]
    novo.versao = versao
    return novo


def problemas_versao(d: Dados, versao: str) -> list[str]:
    """O que falta aos dados (de um commit) para serem a versão `versao` preparada; vazio se nada faltar."""
    problemas = []
    if d.versao != versao:
        problemas.append(f"O ficheiro VERSAO tem «{d.versao}» em vez de «{versao}».")
    if not d.historico or not d.historico[0].startswith(_cabecalho(versao)):
        problemas.append(f"A entrada mais recente do HISTORICO.md não é a da versão {versao}.")
    elif not d.historico[0].endswith("\n" + _contagens(d)):
        problemas.append("As contagens de tabelas e termos da entrada do histórico não correspondem às tabelas.")
    sem_data = sorted(t.codigo for termos in d.tabelas.values() for t in termos
                      if t.origem == "secclass" and not t.adicionado)
    if sem_data:
        lista = ", ".join(sem_data[:_MAX_CODIGOS])
        if len(sem_data) > _MAX_CODIGOS:
            lista += f" e mais {len(sem_data) - _MAX_CODIGOS}"
        problemas.append(f"Termos nacionais sem data de publicação («adicionado»): {lista}.")
    return problemas


# ---- alterações -------------------------------------------------------------------

def atribuicoes(prs_fundidos: list[dict]) -> dict[str, Atribuicao]:
    """Código → quem propôs e quem aprovou, a partir dos registos das PRs fundidas (a mais recente ganha).

    Só as propostas aplicadas (`proposta`/`alterada`) contam. Quem chama filtra as PRs de confiança.
    """
    atr: dict[str, Atribuicao] = {}
    for pr in sorted(prs_fundidos, key=lambda p: p.get("merged_at") or ""):
        registo = ler_corpo_pr(pr.get("body") or "")
        if registo is None:
            continue
        aprovado = (pr.get("merged_by") or {}).get("login") or SEM_ATRIBUICAO
        for i in registo.itens:
            if i.estado in _APLICADAS:
                atr[i.codigo] = Atribuicao(i.autor, i.fonte, aprovado, pr["number"])
    return atr


def calcular_alteracoes(antes: Dados, depois: Dados, atr: dict[str, Atribuicao]) -> list[Alteracao]:
    """Títulos PT alterados e códigos novos de `antes` para `depois`, por ordem das tabelas e depois do código.

    As diferenças nos dados mandam; as atribuições só dizem quem propôs e quem aprovou.
    """
    anteriores = {t.codigo: t for termos in antes.tabelas.values() for t in termos}
    alts: list[Alteracao] = []
    for m in sorted(depois.metadados, key=lambda m: m.ordem):
        for t in sorted(depois.tabelas.get(m.prefixo, []), key=lambda t: t.codigo):
            a = anteriores.get(t.codigo)
            if a is None:
                tipo, de = NOVO, ""
            elif a.titulo_pt != t.titulo_pt:
                tipo, de = TITULO, a.titulo_pt
            else:
                continue
            x = atr.get(t.codigo)
            alts.append(Alteracao(
                m.prefixo, m.nome, t.codigo, tipo, de, t.titulo_pt, t.titulo_en,
                (x.autor or x.fonte or SEM_ATRIBUICAO) if x else SEM_ATRIBUICAO,
                x.aprovado_por if x else SEM_ATRIBUICAO,
                x.pr if x else None))
    return alts


def _tabela(a: Alteracao) -> str:
    return f"{a.prefixo} - {a.tabela}"


def totais(alts: list[Alteracao]) -> list[tuple[str, str, int]]:
    """`(tabela, tipo, n)` pela ordem das alterações (tabelas) e dos tipos (título, novo código)."""
    contagem: dict[tuple[str, str], int] = {}
    for a in alts:
        contagem[(_tabela(a), a.tipo)] = contagem.get((_tabela(a), a.tipo), 0) + 1
    tabelas = list(dict.fromkeys(_tabela(a) for a in alts))
    return [(t, tipo, contagem[(t, tipo)]) for t in tabelas for tipo in (TITULO, NOVO) if (t, tipo) in contagem]


# ---- markdown ---------------------------------------------------------------------

def _celula(texto: str) -> str:
    t = " ".join((texto or "").replace("\r", "").split("\n"))
    return t.replace("|", "\\|").replace("<", "&lt;")


def _linha_md(celulas: list[str]) -> str:
    return "| " + " | ".join(celulas) + " |"


def _ref_pr(n: int | None, repo: str = "") -> str:
    if n is None:
        return SEM_ATRIBUICAO
    return f"[#{n}](https://github.com/{repo}/pull/{n})" if repo else f"#{n}"


def _md_totais(alts: list[Alteracao]) -> list[str]:
    if not alts:
        return ["Sem alterações aos termos desde a versão anterior."]
    linhas = ["| Tabela | Tipo | Alterações |", "|---|---|---:|"]
    linhas += [_linha_md([_celula(t), tipo, str(n)]) for t, tipo, n in totais(alts)]
    return linhas + [f"| **Total** | | **{len(alts)}** |"]


def _md_lista(alts: list[Alteracao], repo: str) -> list[str]:
    linhas = [_linha_md(_CABECALHO), "|" + "---|" * len(_CABECALHO)]
    for a in alts:
        linhas.append(_linha_md([_celula(x) for x in (_tabela(a), a.codigo, a.tipo, a.antes, a.depois, a.titulo_en,
                                                      a.proponente, a.aprovado_por)] + [_ref_pr(a.pr, repo)]))
    return linhas


def texto_totais(alts: list[Alteracao]) -> str:
    return "\n".join(["### Alterações desde a versão anterior", ""] + _md_totais(alts))


def corpo_release(d: Dados, versao: str, alts: list[Alteracao]) -> str:
    """Corpo da release: a entrada do histórico desta versão e os totais de alterações por tabela e tipo."""
    if not d.historico or not d.historico[0].startswith(_cabecalho(versao)):
        raise ValueError(f"A entrada mais recente do histórico não é a da versão {versao}.")
    return f"{d.historico[0]}\n\n{texto_totais(alts)}"


def _bloco(texto: str) -> str:
    """Um bloco de código que não se fecha antes do tempo, mesmo que `texto` tenha acentos graves."""
    cerca = "`" * max([3] + [len(r) + 1 for r in re.findall(r"`+", texto)])
    return f"{cerca}text\n{texto}\n{cerca}"


def corpo_versao(registo: Registo, entrada: str, alts: list[Alteracao], anterior: str,
                 limite: int = MAX_CORPO - _MARGEM_BOT) -> str:
    """Corpo da PR de versão: entrada do histórico, pré-visualização das alterações e o registo oculto.

    Mostra no máximo `MAX_PREVIA` linhas e menos se o corpo passar de `limite`; o total aparece sempre.
    """
    versao = registo.versao
    n = len(alts)

    def montar(k: int) -> str:
        linhas = [f"Esta pull request prepara a versão {versao} das tabelas SECClasS. Ao fazer **Merge**, o bot cria "
                  f"a etiqueta `v{versao}` e a release com o Excel, o CSV e a lista de alterações.",
                  "",
                  "O ramo é reconstruído a partir de `main` sempre que `main` muda, por isso as sugestões aceites "
                  "entretanto também entram nesta versão.",
                  "", "### Entrada do histórico", "", _bloco(entrada), "",
                  f"### Alterações desde a versão {anterior} (pré-visualização)", ""] + _md_totais(alts)
        if alts:
            linhas += ["", "| Tabela | Código | Tipo | Antes | Depois | Proposto por | PR |", "|---|---|---|---|---|---|---|"]
            linhas += [_linha_md([_celula(x) for x in (_tabela(a), a.codigo, a.tipo, a.antes, a.depois, a.proponente)]
                                 + [_ref_pr(a.pr)]) for a in alts[:k]]
            linhas.append("")
            if k < n:
                linhas.append(f"Mostradas as primeiras {k} de {n} alterações; a lista completa vai na release "
                              f"(`Alteracoes.V{versao}.md` e `Alteracoes.V{versao}.xlsx`).")
            else:
                linhas.append(f"Total: {n} {'alteração' if n == 1 else 'alterações'}.")
        linhas += ["", "### Comandos (apenas administradores)", "",
                   "- `/atualizar` reconstrói esta pull request a partir da versão atual de `main`.",
                   "- Para publicar a versão, faça **Merge** desta pull request.", ""]
        return "\n".join(linhas) + "\n" + registo_oculto(registo)

    k = min(MAX_PREVIA, n)
    corpo = montar(k)
    while k > 0 and len(corpo) > limite:
        k -= 1
        corpo = montar(k)
    return corpo


# ---- ficheiros ----------------------------------------------------------------------

def _largura(ws, larguras: tuple[float, ...]) -> None:
    for col, w in zip("ABCDEFGHI", larguras):
        ws.column_dimensions[col].width = w


def _excel_alteracoes(alts: list[Alteracao], destino: Path, repo: str) -> None:
    """Folhas `Alterações` e `Totais`; os textos ficam sempre texto, nunca fórmulas (= + - @)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Alterações"
    _escrever(ws, 1, _CABECALHO)
    for i, a in enumerate(alts, start=2):
        _escrever(ws, i, [_tabela(a), a.codigo, a.tipo, a.antes, a.depois, a.titulo_en, a.proponente,
                          a.aprovado_por, SEM_ATRIBUICAO if a.pr is None else f"#{a.pr}"])
        if a.pr is not None and repo:
            ws.cell(row=i, column=9).hyperlink = f"https://github.com/{repo}/pull/{a.pr}"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:I{len(alts) + 1}"
    _largura(ws, (24, 20, 13, 50, 50, 40, 22, 16, 8))

    tt = wb.create_sheet("Totais")
    _escrever(tt, 1, ["Tabela", "Tipo", "Alterações"])
    linhas = totais(alts)
    for i, (t, tipo, n) in enumerate(linhas, start=2):
        _escrever(tt, i, [t, tipo, n])
    _escrever(tt, len(linhas) + 2, ["Total", None, len(alts)])
    _largura(tt, (30, 15, 12))
    for folha in (ws, tt):
        for c in folha[1]:
            c.font = Font(bold=True)
    wb.save(destino)


def escrever_alteracoes(alts: list[Alteracao], versao: str, pasta: Path, repo: str = "") -> tuple[Path, Path]:
    """`Alteracoes.V<versao>.md` e `.xlsx` em `pasta`; com `repo` (dono/nome), as PRs ficam com ligação."""
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    md, xlsx = pasta / f"Alteracoes.V{versao}.md", pasta / f"Alteracoes.V{versao}.xlsx"
    linhas = [f"# Alterações da versão {versao}", "",
              "Títulos em português alterados e códigos novos desde a versão anterior, com quem os propôs e quem "
              "os aprovou.", "", "## Totais", ""] + _md_totais(alts)
    if alts:
        linhas += ["", "## Lista de alterações", ""] + _md_lista(alts, repo)
    md.write_bytes(("\n".join(linhas) + "\n").encode("utf-8"))
    _excel_alteracoes(alts, xlsx, repo)
    return md, xlsx


def ficheiros_release(d: Dados, versao: str, alts: list[Alteracao], pasta: Path, repo: str = "") -> list[Path]:
    """Excel (formato da v2.0), CSV e as alterações (Markdown e Excel), por esta ordem."""
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    excel, csv = pasta / f"Tabelas.SECClasS.V{versao}.xlsx", pasta / f"Tabelas.SECClasS.V{versao}.csv"
    gerar_excel(d, excel)
    gerar_csv(d, csv)
    return [excel, csv, *escrever_alteracoes(alts, versao, pasta, repo)]
