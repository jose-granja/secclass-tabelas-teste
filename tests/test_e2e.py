"""Verificação ponta a ponta (`secclass.e2e`): só a lógica local, com um `gh` falso; nada fala com o GitHub."""
import base64
import json
import re
from dataclasses import replace
from datetime import date
from urllib.parse import quote

import pytest

from secclass.dados import Dados, Termo
from secclass.e2e import (MOTIVO, ErroGh, Esperas, Falha, Gh, Ignorada, Resultado, Sessao, codigo_novo_livre,
                          com_limpeza, em_falta_no_changelog, escolher_pares, executar, linha_publicada,
                          lote_para_comandos, main, meses_de_publicacao, pares_adjacentes, problema_desatualizada,
                          recusa_merge_sem_admin, restos_da_verificacao, v10_site)
from secclass.excel import gerar_csv
from secclass.publicar import Alteracao, escrever_alteracoes
from secclass.registo import Item, Registo, aplicar, corpo_pr

REPO = "dono/teste"


def _sem_gh(args, entrada=None, ambiente=None):
    raise AssertionError(f"o gh não devia ser chamado: {args}")


class FalsoGh:
    """Executor falso do `gh`: responde a `gh api <caminho>` (sem a query) com o JSON preparado e aos outros
    comandos pelas duas primeiras palavras (por exemplo `pr merge`); uma resposta chamável recebe os argumentos."""

    def __init__(self, respostas: dict):
        self.respostas = respostas
        self.chamadas: list[list[str]] = []

    def __call__(self, args, entrada=None, ambiente=None):
        self.chamadas.append(args)
        caminho = next((a for a in args if a.startswith("repos/") or a == "user"), " ".join(args[:2])).split("?")[0]
        resposta = self.respostas[caminho]
        if callable(resposta):  # uma resposta que depende do pedido (do método, por exemplo) ou do que já se fez
            resposta = resposta(args)
        if isinstance(resposta, Resultado):
            return resposta
        return Resultado(0, resposta if isinstance(resposta, str) else json.dumps(resposta), "")


def _sem_esperar() -> Esperas:
    return Esperas(limite=0, intervalo=0, dormir=lambda s: None)


def test_dry_run_lista_verificacoes(capsys):
    assert main([REPO, "--dry-run"], correr=_sem_gh) == 0
    numeradas = [l.strip() for l in capsys.readouterr().out.splitlines() if re.match(r"\s*\d+\. ", l)]
    esperadas = [["alterar título", "`verificar` do workflow ignorado", "desatualiza outra sugestão"],
                 ["Pr_99_99"], ["sem código pai", "com o código pai", "Merge"], ["importar"],
                 ["/rejeitar, /repor, /alterar e /atualizar", "vermelho", "sem --admin é recusado"],
                 ["segunda conta"], ["linhas adjacentes"],
                 ["Versão 2.1", "«adicionado»", "cada alteração aceite com quem a propôs"],
                 ["fork", "a válida é convertida", "a inválida recebe a explicação em português"],
                 ["Site", "depois da versão 2.1", "o bot pede a reconstrução", "serve os dados da nova versão"]]
    assert len(numeradas) == 10
    for k, (linha, fragmentos) in enumerate(zip(numeradas, esperadas), start=1):
        assert linha.startswith(f"{k}. ") and all(f in linha for f in fragmentos), linha


def test_dry_run_com_outra_versao(capsys):
    assert main([REPO, "--dry-run", "--versao", "2.2"], correr=_sem_gh) == 0
    saida = capsys.readouterr().out
    assert "Versão 2.2" in saida and "Versão 2.1" not in saida


def test_recusa_um_repositorio_sem_os_dados_ficticios(capsys):
    real = base64.b64encode("O sistema de classificação SECClasS é ...".encode("utf-8")).decode("ascii")
    falso = FalsoGh({"user": {"login": "admin"},
                     f"repos/{REPO}/contents/tabelas/introducao.md": {"content": real, "sha": "abc"}})
    assert main([REPO], correr=falso, esperas=_sem_esperar()) == 2
    assert "dados fictícios" in capsys.readouterr().err
    assert len(falso.chamadas) == 2  # nada foi criado nem alterado


def _pr(numero, ramo, registo, autor="github-actions[bot]", repo_cabeca=REPO):
    return {"number": numero, "user": {"login": autor}, "body": corpo_pr(registo), "state": "open", "labels": [],
            "head": {"ref": ramo, "sha": f"sha{numero}", "repo": {"full_name": repo_cabeca}},
            "base": {"ref": "main", "repo": {"full_name": REPO}}}


def test_lotes_abertos_leem_o_registo_so_das_prs_do_bot():
    lote = Registo("revisao", [Item("titulo", "Pr_20_85_12", "Painéis", de="Painéis, aglomerados")], lote=3,
                   total_lotes=11)
    prs = [
        _pr(7, "revisao/lote-003", lote),
        _pr(8, "revisao/lote-004", lote),  # o ramo não é o do lote do registo
        _pr(9, "revisao/lote-003", lote, autor="alguem"),  # uma pessoa a copiar o registo
        _pr(10, "revisao/lote-003", lote, repo_cabeca="alguem/teste"),  # de um fork
    ]
    s = Sessao(Gh(REPO, FalsoGh({f"repos/{REPO}/pulls": prs})), "admin", "2.1", _sem_esperar())
    lotes = s.lotes_abertos()
    assert list(lotes) == [7]
    assert lotes[7][1] == lote


def test_espera_esgotada_falha_com_o_motivo():
    agora = [0.0]
    esperas = Esperas(limite=300, intervalo=10, dormir=lambda t: agora.__setitem__(0, agora[0] + t),
                      relogio=lambda: agora[0])
    falso = FalsoGh({f"repos/{REPO}/actions/workflows/bot.yml/runs":
                     {"workflow_runs": [{"id": 1, "status": "in_progress"}]}})
    s = Sessao(Gh(REPO, falso), "admin", "2.1", esperas)
    with pytest.raises(Falha, match=r"continua a correr ao fim de 5 min"):
        s.esperar_bot_parado()
    assert len(falso.chamadas) == 31  # aos 0, 10, ..., 300 segundos
    assert esperas.ate("nunca", lambda: "pronto") == "pronto"


def test_espera_repete_um_erro_passageiro_do_gh():
    respostas = iter([ErroGh("gh api: HTTP 502"), None, "pronto"])

    def instavel():
        r = next(respostas)
        if isinstance(r, Exception):
            raise r
        return r
    assert Esperas(limite=60, intervalo=0, dormir=lambda t: None).ate("nunca", instavel) == "pronto"

    def sempre_erro():
        raise ErroGh("gh api: HTTP 502")
    with pytest.raises(Falha, match=r"^a API não respondeu ao fim de 0 min \(último erro: gh api: HTTP 502\)$"):
        _sem_esperar().ate("a API não respondeu", sempre_erro)


def _dados(*codigos: str) -> Dados:
    tabelas: dict[str, list[Termo]] = {}
    for c in codigos:
        tabelas.setdefault(c.split("_")[0], []).append(Termo(c, f"título {c}", "", len(c.split("_")), "uniclass", ""))
    return Dados(tabelas=tabelas)


def _lote(n: int, *itens: tuple[str, str]) -> Registo:
    return Registo("revisao", [Item(tipo, codigo, f"novo {codigo}") for tipo, codigo in itens], lote=n)


def test_pares_de_lotes_com_linhas_adjacentes():
    # a disposição dos dados fictícios: cada lote é uma PR (número = 10 + lote)
    main = _dados("Co_20", "Co_20_10", "Co_20_60", "Co_20_60_99",
                  "Pr_15", "Pr_15_31", "Pr_15_31_04", "Pr_15_31_04_02", "Pr_15_31_04_03", "Pr_20", "Pr_20_85",
                  "Pr_20_85_12", "SL_20", "SL_20_10", "SL_20_10_30")
    lotes = {11: _lote(1, ("titulo", "SL_20_10_30")), 12: _lote(2, ("titulo", "Pr_15_31_04_03")),
             13: _lote(3, ("titulo", "Pr_20_85_12")), 14: _lote(4, ("titulo", "Co_20_10")),
             15: _lote(5, ("titulo", "Co_20_60_99")), 16: _lote(6, ("titulo", "Pr_20_85")),
             17: _lote(7, ("novo", "Pr_15_31_04_04")), 18: _lote(8, ("novo", "Co_20_60_10")),
             19: _lote(9, ("novo", "SL_20_20"))}
    pares = pares_adjacentes(main, lotes)
    # cada par vem pela ordem das linhas no ficheiro (primeiro a PR da linha de cima)
    assert pares == [(11, 19), (12, 17), (16, 13), (18, 15)]
    assert escolher_pares(pares) == [(11, 19), (12, 17)]
    # os códigos novos da verificação 3 (Pr_20_90, Pr_20_91, ...) ficam depois de todos: os pares não mudam
    com_novos = _dados(*(t.codigo for termos in main.tabelas.values() for t in termos), "Pr_20_90", "Pr_20_91")
    assert pares_adjacentes(com_novos, lotes) == pares
    # uma proposta rejeitada já não está no ramo: não conta
    lotes[19].itens[0].estado = "rejeitada"
    assert (11, 19) not in pares_adjacentes(main, lotes)


def test_resultado_e_codigo_de_saida(capsys):
    def ok(s):
        return "tudo bem"

    def falha(s):
        raise Falha("o bot não respondeu")

    def ignorada(s):
        raise Ignorada("sem --outra-conta")

    assert executar(None, [("a", ok), ("b", falha), ("c", ignorada)]) == 1
    saida = capsys.readouterr().out
    assert "OK: tudo bem" in saida and "FALHOU: o bot não respondeu" in saida
    assert "IGNORADA: sem --outra-conta" in saida and "1 OK, 1 falhou, 1 ignorada" in saida
    assert executar(None, [("a", ok), ("c", ignorada)]) == 0


def test_lote_para_os_comandos_tem_uma_folha_e_um_pai_com_filhos():
    so_um = _lote(1, ("titulo", "SL_20_10_30"))
    pc = _lote(10, ("novo", "PC_10"), ("novo", "PC_10_10"), ("novo", "PC_10_10_10"), ("novo", "PC_10_20"))
    assert lote_para_comandos({11: ({}, so_um)}) is None  # rejeitar a única proposta fecharia a PR
    assert lote_para_comandos({11: ({}, so_um), 20: ({}, pc)}) == (20, "PC_10_10_10", "PC_10")
    pc.itens[0].estado = "rejeitada"  # um pai já rejeitado não conta
    assert lote_para_comandos({20: ({}, pc)}) == (20, "PC_10_10_10", "PC_10_10")


def test_lote_a_vermelho_nao_se_funde_sem_admin():
    recusa = "X Pull request dono/teste#7 is not mergeable: the base branch policy prohibits the merge."
    falso = FalsoGh({f"repos/{REPO}/pulls/7": {"number": 7, "state": "open", "merged": False,
                                                "mergeable_state": "blocked"},
                     "pr merge": Resultado(1, "", recusa)})
    s = Sessao(Gh(REPO, falso), "admin", "2.1", _sem_esperar())
    assert "base branch policy prohibits the merge" in recusa_merge_sem_admin(s, 7)
    assert ["pr", "merge", "7", "--repo", REPO, "--squash"] in falso.chamadas  # nunca com --admin
    falso.respostas["pr merge"] = Resultado(0, "", "")
    with pytest.raises(Falha, match="sem --admin"):
        recusa_merge_sem_admin(s, 7)
    # sem o bloqueio da proteção de main, nem se tenta o Merge
    falso.respostas[f"repos/{REPO}/pulls/7"]["mergeable_state"] = "clean"
    falso.chamadas.clear()
    with pytest.raises(Falha, match="não ficou bloqueada pela proteção de main"):
        recusa_merge_sem_admin(s, 7)
    assert not any(c[:2] == ["pr", "merge"] for c in falso.chamadas)


def _validacao_falsa(conclusao: str = "skipped", url_do_bot: str | None = None) -> tuple[FalsoGh, list[str]]:
    """O `gh` de uma PR do bot (#5): cada etiqueta posta ou retirada dispara uma execução nova da validação."""
    feito: list[str] = []
    rotulos = f"repos/{REPO}/issues/5/labels"

    def etiqueta(args):
        feito.append(args[args.index("-X") + 1])
        return []

    def execucoes(args):
        ids = [1] + [2 + k for k in range(len(feito))]
        return {"workflow_runs": [{"id": i, "status": "completed", "event": "pull_request_target"}
                                  for i in reversed(ids)]}

    def trabalhos(args):
        return {"jobs": [{"name": "verificar", "conclusion": conclusao}]}

    falso = FalsoGh({
        f"repos/{REPO}/actions/workflows/validar.yml/runs": execucoes,
        f"repos/{REPO}/actions/runs/2/jobs": trabalhos, f"repos/{REPO}/actions/runs/3/jobs": trabalhos,
        rotulos: etiqueta, f"{rotulos}/{quote('prioridade:baixa', safe='')}": etiqueta,
        f"repos/{REPO}/commits/sha5/statuses": [],
        f"repos/{REPO}/commits/sha5/status": {"statuses": [{"context": "validar", "state": "success",
                                                            "target_url": url_do_bot}]},
    })
    return falso, feito


def test_validacao_ignorada_na_pr_do_bot_ao_por_e_retirar_uma_etiqueta():
    pr = {"number": 5, "title": "Sugestão #4 · Pr_15_31 · novo título PT", "head": {"ref": "sugestao/issue-4",
                                                                                     "sha": "sha5"}}
    falso, feito = _validacao_falsa()
    s = Sessao(Gh(REPO, falso), "admin", "2.1", _sem_esperar())
    assert "ignorado" in s.sem_validacao_do_workflow(pr)
    assert feito == ["POST", "DELETE"]  # a etiqueta fica retirada

    # o `verificar` correu: falha, e a etiqueta é retirada na mesma
    falso, feito = _validacao_falsa(conclusao="success")
    s = Sessao(Gh(REPO, falso), "admin", "2.1", _sem_esperar())
    with pytest.raises(Falha, match=r"o trabalho `verificar` correu .* \(limpeza: etiqueta"):
        s.sem_validacao_do_workflow(pr)
    assert feito == ["POST", "DELETE"]

    # o `validar` da cabeça é do workflow, não do bot
    falso, _ = _validacao_falsa(url_do_bot=f"https://github.com/{REPO}/actions/runs/9")
    s = Sessao(Gh(REPO, falso), "admin", "2.1", _sem_esperar())
    with pytest.raises(Falha, match="não é o do bot"):
        s.sem_validacao_do_workflow(pr)


def test_validacao_que_nao_corre_falha_sem_nota_de_sucesso():
    pr = {"number": 5, "title": "t", "head": {"ref": "sugestao/issue-4", "sha": "sha5"}}
    falso, feito = _validacao_falsa()
    falso.respostas[f"repos/{REPO}/actions/workflows/validar.yml/runs"] = {"workflow_runs": []}
    s = Sessao(Gh(REPO, falso), "admin", "2.1", _sem_esperar())
    with pytest.raises(Falha, match=r"o workflow de validação não correu depois de .* ao fim de 0 min"):
        s.sem_validacao_do_workflow(pr)
    assert feito == ["POST", "DELETE"]


def test_com_limpeza_junta_o_que_fez_ao_motivo():
    limpezas: list[str] = []

    def limpar():
        limpezas.append("x")
        return "PC_10 reposto"
    assert com_limpeza(lambda: "feito", limpar) == "feito" and limpezas == []

    def falha():
        raise Falha("a PR #7 não ficou bloqueada")
    with pytest.raises(Falha, match=r"^a PR #7 não ficou bloqueada \(limpeza: PC_10 reposto\)$"):
        com_limpeza(falha, limpar)
    assert limpezas == ["x"]

    def limpeza_falhada():
        raise ErroGh("gh api: HTTP 502")
    with pytest.raises(Falha, match=r"\(limpeza: também falhou: gh api: HTTP 502\)$"):
        com_limpeza(falha, limpeza_falhada)

    def inesperado():
        raise KeyError("head")
    with pytest.raises(KeyError):
        com_limpeza(inesperado, limpar)
    assert limpezas == ["x", "x"]


def test_restos_da_verificacao_sao_as_rejeicoes_com_o_motivo_dela():
    pc = _lote(10, ("novo", "PC_10"), ("novo", "PC_10_10"), ("novo", "PC_10_20"))
    assert restos_da_verificacao({20: ({}, pc)}) == {}
    pc.itens[0].estado, pc.itens[0].motivo = "rejeitada", MOTIVO  # deixado por uma execução interrompida
    pc.itens[2].estado, pc.itens[2].motivo = "rejeitada", "decisão de um administrador"
    assert restos_da_verificacao({11: ({}, _lote(1, ("titulo", "SL_20_10_30"))), 20: ({}, pc)}) == {20: ["PC_10"]}


def test_codigo_novo_livre_tem_pai_e_nao_esta_proposto():
    main = _dados("Pr_20", "Pr_20_85", "Pr_20_85_12")
    assert codigo_novo_livre(main, set()) == "Pr_20_90"
    assert codigo_novo_livre(_dados("Pr_20", "Pr_20_90"), {"Pr_20_91"}) == "Pr_20_92"
    assert codigo_novo_livre(_dados("Pr_20", *(f"Pr_20_{k}" for k in range(90, 100))), set()) is None
    assert codigo_novo_livre(_dados("Pr_15"), set()) is None  # sem o código pai


def test_sugestao_desatualizada_como_o_bot_a_marca():
    antes = _dados("Pr_15", "Pr_15_31")
    sugestao = Registo("comunidade", [Item("titulo", "Pr_15_31", "Produtos de tijolo cerâmico",
                                           de="título Pr_15_31", autor="admin")], issue=4)
    depois = _dados("Pr_15", "Pr_15_31")
    depois.tabelas["Pr"][1] = replace(depois.tabelas["Pr"][1], titulo_pt="Produtos em tijolo")  # a outra foi aceite
    pr = _pr(6, "sugestao/issue-4", aplicar(sugestao, depois).registo)
    assert problema_desatualizada(pr, "Pr_15_31", "Produtos em tijolo") is None
    pr_antes = _pr(6, "sugestao/issue-4", aplicar(sugestao, antes).registo)
    assert "«proposta»" in problema_desatualizada(pr_antes, "Pr_15_31", "Produtos em tijolo")
    copia = _pr(6, "sugestao/issue-4", aplicar(sugestao, depois).registo, autor="alguem")  # não é do bot
    assert "sem registo" in problema_desatualizada(copia, "Pr_15_31", "Produtos em tijolo")


def test_changelog_lista_cada_alteracao_aceite_com_quem_a_propos(tmp_path):
    alts = [Alteracao("Pr", "Produtos", "Pr_15_31", "título", "Produtos de tijolo", "Produtos em tijolo",
                      "Brick products", "admin", "admin", 12),
            Alteracao("Pr", "Produtos", "Pr_20_90", "novo código", "", "Produtos de madeira de ensaio",
                      "Test timber products", "admin", "admin", 14),
            Alteracao("SL", "Espaços", "SL_20_20", "novo código", "", "Espaços de informação",
                      "Information spaces", "Revisão linguística v2.0 (assistida por IA)", "admin", 19)]
    md, _ = escrever_alteracoes(alts, "2.1", tmp_path, REPO)
    texto = md.read_text(encoding="utf-8")
    aceites = [("Pr_15_31", "admin", "Produtos em tijolo"), ("Pr_20_90", "admin", "Produtos de madeira de ensaio"),
               ("SL_20_20", "Revisão linguística v2.0 (assistida por IA)", "Espaços de informação")]
    assert em_falta_no_changelog(texto, aceites) == []
    em_falta = em_falta_no_changelog(texto, [("Pr_15_31", "outra", "Produtos em tijolo"), ("Co_20", "admin", "x")])
    assert len(em_falta) == 2 and "outra" in em_falta[0] and "Co_20" in em_falta[1]


def test_adicionado_publicado(tmp_path):
    assert meses_de_publicacao("2026-11-30T23:59:59Z", date(2026, 12, 1)) == {"Novembro 2026", "Dezembro 2026"}
    d = _dados("Pr_20", "Pr_20_90")
    d.tabelas["Pr"][1] = Termo("Pr_20_90", "Produtos de madeira de ensaio", "Test timber products", 3, "secclass",
                               "Dezembro 2026")
    gerar_csv(d, tmp_path / "t.csv")
    texto = (tmp_path / "t.csv").read_bytes().decode("utf-8")  # com o BOM, como vem da release
    linha = linha_publicada(texto, "Pr_20_90")
    assert linha["Titulo Uniclass"] == "Termo introduzido pelo SECCLASS em Dezembro 2026 (Test timber products)"
    assert linha_publicada(texto, "Pr_20_91") is None


# ---- verificação 10: o site serve a versão publicada ----------------------------------------------------

SITE = "https://dono.github.io/secclass-teste/"
LIBERTADA = "2026-12-08T10:00:00Z"


def _relogio() -> tuple[Esperas, list[float]]:
    agora = [0.0]
    dormidas: list[float] = []

    def dormir(t):
        dormidas.append(t)
        agora[0] += t

    return Esperas(limite=300, intervalo=10, dormir=dormir, relogio=lambda: agora[0]), dormidas


def _gh_do_site(runs, pages=None, tag=True):
    respostas = {
        f"repos/{REPO}/git/ref/tags/v2.1": (lambda a: {"ref": "refs/tags/v2.1"}) if tag else
        Resultado(1, "", "gh: Not Found (HTTP 404)"),
        f"repos/{REPO}/pages": Resultado(1, "", "gh: Not Found (HTTP 404)") if pages is None else pages,
        f"repos/{REPO}/releases/tags/v2.1": {"created_at": LIBERTADA},
        f"repos/{REPO}/actions/workflows/site.yml/runs": runs,
    }
    return FalsoGh(respostas)


def _dados_do_site(manifestos, termos=("a",)):
    """Um `ler_url` falso: os manifestos por ordem (o último repete-se) e o ficheiro da versão."""
    pedidos: list[str] = []
    fila = list(manifestos)

    def ler(url):
        pedidos.append(url)
        if "manifesto.json" in url:
            return json.dumps({"atual": fila.pop(0) if len(fila) > 1 else fila[0]}).encode()
        return json.dumps({"termos": list(termos)}).encode()

    ler.pedidos = pedidos
    return ler


def _execucao(estado="completed", conclusao="success", criada="2026-12-08T10:00:05Z", n=7):
    return {"id": n, "status": estado, "conclusion": conclusao, "created_at": criada,
            "html_url": f"https://github.com/{REPO}/actions/runs/{n}"}


def _sessao_site(falso, ler_url, esperas):
    return Sessao(Gh(REPO, falso), "admin", "2.1", esperas, ler_url=ler_url)


def test_v10_sem_tag_falha_com_explicacao():
    falso = _gh_do_site({"workflow_runs": []}, tag=False)
    s = _sessao_site(falso, _dados_do_site(["2.1"]), _sem_esperar())
    with pytest.raises(Falha, match="a tag v2.1 não existe: esta verificação precisa da 8"):
        v10_site(s)


def test_v10_sem_pages_falha_com_explicacao():
    falso = _gh_do_site({"workflow_runs": []})
    s = _sessao_site(falso, _dados_do_site(["2.1"]), _sem_esperar())
    with pytest.raises(Falha, match="o GitHub Pages não está ativo: corra o configurar_github.sh com «public»"):
        v10_site(s)


def test_v10_espera_pelo_despacho_e_pelos_dados():
    esperas, dormidas = _relogio()
    respostas = iter([{"workflow_runs": []},  # ainda não há execução
                      {"workflow_runs": [_execucao("in_progress", None)]},  # a correr
                      {"workflow_runs": [_execucao("completed", "success", "2026-12-08T09:00:00Z", 3)]},  # antiga
                      {"workflow_runs": [_execucao("completed", "success", "2026-12-08T09:00:00Z", 3),
                                         _execucao()]}])
    falso = _gh_do_site(lambda a: next(respostas), pages={"html_url": SITE})
    ler = _dados_do_site(["2.0", "2.0", "2.1"], termos=("a", "b", "c"))
    nota = v10_site(_sessao_site(falso, ler, esperas))
    assert "/actions/runs/7" in nota and "3 termos" in nota
    assert len(dormidas) == 3 + 2  # 3 esperas pela execução, 2 pelo manifesto
    manifestos = [u for u in ler.pedidos if "manifesto.json" in u]
    assert len(manifestos) == 3 and all(re.fullmatch(re.escape(SITE) + r"dados/manifesto\.json\?t=\d+", u)
                                         for u in manifestos)
    assert ler.pedidos[-1].startswith(SITE + "dados/2.1.json?t=")


def test_v10_despacho_falhado():
    falso = _gh_do_site({"workflow_runs": [_execucao("completed", "failure")]}, pages={"html_url": SITE})
    ler = _dados_do_site(["2.1"])
    with pytest.raises(Falha, match=rf"https://github.com/{REPO}/actions/runs/7"):
        v10_site(_sessao_site(falso, ler, _relogio()[0]))
    assert ler.pedidos == []  # nem chega ao site


def test_v10_o_site_ainda_a_falhar_tenta_de_novo():
    from urllib.error import URLError
    esperas, _ = _relogio()
    falso = _gh_do_site({"workflow_runs": [_execucao()]}, pages={"html_url": SITE})
    chamadas = []

    def ler(url):
        chamadas.append(url)
        if len(chamadas) == 1:
            raise URLError("ainda não")
        if len(chamadas) == 2:
            return b"<html>"  # um JSON estragado
        return json.dumps({"atual": "2.1", "termos": ["x"]}).encode()

    assert "1 termos" in v10_site(_sessao_site(falso, ler, esperas))


def test_v10_resposta_cortada_a_meio_tenta_de_novo():
    import http.client
    esperas, dormidas = _relogio()
    falso = _gh_do_site({"workflow_runs": [_execucao()]}, pages={"html_url": SITE})
    chamadas = []

    def ler(url):
        chamadas.append(url)
        if len(chamadas) == 1:
            raise http.client.IncompleteRead(b'{"atu', 100)  # o Pages a meio de publicar
        return json.dumps({"atual": "2.1", "termos": ["x"]}).encode()

    assert "1 termos" in v10_site(_sessao_site(falso, ler, esperas))
    assert len(chamadas) == 3 and len(dormidas) == 1  # o manifesto duas vezes, depois o ficheiro da versão


def test_v10_endereco_do_site_sem_barra_final():
    falso = _gh_do_site({"workflow_runs": [_execucao()]}, pages={"html_url": SITE.rstrip("/")})
    ler = _dados_do_site(["2.1"])
    assert "1 termos" in v10_site(_sessao_site(falso, ler, _relogio()[0]))
    assert ler.pedidos[0].startswith(SITE + "dados/manifesto.json?t=")
    assert ler.pedidos[-1].startswith(SITE + "dados/2.1.json?t=")


def test_esperar_com_limite_proprio():
    esperas, dormidas = _relogio()
    s = Sessao(Gh(REPO, _sem_gh), "admin", "2.1", esperas)
    with pytest.raises(Falha, match="ao fim de 10 min"):
        s.esperar("nunca", lambda: None, limite=600)
    assert sum(dormidas) == 600
    assert esperas.limite == 300
    dormidas.clear()
    with pytest.raises(Falha, match="ao fim de 5 min"):
        s.esperar("nunca de novo", lambda: None)
    assert sum(dormidas) == 300
