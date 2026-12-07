import pytest

from secclass.ficticio import criar_v1
from secclass.importar_v1 import RelatorioV1, importar_v1
from secclass.importar_v2 import importar_v2

NOMES_MINI = {"Co": "Complexos", "SL": "Espaços/ locais"}


def test_v1_mini(tmp_path):
    criar_v1(tmp_path / "v1.xlsx")
    d, rel = importar_v1(tmp_path / "v1.xlsx", NOMES_MINI, ["Versão 1.0 - 2023\nx"])
    assert isinstance(rel, RelatorioV1)
    assert d.versao == "1.0" and d.historico == ["Versão 1.0 - 2023\nx"]
    assert d.introducao.startswith("O sistema de classificação SECClasS")
    assert [(m.prefixo, m.nome, m.folha, m.ordem) for m in d.metadados] == [
        ("Co", "Complexos", "Co-Complexos", 1),
        ("SL", "Espaços/ locais", "SL-Espaços&Locais", 2)]
    assert d.metadado("SL").descricao.startswith("Espaços e Locais")
    # Salas de fiação  - Spinning rooms -> pt / en
    t = d.termo("SL_20_10_30")
    assert (t.titulo_pt, t.titulo_en) == ("Balcões de atendimento", "Service counters")
    assert (t.origem, t.adicionado, t.nivel) == ("uniclass", "", 4)
    # #VALUE! -> PT = B.strip(), EN vazio
    t = d.termo("SL_20_10_40")
    assert (t.titulo_pt, t.titulo_en) == ("Salas de espera - Waiting rooms", "")
    assert rel.sl_sem_ingles == 1
    assert rel.linhas_sem_codigo == {"Co": 0, "SL": 2}
    assert len(d.tabelas["SL"]) == 4
    # Co: sem coluna de nível -> segmentos
    assert [t.nivel for t in d.tabelas["Co"]] == [2, 3, 4, 3]
    assert d.termo("Co_20").titulo_en == ""


@pytest.mark.dados_reais
def test_v1_real(fontes):
    v2 = importar_v2(fontes / "Tabelas.SECClasS.V2.0.xlsx")
    d, rel = importar_v1(fontes / "Tabelas SECClasS v1.0.xlsx",
                         {t.prefixo: t.nome for t in v2.metadados}, v2.historico[-1:])
    assert {p: len(ts) for p, ts in d.tabelas.items()} == {
        "Co": 389, "En": 516, "SL": 1038, "EF": 104, "Ss": 2343, "Pr": 7745, "PM": 682, "Ro": 232}
    assert rel.linhas_sem_codigo["SL"] == 1014 and rel.sl_sem_ingles == 24
    assert all(t.titulo_pt == t.titulo_pt.strip() for ts in d.tabelas.values() for t in ts)
