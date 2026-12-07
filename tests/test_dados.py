import hashlib

import pytest

from secclass.dados import (Dados, Tabela, Termo, carregar, dados_de_ficheiros,
                            ficheiros_de_dados, gravar, pai, prefixo_de, segmentos)


def sha1(p):
    return hashlib.sha1(p.read_bytes()).hexdigest()


def test_segmentos_pai_prefixo():
    assert segmentos("Pr_15_31_04_02") == 5 and pai("Pr_15_31_04_02") == "Pr_15_31_04"
    assert pai("Pr_15") is None and prefixo_de("SL_20_10") == "SL"


def _dados():
    return Dados(
        tabelas={"Co": [Termo("Co_20", " Complexos, A  ", 'Adm "x"', 2, "uniclass", ""),
                        Termo("Co_20_60_99", "Centros", "", 4, "secclass", "Julho 2025")]},
        metadados=[Tabela("Co", "Complexos", "Co-Complexos", "Complexos - x", 1)],
        historico=["Versão 2.0 - Julho 2025\n- a\n\nTabelas", "Versão 1.0 - 2023\nb"],
        introducao="Linha 1\n\nLinha 2", versao="2.0")


def test_ida_e_volta_preserva_espacos_virgulas_aspas(tmp_path):
    d = _dados()
    gravar(tmp_path, d)
    assert (tmp_path / "tabelas/Co.csv").read_text("utf-8").splitlines()[0] == "codigo,titulo_pt,titulo_en,nivel,origem,adicionado"
    assert b"\r\n" not in (tmp_path / "tabelas/Co.csv").read_bytes()
    assert (tmp_path / "VERSAO").read_text("utf-8") == "2.0\n"
    assert (tmp_path / "tabelas/introducao.md").read_text("utf-8") == "Linha 1\n\nLinha 2\n"
    assert carregar(tmp_path) == d


def test_ficheiros_e_leitor_por_funcao():
    d = _dados()
    f = ficheiros_de_dados(d)
    assert f["HISTORICO.md"].startswith("# Histórico de versões\n\n")
    assert dados_de_ficheiros(f.get) == d
    assert d.termo("Co_20").nivel == 2 and d.termo("X") is None
    assert d.metadado("Co").nome == "Complexos" and d.metadado("X") is None


def test_gravar_ordena_e_remove_csv_orfaos(tmp_path):
    d = _dados()
    d.tabelas["Co"] = list(reversed(d.tabelas["Co"]))
    (tmp_path / "tabelas").mkdir()
    (tmp_path / "tabelas/Zz.csv").write_text("x", "utf-8")
    gravar(tmp_path, d)
    assert not (tmp_path / "tabelas/Zz.csv").exists()
    linhas = (tmp_path / "tabelas/Co.csv").read_text("utf-8").splitlines()
    assert [l.split(",")[0] for l in linhas[1:]] == ["Co_20", "Co_20_60_99"]


@pytest.mark.dados_reais
def test_fontes_sem_alteracoes(fontes):
    assert sha1(fontes / "Tabelas.SECClasS.V2.0.xlsx") == "2c359c6c0eec6fa55e04bb3c18053e48500bec20"
    assert sha1(fontes / "Tabelas.SECClasS.V2.0_revisao.xlsx") == "03199bf2db5e23f4599a92a8ac163c715d26c029"
    assert sha1(fontes / "Tabelas SECClasS v1.0.xlsx") == "e69066d94ec35883459e03f202c5afdc28fe8e97"
