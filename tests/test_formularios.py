from pathlib import Path

import pytest
import yaml
from ajudas import adiciona, nova_tabela

from secclass.dados import Termo
from secclass.formularios import item_de_issue, ler_formulario, normalizar_codigo

RAIZ = Path(__file__).resolve().parent.parent
TIT = ["sugestão", "sugestão:título"]
NOVO = ["sugestão", "sugestão:novo-código"]
PREFIXOS = ["Co", "SL", "Pr"]

CORPO = "### Código\n\npr 15_31 \n\n### Novo título em português\n\nProdutos   preparatórios sem forma \n\n### Justificação\n\n_No response_\n"


def corpo_titulo(codigo="Pr_15_31", titulo="Novo título", just="_No response_"):
    return f"### Código\n\n{codigo}\n\n### Novo título em português\n\n{titulo}\n\n### Justificação\n\n{just}\n"


def corpo_novo(codigo="Pr_15_31_77", pt="Produto novo", en="New product", origem="Termo nacional SECClasS", just="Porque sim."):
    return (f"### Código\n\n{codigo}\n\n### Título em português\n\n{pt}\n\n### Título em inglês\n\n{en}\n\n"
            f"### Origem\n\n{origem}\n\n### Justificação\n\n{just}\n")


def test_ler_formulario():
    campos = ler_formulario(CORPO)
    assert campos["Código"] == "pr 15_31"
    assert campos["Justificação"] == ""
    assert list(campos) == ["Código", "Novo título em português", "Justificação"]


def test_ler_formulario_multilinha_e_crlf():
    campos = ler_formulario("### A\r\n\r\num\r\n\r\n### B\r\n\r\nlinha 1\r\nlinha 2\r\n\r\n")
    assert campos == {"A": "um", "B": "linha 1\nlinha 2"}


@pytest.mark.parametrize("texto,esperado", [
    ("pr 15_31 ", "Pr_15_31"),
    ("pr_20_85_12 ", "Pr_20_85_12"),
    ("Pr 20 85 12", "Pr_20_85_12"),
    ("PR-20-85-12", "Pr_20_85_12"),
    ("pr.20.85", "Pr_20_85"),
    ("sl__10 - 20", "SL_10_20"),
    ("Xx 10", "Xx_10"),
    ("  ", ""),
])
def test_normalizar_codigo(texto, esperado):
    assert normalizar_codigo(texto, PREFIXOS) == esperado


def test_normaliza_entrada(dados_mini):
    item, probs = item_de_issue(TIT, CORPO, "ana", 7, 12, dados_mini)
    assert probs == [] and item.codigo == "Pr_15_31" and item.para == "Produtos preparatórios sem forma"
    assert item.racional == "" and item.fonte == "#12" and item.de == dados_mini.termo("Pr_15_31").titulo_pt
    assert item.tipo == "titulo" and item.autor == "ana" and item.autor_id == 7
    assert item.tipo_problema == "" and item.prioridade == ""


@pytest.mark.parametrize("codigo", ["pr_20_85_12 ", "Pr 20 85 12"])
def test_codigo_digitado_a_mao(dados_mini, codigo):
    item, probs = item_de_issue(TIT, corpo_titulo(codigo, "  Outro   título "), "ana", 7, 1, dados_mini)
    assert probs == [] and item.codigo == "Pr_20_85_12" and item.para == "Outro título"


def test_codigo_inexistente_explica(dados_mini):
    item, probs = item_de_issue(TIT, corpo_titulo("Pr_15_99"), "ana", 7, 1, dados_mini)
    assert item is None and len(probs) == 1
    assert "Pr_15_99" in probs[0] and "não existe" in probs[0]


def test_titulo_igual_ao_atual(dados_mini):
    atual = dados_mini.termo("Pr_15_31").titulo_pt
    item, probs = item_de_issue(TIT, corpo_titulo(titulo=f" {atual}  "), "ana", 7, 1, dados_mini)
    assert item is None and len(probs) == 1 and "igual" in probs[0]


def test_campo_obrigatorio_vazio(dados_mini):
    item, probs = item_de_issue(TIT, corpo_titulo(titulo="_No response_"), "ana", 7, 1, dados_mini)
    assert item is None
    assert any("Novo título em português" in p for p in probs)
    item, probs = item_de_issue(TIT, corpo_titulo(codigo="   "), "ana", 7, 1, dados_mini)
    assert item is None and any("«Código»" in p for p in probs)


def test_campo_em_falta_no_corpo(dados_mini):
    item, probs = item_de_issue(TIT, "### Código\n\nPr_15_31\n", "ana", 7, 1, dados_mini)
    assert item is None and any("Novo título em português" in p for p in probs)


def test_titulo_com_problema_nomeia_campo(dados_mini):
    item, probs = item_de_issue(TIT, corpo_titulo(titulo="A aguardar tradução"), "ana", 7, 1, dados_mini)
    assert item is None and len(probs) == 1
    assert "Novo título em português" in probs[0] and "provisório" in probs[0]


@pytest.mark.parametrize("codigo", ["Pr", "Pr_1", "Pr_15_3x", "Pr_15_31_04_01_01_01", "Pr_015"])
def test_formato_invalido(dados_mini, codigo):
    item, probs = item_de_issue(TIT, corpo_titulo(codigo), "ana", 7, 1, dados_mini)
    assert item is None and any(codigo in p and "formato" in p for p in probs)


def com_pc(d):
    """Uma tabela PC com a cadeia de pais até PC_20_65_72_18 (como no Uniclass 2026-10)."""
    d = nova_tabela(d, "PC")
    for codigo in ("PC_20", "PC_20_65", "PC_20_65_72", "PC_20_65_72_18"):
        d = adiciona(d, Termo(codigo, f"Propriedade {codigo}", f"Property {codigo}", len(codigo.split("_")),
                              "uniclass", ""))
    return d


def test_codigo_com_5_grupos_e_aceite(dados_mini):
    # o Uniclass 2026-10 tem 37 códigos PC com 5 grupos de dois dígitos (p. ex. PC_20_65_72_18_26)
    main = com_pc(dados_mini)
    item, probs = item_de_issue(NOVO, corpo_novo(codigo="pc 20 65 72 18 26", origem="Código oficial Uniclass"),
                                "rui", 9, 30, main)
    assert probs == [] and item.codigo == "PC_20_65_72_18_26"
    main = adiciona(main, Termo("PC_20_65_72_18_26", "Propriedade", "Property", 6, "uniclass", ""))
    item, probs = item_de_issue(TIT, corpo_titulo("PC_20_65_72_18_26", "Propriedade revista"), "ana", 7, 1, main)
    assert probs == [] and item.de == "Propriedade" and item.para == "Propriedade revista"


def test_codigo_com_6_grupos_e_recusado(dados_mini):
    main = adiciona(com_pc(dados_mini), Termo("PC_20_65_72_18_26", "Propriedade", "Property", 6, "uniclass", ""))
    for rotulos, corpo in ((NOVO, corpo_novo(codigo="PC_20_65_72_18_26_01")),
                           (TIT, corpo_titulo("PC_20_65_72_18_26_01"))):
        item, probs = item_de_issue(rotulos, corpo, "rui", 9, 30, main)
        assert item is None
        assert probs == ["O código «PC_20_65_72_18_26_01» tem formato inválido; deve ser o prefixo da tabela seguido "
                         "de 1 a 5 grupos de dois dígitos (por exemplo Pr_20_85_12)."]


def test_rotulos_ambiguos(dados_mini):
    for rot in (["sugestão"], TIT + ["sugestão:novo-código"]):
        item, probs = item_de_issue(rot, corpo_titulo(), "ana", 7, 1, dados_mini)
        assert item is None and probs


def test_novo_codigo_nacional(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(), "rui", 9, 30, dados_mini)
    assert probs == []
    assert (item.tipo, item.codigo, item.para, item.titulo_en) == ("novo", "Pr_15_31_77", "Produto novo", "New product")
    assert item.origem == "secclass" and item.racional == "Porque sim." and item.fonte == "#30"
    assert item.autor == "rui" and item.autor_id == 9 and item.de is None


def test_novo_codigo_uniclass_e_titulos_tidy(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(pt=" Produto   novo ", en="  New   product ", origem="Código oficial Uniclass"), "rui", 9, 30, dados_mini)
    assert probs == [] and item.origem == "uniclass" and item.para == "Produto novo" and item.titulo_en == "New product"


def test_novo_codigo_de_topo(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(codigo="pr 99"), "rui", 9, 30, dados_mini)
    assert probs == [] and item.codigo == "Pr_99"


def test_novo_codigo_sem_pai_explica(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(codigo="Pr_15_99_01"), "rui", 9, 30, dados_mini)
    assert item is None and len(probs) == 1
    assert "Pr_15_99" in probs[0] and "pai" in probs[0]


def test_novo_codigo_ja_existe(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(codigo="Pr_15_31"), "rui", 9, 30, dados_mini)
    assert item is None and any("Pr_15_31" in p and "já existe" in p for p in probs)


def test_novo_codigo_prefixo_desconhecido(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(codigo="Zz_10"), "rui", 9, 30, dados_mini)
    assert item is None and any("Zz" in p and "tabela" in p for p in probs)


def test_novo_codigo_titulo_en_invalido_e_origem(dados_mini):
    item, probs = item_de_issue(NOVO, corpo_novo(en="_No response_", origem="Outra"), "rui", 9, 30, dados_mini)
    assert item is None
    assert any("Título em inglês" in p for p in probs) and any("Origem" in p for p in probs)
    item, probs = item_de_issue(NOVO, corpo_novo(en="A aguardar tradução"), "rui", 9, 30, dados_mini)
    assert item is None and any("Título em inglês" in p and "provisório" in p for p in probs)


def test_formularios_yaml_validos():
    d = RAIZ / ".github" / "ISSUE_TEMPLATE"
    tit = yaml.safe_load((d / "alterar-titulo.yml").read_text(encoding="utf-8"))
    assert tit["name"] == "Alterar título em português"
    assert tit["labels"] == ["sugestão", "sugestão:título"]
    campos = [c for c in tit["body"] if c["type"] != "markdown"]
    assert [(c["type"], c["attributes"]["label"], c.get("validations", {}).get("required", False)) for c in campos] == [
        ("input", "Código", True), ("input", "Novo título em português", True), ("textarea", "Justificação", False)]
    novo = yaml.safe_load((d / "novo-codigo.yml").read_text(encoding="utf-8"))
    assert novo["name"] == "Propor novo código"
    assert novo["labels"] == ["sugestão", "sugestão:novo-código"]
    campos = [c for c in novo["body"] if c["type"] != "markdown"]
    assert [(c["type"], c["attributes"]["label"], c.get("validations", {}).get("required", False)) for c in campos] == [
        ("input", "Código", True), ("input", "Título em português", True), ("input", "Título em inglês", True),
        ("dropdown", "Origem", True), ("textarea", "Justificação", False)]
    assert campos[3]["attributes"]["options"] == ["Código oficial Uniclass", "Termo nacional SECClasS"]
    for f in (tit, novo):
        md = [c for c in f["body"] if c["type"] == "markdown"]
        assert md and "https://secclass.pt/search" in md[0]["attributes"]["value"]
    cfg = yaml.safe_load((d / "config.yml").read_text(encoding="utf-8"))
    assert cfg["blank_issues_enabled"] is False
