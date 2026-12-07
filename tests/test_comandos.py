import copy

from secclass.comandos import Comando, executar, ler_comandos
from secclass.registo import Item, Registo, corpo_pr


def _reg(*itens):
    return Registo("manual", list(itens))


def _titulo(dm, codigo):
    return dm.termo(codigo).titulo_pt


def test_le_varios_comandos_virgulas_e_motivo():
    c = ler_comandos("/rejeitar Pr_15, pr_15_31 — não é uso corrente\n/alterar Pr_20 = Produtos  ")
    assert c[0] == Comando("rejeitar", ["Pr_15", "pr_15_31"], motivo="não é uso corrente")
    assert c[1] == Comando("alterar", ["Pr_20"], titulo="Produtos")


def test_ignora_citacoes_e_blocos_de_codigo():
    assert ler_comandos("> /rejeitar Pr_15\n```\n/repor Pr_15\n```") == []


def test_ignora_citacao_com_espacos_tabs_indentacao_e_meio_da_linha():
    texto = "  > /rejeitar Pr_15\n    /rejeitar Pr_15\n\t/rejeitar Pr_15\ntexto /rejeitar Pr_15\n/foo Pr_15"
    assert ler_comandos(texto) == []


def test_blocos_com_til_e_fecho_correspondente():
    texto = "~~~\n/rejeitar A\n```\n/rejeitar B\n~~~\n/repor C"
    assert ler_comandos(texto) == [Comando("repor", ["C"])]


def test_nome_sem_distincao_de_maiusculas_ate_tres_espacos_e_crlf():
    c = ler_comandos("   /Rejeitar Pr_15\r\n/ATUALIZAR\r\n")
    assert c == [Comando("rejeitar", ["Pr_15"]), Comando("atualizar", [])]


def test_separadores_de_motivo():
    for sep in ["—", "–", "--", " — ", "—x"]:
        c = ler_comandos(f"/rejeitar Pr_15 {sep} razão ")[0]
        assert c.codigos == ["Pr_15"]
        assert c.motivo.endswith("razão") or c.motivo == "razão"
    assert ler_comandos("/rejeitar Pr_15--razão")[0].motivo == "razão"
    assert ler_comandos("/rejeitar Pr_15")[0].motivo == ""


def test_comandos_sem_codigos_sao_devolvidos_vazios():
    assert ler_comandos("/rejeitar\n/repor") == [Comando("rejeitar", []), Comando("repor", [])]


def test_atualizar_ignora_argumentos():
    assert ler_comandos("/atualizar agora por favor") == [Comando("atualizar", [])]


def test_alterar_le_codigo_e_titulo():
    assert ler_comandos("/alterar Pr_20 = A = B") == [Comando("alterar", ["Pr_20"], titulo="A = B")]


def test_executar_rejeitar_repor_alterar(dados_mini):
    r = _reg(
        Item("titulo", "Pr_15", "Novo 15", de="velho"),
        Item("titulo", "Pr_20", "Novo 20", de="velho"),
        Item("titulo", "Co_20", "Novo CO", de="velho"),
    )
    r2, msgs = executar(r, [Comando("rejeitar", ["pr_15"], motivo="não serve")], "ana", dados_mini)
    assert msgs == []
    i = r2.itens[0]
    assert (i.estado, i.motivo, i.decidido_por) == ("rejeitada", "não serve", "ana")

    r3, msgs = executar(r2, [Comando("repor", ["Pr_15"])], "rui", dados_mini)
    assert msgs == []
    i = r3.itens[0]
    assert (i.estado, i.motivo, i.decidido_por) == ("proposta", "", "")
    assert i.de == _titulo(dados_mini, "Pr_15")

    r4, msgs = executar(r3, [Comando("alterar", ["Pr_20"], titulo="  Meu título ")], "rui", dados_mini)
    assert msgs == []
    i = r4.itens[1]
    assert (i.para, i.estado, i.decidido_por, i.motivo) == ("Meu título", "alterada", "rui", "")


def test_executar_nao_altera_a_entrada(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y"))
    antes = copy.deepcopy(r)
    r2, _ = executar(r, [Comando("rejeitar", ["Pr_15"])], "ana", dados_mini)
    assert r == antes and r2 is not r


def test_codigo_fora_da_sugestao_gera_mensagem(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y"))
    r2, msgs = executar(r, [Comando("rejeitar", ["Pr_x", "pr_15"])], "ana", dados_mini)
    assert msgs == ["Pr_x não faz parte desta sugestão."]
    assert r2.itens[0].estado == "rejeitada"


def test_varios_itens_com_o_mesmo_codigo(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y"), Item("novo", "Pr_15", "Z"))
    r2, _ = executar(r, [Comando("rejeitar", ["PR_15"])], "ana", dados_mini)
    assert [i.estado for i in r2.itens] == ["rejeitada", "rejeitada"]


def test_repor_desatualizada_e_codigo_inexistente_em_main(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y", estado="desatualizada", motivo="m"),
             Item("novo", "Pr_99_99", "Z", estado="rejeitada", motivo="m", decidido_por="a"))
    r2, _ = executar(r, [Comando("repor", ["Pr_15", "Pr_99_99"])], "rui", dados_mini)
    assert r2.itens[0].estado == "proposta" and r2.itens[0].de == _titulo(dados_mini, "Pr_15")
    assert r2.itens[0].motivo == ""
    assert r2.itens[1].estado == "proposta" and r2.itens[1].de is None


def test_repor_em_proposta_ou_alterada_so_atualiza_de(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y", estado="alterada", motivo="m", decidido_por="a"),
             Item("titulo", "Pr_20", "X", de="Y"))
    r2, _ = executar(r, [Comando("repor", ["Pr_15", "Pr_20"])], "rui", dados_mini)
    a = r2.itens[0]
    assert (a.estado, a.motivo, a.decidido_por) == ("alterada", "m", "a")
    assert a.de == _titulo(dados_mini, "Pr_15")
    assert r2.itens[1].estado == "proposta" and r2.itens[1].de == _titulo(dados_mini, "Pr_20")


def test_alterar_invalidos_nao_mudam_nada(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y"), Item("titulo", "Pr_20", "X", de="Y"))
    cmds = [Comando("alterar", ["Pr_15", "Pr_20"], titulo="T"),
            Comando("alterar", ["Pr_15"], titulo=None),
            Comando("alterar", ["Pr_15"], titulo="  "),
            Comando("alterar", [], titulo="T")]
    r2, msgs = executar(r, cmds, "rui", dados_mini)
    assert r2 == r
    assert len(msgs) == 4 and all(m for m in msgs)


def test_alterar_sem_igual_e_lido_sem_titulo():
    assert ler_comandos("/alterar Pr_15 Produtos") == [Comando("alterar", ["Pr_15", "Produtos"], titulo=None)]


def test_sem_codigos_gera_mensagem_e_atualizar_nao_muda(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "X", de="Y"))
    r2, msgs = executar(r, [Comando("rejeitar", []), Comando("repor", []), Comando("atualizar", [])], "a", dados_mini)
    assert r2 == r
    assert len(msgs) == 2


def test_ajuda_mostra_separador_do_motivo():
    assert "/rejeitar <códigos> — motivo opcional" in corpo_pr(_reg())


def test_alterar_guarda_a_proposta_original_do_contribuidor(dados_mini):
    r = _reg(Item("titulo", "Pr_15", "Proposta da Ana", de=_titulo(dados_mini, "Pr_15")))
    r2, _ = executar(r, [Comando("alterar", ["Pr_15"], titulo="Primeira")], "rui", dados_mini)
    assert (r2.itens[0].para, r2.itens[0].para_original) == ("Primeira", "Proposta da Ana")
    # um segundo /alterar (ou /rejeitar e /repor) não perde a proposta original
    r3, _ = executar(r2, [Comando("alterar", ["Pr_15"], titulo="Segunda"), Comando("rejeitar", ["Pr_15"]),
                          Comando("repor", ["Pr_15"])], "rui", dados_mini)
    assert (r3.itens[0].para, r3.itens[0].para_original) == ("Segunda", "Proposta da Ana")
    assert r.itens[0].para_original is None  # a entrada não muda


def test_alterar_desatualizada_atualiza_de_como_repor(dados_mini):
    """M4: sem isto, o item alterado voltava a ficar desatualizado na sincronização seguinte."""
    r = _reg(Item("titulo", "Pr_15", "X", de="Título antigo", estado="desatualizada", motivo="m"),
             Item("novo", "Pr_99_99", "Z", estado="desatualizada", motivo="m"))
    r2, msgs = executar(r, [Comando("alterar", ["Pr_15"], titulo="Novo"), Comando("alterar", ["Pr_99_99"], titulo="W")],
                        "rui", dados_mini)
    assert msgs == []
    a, b = r2.itens
    assert (a.estado, a.para, a.de, a.motivo) == ("alterada", "Novo", _titulo(dados_mini, "Pr_15"), "")
    assert (b.estado, b.para, b.de) == ("alterada", "W", None)
