import dataclasses

import pytest
from openpyxl import load_workbook

from secclass.dados import Termo
from secclass.excel import gerar_csv, gerar_excel, titulo_uniclass, valores_folha
from secclass.importar_v2 import importar_v2


@pytest.mark.dados_reais
def test_v2_regenerado_igual_ao_publicado(fontes, tmp_path):
    original = fontes / "Tabelas.SECClasS.V2.0.xlsx"
    gerar_excel(importar_v2(original), tmp_path / "v2.xlsx")
    a, b = load_workbook(original, data_only=True), load_workbook(tmp_path / "v2.xlsx")
    assert a.sheetnames == b.sheetnames
    for nome in a.sheetnames:
        assert valores_folha(a[nome]) == valores_folha(b[nome]), nome


def test_titulo_tipo_formula_fica_texto(tmp_path, dados_mini):
    prefixo = next(iter(dados_mini.tabelas))
    termos = dados_mini.tabelas[prefixo]
    perigosos = ["=1+1", "-x", "+cmd", "@soma"]
    for i, p in enumerate(perigosos):
        termos[i] = dataclasses.replace(termos[i], titulo_pt=p)
    gerar_excel(dados_mini, tmp_path / "t.xlsx")
    wb = load_workbook(tmp_path / "t.xlsx")  # sem data_only
    folha = dados_mini.metadado(prefixo).folha
    for ws in (wb[folha], wb["Todas_Tabelas"]):
        achados = [c for row in ws.iter_rows() for c in row if c.value in perigosos]
        assert len(achados) >= len(perigosos)
        assert all(c.data_type == "s" for c in achados)


def test_estrutura_e_larguras(tmp_path, dados_mini):
    gerar_excel(dados_mini, tmp_path / "t.xlsx")
    wb = load_workbook(tmp_path / "t.xlsx")
    assert wb.sheetnames[:2] == ["Introdução", "Todas_Tabelas"]
    tt = wb["Todas_Tabelas"]
    assert tt.freeze_panes == "A2" and tt.auto_filter.ref
    assert tt.column_dimensions["C"].width == 52.3
    assert wb["Introdução"].column_dimensions["A"].width == 141.9
    assert isinstance(tt["D2"].value, int)


def test_marcador_nacional_com_ingles():
    t = Termo("Co_20_65_99", "X", "Police schools", 4, "secclass", "Dezembro 2026")
    assert titulo_uniclass(t) == "Termo introduzido pelo SECCLASS em Dezembro 2026 (Police schools)"


def test_nacional_sem_mes_falha():
    with pytest.raises(ValueError):
        titulo_uniclass(Termo("Co_20_65_99", "X", "", 4, "secclass", ""))


def test_csv_tem_bom_e_cabecalho(tmp_path, dados_mini):
    gerar_csv(dados_mini, tmp_path / "t.csv")
    dados = (tmp_path / "t.csv").read_bytes()
    assert dados.startswith("﻿Tabela,Codigo,Titulo SECClasS,Nível,Titulo Uniclass".encode())
    assert b"\r" not in dados
