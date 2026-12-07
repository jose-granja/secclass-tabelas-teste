import pytest

from secclass.dados import segmentos
from secclass.ficticio import criar_revisao, criar_v1, criar_v2
from secclass.importar_v2 import MARCADOR, importar_v2


def test_importa_mini(tmp_path):
    criar_v2(tmp_path / "v2.xlsx")
    d = importar_v2(tmp_path / "v2.xlsx")
    assert [t.prefixo for t in d.metadados] == ["Co", "SL", "Pr"]
    nac = d.termo("Co_20_60_99")
    assert (nac.origem, nac.adicionado, nac.titulo_en) == ("secclass", "Julho 2025", "")
    assert d.versao == "2.0" and d.historico[0].startswith("Versão 2.0")
    assert len(d.historico) == 2 and d.introducao
    assert d.metadado("SL").nome == "Espaços/ locais"
    assert d.metadado("SL").folha == "SL-Espaços&Locais"
    for c in ["Co_20", "Co_20_60", "SL_20", "SL_20_10", "Pr_15", "Pr_15_31",
              "Pr_15_31_04", "Pr_15_31_04_02", "Pr_20"]:
        assert d.termo(c) is not None
    assert d.termo("Pr_15_31_04_02").nivel == 5
    assert d.termo("Pr_15_31_04_03").titulo_pt.endswith(" ")
    assert "," in d.termo("Pr_20_85_12").titulo_pt
    assert MARCADOR == "Termo introduzido pelo SECCLASS em "


def test_ficticios_v1_e_revisao_tem_layout_real(tmp_path):
    import openpyxl
    criar_v1(tmp_path / "v1.xlsx")
    criar_revisao(tmp_path / "r.xlsx")
    wb = openpyxl.load_workbook(tmp_path / "v1.xlsx")
    assert wb.sheetnames == ["Instruções", "Co-Complexos", "SL-Espaços&Locais"]
    assert [c.value for c in wb["Co-Complexos"][5]][:3] == ["NUMBER", "DESCRIPTION"]
    assert [c.value for c in wb["SL-Espaços&Locais"][5]][:3] == ["NUMBER", "DESCRIPTION", "LEVEL"]
    r = openpyxl.load_workbook(tmp_path / "r.xlsx")
    assert r.sheetnames == ["Visão geral", "Todas_Tabelas", "Novos_Uniclass_2026-10",
                            "PC-Propriedades (novo)", "RK-Risco (novo)"]
    codigos_rev = {row[1] for row in r["Todas_Tabelas"].iter_rows(min_row=2, values_only=True)}
    criar_v2(tmp_path / "v2.xlsx")
    d = importar_v2(tmp_path / "v2.xlsx")
    assert codigos_rev == {t.codigo for ts in d.tabelas.values() for t in ts}


@pytest.mark.dados_reais
def test_importa_v2_real(fontes):
    d = importar_v2(fontes / "Tabelas.SECClasS.V2.0.xlsx")
    assert [t.prefixo for t in d.metadados] == ["Co", "En", "Ac", "SL", "EF", "Ss", "Pr", "Ma", "FI", "PM", "Ro", "TE", "Zz"]
    assert {p: len(ts) for p, ts in d.tabelas.items()} == {"Pr": 8421, "Ss": 2706, "SL": 1146, "PM": 1105, "Ac": 948, "TE": 882,
        "En": 596, "Ma": 447, "Co": 417, "Ro": 287, "EF": 230, "Zz": 132, "FI": 94}
    todos = [t for ts in d.tabelas.values() for t in ts]
    assert sum(t.origem == "secclass" for t in todos) == 8
    assert all(t.adicionado == "Julho 2025" for t in todos if t.origem == "secclass")
    assert sum(t.titulo_pt != t.titulo_pt.strip() or "  " in t.titulo_pt for t in todos) == 755
    assert d.metadado("Ac").nome == "Actividades" and d.metadado("Ac").folha == "Ac-Atividades"
    assert all(t.nivel == segmentos(t.codigo) for t in todos)


def test_dados_mini_fixture(dados_mini):
    assert dados_mini.termo("Pr_15_31_04_02") is not None
    dados_mini.tabelas["Co"].clear()
