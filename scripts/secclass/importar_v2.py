"""Importação do Excel da v2.0 do SECClasS para o modelo de dados."""
from __future__ import annotations

from pathlib import Path

import openpyxl

from secclass.dados import Dados, Tabela, Termo, prefixo_de

MARCADOR = "Termo introduzido pelo SECCLASS em "
_FOLHAS_GERAIS = {"Introdução", "Todas_Tabelas"}


def importar_v2(xlsx: Path) -> Dados:
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    try:
        intro = list(wb["Introdução"].iter_rows(min_col=1, max_col=1, values_only=True))
        textos = [str(l[0]) if l[0] is not None else "" for l in intro]

        nomes: dict[str, str] = {}
        tabelas: dict[str, list[Termo]] = {}
        linhas = wb["Todas_Tabelas"].iter_rows(min_row=2, values_only=True)
        for nome, codigo, pt, nivel, uni in linhas:
            if not codigo:
                continue
            prefixo = prefixo_de(codigo)
            nomes.setdefault(prefixo, nome)
            uni = uni or ""
            if uni.startswith(MARCADOR):
                origem, adicionado, en = "secclass", uni[len(MARCADOR):], ""
            else:
                origem, adicionado, en = "uniclass", "", uni
            tabelas.setdefault(prefixo, []).append(
                Termo(codigo, pt or "", en, int(nivel), origem, adicionado))

        metadados: list[Tabela] = []
        for folha in wb.sheetnames:
            if folha in _FOLHAS_GERAIS:
                continue
            primeira = next(wb[folha].iter_rows(min_row=1, max_row=1, values_only=True))
            prefixo, descricao = primeira[0], primeira[1] or ""
            metadados.append(Tabela(prefixo, nomes.get(prefixo, ""), folha,
                                    descricao, len(metadados) + 1))
        return Dados(
            tabelas={m.prefixo: tabelas.get(m.prefixo, []) for m in metadados},
            metadados=metadados,
            historico=[t for t in textos[3:] if t],
            introducao=textos[1] if len(textos) > 1 else "",
            versao="2.0",
        )
    finally:
        wb.close()
