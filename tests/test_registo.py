import copy

from secclass.dados import Termo
from secclass.registo import Item, Registo, aplicar, corpo_pr, ler_corpo_pr


def test_corpo_ida_e_volta_com_seta_de_comentario():
    r = Registo("revisao", [Item("titulo", "Pr_15", "Produtos --> x", de="Produtos preparatórios", racional="a --> b")], lote=3, total_lotes=9)
    assert ler_corpo_pr(corpo_pr(r)) == r


def test_corpo_ida_e_volta_completo():
    r = Registo(
        "estrutural",
        [Item("novo", "Pr_15_99", "Novo", titulo_en="New", origem="secclass", autor="ana", autor_id=7, estado="alterada", motivo="m", decidido_por="rui")],
        issue=4, pr_origem=5, tabelas_novas=[{"prefixo": "Zz", "nome": "N", "folha": "Zz-N", "descricao": "d", "ordem": 9}],
        versao="2.1", notas="linha 1\nlinha 2 --> fim",
    )
    assert ler_corpo_pr(corpo_pr(r)) == r


def test_corpo_sem_registo_devolve_none():
    assert ler_corpo_pr("texto normal") is None


def test_corpo_corrompido_devolve_none():
    corpo = corpo_pr(Registo("comunidade", [Item("titulo", "Pr_15", "X", de="Y")]))
    assert ler_corpo_pr(corpo.replace('"tipo"', '"tipo', 1)) is None
    assert ler_corpo_pr("<!-- secclass-registo\n[1, 2]\n-->") is None
    assert ler_corpo_pr('<!-- secclass-registo\n{"tipo": "x"}\n-->') is None


def test_tabela_visivel_escapa_e_trunca():
    r = Registo("comunidade", [Item("titulo", "Pr_15", "A|B\nC", de="D", racional="x" * 1000 + "|y")])
    corpo = corpo_pr(r)
    visivel = corpo.split("<!-- secclass-registo")[0]
    linha = [ln for ln in visivel.splitlines() if "Pr_15" in ln][0]
    assert "A\\|B C" in linha
    assert "x" * 1000 not in visivel
    assert ler_corpo_pr(corpo) == r  # o JSON guarda tudo


def test_corpo_so_com_texto_de_registo_na_tabela():
    r = Registo("comunidade", [Item("titulo", "Pr_15", "<!-- secclass-registo {} -->", de="D")])
    assert ler_corpo_pr(corpo_pr(r)) == r


def test_aplicar_titulo(dados_mini):
    antes = dados_mini.termo("Pr_15")
    r = Registo("comunidade", [Item("titulo", "Pr_15", "Novo título", de=antes.titulo_pt)])
    a = aplicar(r, dados_mini)
    assert a.dados.termo("Pr_15").titulo_pt == "Novo título"
    assert a.registo.itens[0].estado == "proposta"
    assert a.erros == []


def test_aplicar_nao_altera_entradas(dados_mini):
    antes = copy.deepcopy(dados_mini)
    r = Registo("comunidade", [Item("titulo", "Pr_15", "Novo", de="outro"), Item("novo", "Pr_15_31_99", "T", titulo_en="E", origem="secclass")])
    r_antes = copy.deepcopy(r)
    aplicar(r, dados_mini)
    assert dados_mini == antes and r == r_antes


def test_aplicar_desatualizada(dados_mini):
    r = Registo("comunidade", [Item("titulo", "Pr_15", "Novo", de="Título antigo que já não existe")])
    a = aplicar(r, dados_mini)
    assert a.registo.itens[0].estado == "desatualizada" and a.dados == dados_mini
    assert "mudou para" in a.registo.itens[0].motivo


def test_aplicar_titulo_codigo_inexistente(dados_mini):
    r = Registo("comunidade", [Item("titulo", "Pr_99", "Novo", de="x")])
    a = aplicar(r, dados_mini)
    assert a.registo.itens[0].estado == "desatualizada"
    assert "inexistente" in a.registo.itens[0].motivo


def test_aplicar_rejeitada_ignorada(dados_mini):
    atual = dados_mini.termo("Pr_15").titulo_pt
    r = Registo("comunidade", [Item("titulo", "Pr_15", "Novo", de=atual, estado="rejeitada")])
    a = aplicar(r, dados_mini)
    assert a.dados == dados_mini and a.registo.itens[0].estado == "rejeitada"


def test_aplicar_novo_insere_por_ordem(dados_mini):
    r = Registo("comunidade", [Item("novo", "Pr_15_31_00", "Zero", titulo_en="Zero", origem="secclass")])
    a = aplicar(r, dados_mini)
    t = a.dados.termo("Pr_15_31_00")
    assert t == Termo("Pr_15_31_00", "Zero", "Zero", 4, "secclass", "")
    codigos = [x.codigo for x in a.dados.tabelas["Pr"]]
    assert codigos == sorted(codigos)
    assert a.erros == []


def test_aplicar_novo_ja_existente(dados_mini):
    r = Registo("comunidade", [Item("novo", "Pr_15", "X", titulo_en="", origem="secclass")])
    a = aplicar(r, dados_mini)
    assert a.registo.itens[0].estado == "desatualizada" and "já existe" in a.registo.itens[0].motivo


def test_aplicar_novo_em_tabela_inexistente_da_erro(dados_mini):
    r = Registo("comunidade", [Item("novo", "Zz_10", "X", titulo_en="", origem="secclass")])
    a = aplicar(r, dados_mini)
    assert a.erros[0].regra == "tabela-inexistente" and a.erros[0].codigo == "Zz_10"
    assert a.dados == dados_mini


def test_aplicar_tabelas_novas_cria_csv_vazio(dados_mini):
    nt = {"prefixo": "Zz", "nome": "Nova", "folha": "Zz-Nova", "descricao": "d", "ordem": 99}
    r = Registo("estrutural", [], tabelas_novas=[nt])
    a = aplicar(r, dados_mini)
    assert a.dados.metadado("Zz").nome == "Nova" and a.dados.tabelas["Zz"] == []
    # idempotente
    b = aplicar(r, a.dados)
    assert len([m for m in b.dados.metadados if m.prefixo == "Zz"]) == 1


def test_corpo_gravado_pelo_editor_web_com_crlf():
    """O editor do GitHub devolve o corpo com `\\r\\n`: o registo continua a ler-se (e a sincronização seguinte
    volta a gravá-lo com `\\n`)."""
    r = Registo("revisao", [Item("titulo", "Pr_15", "Produtos", de="Produtos preparatórios", racional="a\nb")],
                lote=3, total_lotes=9)
    corpo = corpo_pr(r)
    assert ler_corpo_pr(corpo.replace("\n", "\r\n")) == r
    assert ler_corpo_pr("Notas do administrador.\r\n\r\n" + corpo.replace("\n", "\r\n") + "\r\n") == r


def test_registo_antigo_sem_proposta_original_continua_a_ler_se():
    """Os registos de antes de `para_original` (e os itens sem `/alterar`) não têm o campo."""
    r = Registo("comunidade", [Item("titulo", "Pr_15", "Admin", de="Y", estado="alterada", decidido_por="rui")], issue=4)
    corpo = corpo_pr(r)
    assert '"para_original"' not in corpo
    lido = ler_corpo_pr(corpo)
    assert lido == r and lido.itens[0].para_original is None


def test_registo_com_proposta_original_ida_e_volta():
    r = Registo("manual", [Item("titulo", "Pr_15", "Admin", de="Y", estado="alterada", para_original="Da Ana")],
                pr_origem=5)
    assert '"para_original": "Da Ana"' in corpo_pr(r)
    assert ler_corpo_pr(corpo_pr(r)) == r
