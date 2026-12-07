"""Geração do Excel (formato da v2.0) e do CSV a partir do modelo de dados."""
from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from secclass.dados import Dados, Termo
from secclass.importar_v2 import MARCADOR

CABECALHO_TODAS = ["Tabela", "Codigo", "Titulo SECClasS", "Nível", "Titulo Uniclass"]


def titulo_uniclass(t: Termo) -> str:
    if t.origem != "secclass":
        return t.titulo_en
    if not t.adicionado:
        raise ValueError(f"adicionado em falta: {t.codigo}")
    texto = f"{MARCADOR}{t.adicionado}"
    return f"{texto} ({t.titulo_en})" if t.titulo_en else texto


def _escrever(ws, linha: int, valores: list, negrito_a: bool = False) -> None:
    """Escreve uma linha; textos nunca são fórmulas (= + - @)."""
    for col, v in enumerate(valores, start=1):
        c = ws.cell(row=linha, column=col, value=v)
        if isinstance(v, str):
            c.data_type = "s"
        if negrito_a and col == 1:
            c.font = Font(bold=True)


def _linhas_todas(d: Dados) -> list[list]:
    nomes = {m.prefixo: m.nome for m in d.metadados}
    linhas = []
    for prefixo in sorted(d.tabelas, key=lambda p: nomes.get(p, "")):
        for t in sorted(d.tabelas[prefixo], key=lambda t: t.codigo):
            linhas.append([nomes.get(prefixo, ""), t.codigo, t.titulo_pt, t.nivel,
                           titulo_uniclass(t)])
    return linhas


def gerar_excel(d: Dados, destino: Path) -> None:
    wb = Workbook()
    intro = wb.active
    intro.title = "Introdução"
    _escrever(intro, 1, ["INTRODUÇÃO"], negrito_a=True)
    _escrever(intro, 2, [d.introducao])
    _escrever(intro, 3, ["HISTÓRICO"], negrito_a=True)
    for i, h in enumerate(d.historico):
        _escrever(intro, 4 + i, [h])
    for row in intro.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    intro.column_dimensions["A"].width = 141.9

    todas = wb.create_sheet("Todas_Tabelas")
    _escrever(todas, 1, CABECALHO_TODAS)
    for c in todas[1]:
        c.font = Font(bold=True)
    linhas = _linhas_todas(d)
    for i, linha in enumerate(linhas, start=2):
        _escrever(todas, i, linha)
    todas.freeze_panes = "A2"
    todas.auto_filter.ref = f"A1:E{len(linhas) + 1}"
    for col, w in zip("ABCDE", (27.9, 28.8, 52.3, 11.8, 51.2)):
        todas.column_dimensions[col].width = w

    for m in sorted(d.metadados, key=lambda m: m.ordem):
        ws = wb.create_sheet(m.folha)
        _escrever(ws, 1, [m.prefixo, m.descricao], negrito_a=True)
        _escrever(ws, 2, ["Código", "Título", "Nível"])
        termos = sorted(d.tabelas.get(m.prefixo, []), key=lambda t: t.codigo)
        for i, t in enumerate(termos, start=3):
            _escrever(ws, i, [t.codigo, t.titulo_pt, t.nivel])
        for col, w in zip("ABC", (24.7, 70.1, 9.3)):
            ws.column_dimensions[col].width = w
    wb.save(destino)


def gerar_csv(d: Dados, destino: Path) -> None:
    with open(destino, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        w.writerow(CABECALHO_TODAS)
        w.writerows(_linhas_todas(d))


def valores_folha(ws) -> list[tuple]:
    """Valores por linha, sem células vazias à direita nem linhas vazias no fim."""
    linhas = []
    for row in ws.iter_rows(values_only=True):
        r = list(row)
        while r and r[-1] is None:
            r.pop()
        linhas.append(tuple(r))
    while linhas and not linhas[-1]:
        linhas.pop()
    return linhas
