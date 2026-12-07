"""Importação do Excel da v1.0 do SECClasS para o modelo de dados."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import openpyxl

from secclass.dados import Dados, Tabela, Termo, segmentos

_PRIMEIRA_LINHA = 6
_INGLES = re.compile(r"^\s*-\s+(.*)$", re.DOTALL)
_FOLHA_SL = "SL"


@dataclass
class RelatorioV1:
    linhas_sem_codigo: dict[str, int]
    sl_sem_ingles: int


def _texto(valor) -> str:
    return "" if valor is None else str(valor)


def _separar_sl(b: str, d: str) -> tuple[str, str] | None:
    """Devolve (pt, en) ou None se a coluna D não permite separar."""
    if not d.strip() or d.strip() == "#VALUE!" or not b.startswith(d):
        return None
    m = _INGLES.match(b[len(d):])
    if not m:
        return None
    return d.strip(), m.group(1).strip()


def importar_v1(xlsx: Path, nomes: dict[str, str],
                historico: list[str]) -> tuple[Dados, RelatorioV1]:
    wb = openpyxl.load_workbook(xlsx, read_only=False, data_only=True)
    try:
        intro = wb["Instruções"]["A2"].value
        tabelas: dict[str, list[Termo]] = {}
        metadados: list[Tabela] = []
        sem_codigo: dict[str, int] = {}
        sem_ingles = 0
        for folha in wb.sheetnames:
            if folha == "Instruções":
                continue
            ws = wb[folha]
            prefixo = folha.split("-", 1)[0]
            termos: list[Termo] = []
            ignoradas = 0
            for linha in ws.iter_rows(min_row=_PRIMEIRA_LINHA, max_col=4, values_only=True):
                a, b, c, d = (list(linha) + [None] * 4)[:4]
                codigo = _texto(a).strip()
                if not codigo.startswith(prefixo + "_"):
                    if any(v is not None and str(v).strip() for v in (a, b, c)):
                        ignoradas += 1
                    continue
                titulo = _texto(b)
                en = ""
                if prefixo == _FOLHA_SL:
                    partes = _separar_sl(titulo, _texto(d))
                    if partes is None:
                        pt = titulo.strip()
                        sem_ingles += 1
                    else:
                        pt, en = partes
                else:
                    pt = titulo.strip()
                nivel = c if isinstance(c, int) and not isinstance(c, bool) else segmentos(codigo)
                termos.append(Termo(codigo, pt, en, nivel, "uniclass", ""))
            tabelas[prefixo] = termos
            sem_codigo[prefixo] = ignoradas
            metadados.append(Tabela(prefixo, nomes[prefixo], folha,
                                    _texto(ws["B2"].value), len(metadados) + 1))
        dados = Dados(tabelas=tabelas, metadados=metadados, historico=list(historico),
                      introducao=_texto(intro), versao="1.0")
        return dados, RelatorioV1(sem_codigo, sem_ingles)
    finally:
        wb.close()
