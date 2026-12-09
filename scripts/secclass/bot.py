"""Bot do SECClasS: trata os eventos do GitHub e mantém as PRs de sugestão.

Todas as PRs de sugestão são do bot: o ramo é sempre reconstruído a partir do registo oculto
no corpo da PR mais a `main` atual (`sincronizar`), e o estado `validar` é posto pelo próprio
bot, porque as PRs criadas com o `GITHUB_TOKEN` não disparam workflows.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sys
import traceback
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from secclass.comandos import Comando, descrever_decisao, executar, ler_comandos, manter_decisoes
from secclass.dados import Dados, ficheiros_de_dados
from secclass.formularios import item_de_issue
from secclass.git_ops import RAMOS_DO_BOT, ErroGit, RepoGit
from secclass.github_api import GitHub
from secclass.publicar import (atribuicoes, calcular_alteracoes, corpo_release, corpo_versao, data_utc,
                               ficheiros_release, numeros_versao, preparar_versao, problemas_versao, proxima_versao)
from secclass.registo import Aplicacao, Item, Registo, aplicar, corpo_pr, ler_corpo_pr
from secclass.revisao import (RAMO_ESTRUTURAL, ROTULO_REVISAO, TITULO_ESTRUTURAL, corpo_ingleses, ingleses_alterados,
                              ler_lotes, nomes_tabelas, proximos_lotes, ramo_lote, registo_estrutural, rotulos_lote,
                              titulo_ingleses, titulo_lote)
from secclass.validar import validar_alteracoes, validar_caminhos, validar_ficheiros

AUTOR_BOT = "github-actions[bot]"
ROTULO_SUGESTAO = "sugestão"
ROTULO_INVALIDA = "sugestão-inválida"
ROTULO_VERSAO = "versão"
ROTULO_ESTRUTURAL = "estrutural"
MAX_LOTES_ABERTOS = 10
_LOTES = Path("importacao/lotes")
_REVISAO = Path("fontes/Tabelas.SECClasS.V2.0_revisao.xlsx")
_ROTULOS_FORMULARIO = {"sugestão:título": "novo título PT", "sugestão:novo-código": "novo código"}
_ROTULO_POR_TIPO = {"titulo": "sugestão:título", "novo": "sugestão:novo-código"}
_PERMISSOES_ADMIN = {"admin", "maintain", "write"}
_FORA = ("rejeitada", "desatualizada")
_MAX_ESTADO = 140
_IMPRESSAO = re.compile(r"<!-- secclass-erros:([0-9a-f]{40}) -->")
_IMPRESSAO_LINHA = re.compile(r"\n?<!-- secclass-erros:[0-9a-f]{40} -->")
_AVISO_ISSUE = "<!-- secclass-issue-avisada -->"

_TODAS_FORA = "Todas as propostas desta sugestão foram rejeitadas ou ficaram desatualizadas."
_SEM_ALTERACAO = "Esta sugestão já não altera nada em relação à versão atual de `main`."
_ACEITE = "Obrigado! A sugestão foi aceite e entrará na próxima versão."
_VALIDADO = "Validação concluída sem erros."
_SO_ADMINS = "Só administradores podem usar comandos. Pode comentar normalmente."
_OUTROS_FICHEIROS = "Só administradores podem alterar outros ficheiros. Use os formulários de sugestão."


@dataclass
class Contexto:
    gh: GitHub
    git: RepoGit


def e_admin(ctx: Contexto, login: str) -> bool:
    return ctx.gh.permissao(login) in _PERMISSOES_ADMIN


# ---- confiança e localização das PRs ----------------------------------------

def pr_confiavel(pr: dict) -> bool:
    """Só as PRs do bot, com o ramo neste repositório, têm um registo em que se pode confiar."""
    if ((pr.get("user") or {}).get("login")) != AUTOR_BOT:
        return False
    return _mesmo_repositorio(pr)


def _mesmo_repositorio(pr: dict) -> bool:
    """O ramo da PR está neste repositório (não num fork, nem num fork entretanto apagado)."""
    cabeca = ((pr.get("head") or {}).get("repo") or {}).get("full_name")
    base = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
    return bool(cabeca) and cabeca == base


def registo_confiavel(pr: dict) -> Registo | None:
    """O registo da PR, ou `None` se não tiver registo ou se a PR não for de confiança."""
    return ler_corpo_pr(pr.get("body") or "") if pr_confiavel(pr) else None


def ramo_issue(n: int) -> str:
    return f"sugestao/issue-{n}"


def ramo_pr(n: int) -> str:
    return f"sugestao/pr-{n}"


def pr_aberta(ctx: Contexto, ramo: str) -> dict | None:
    """A PR aberta do bot cujo ramo é `ramo` (ignora forks e PRs de pessoas com o mesmo nome de ramo)."""
    for pr in ctx.gh.listar_prs("open"):
        if (pr.get("head") or {}).get("ref") == ramo and pr_confiavel(pr):
            return pr
    return None


# ---- auxiliares ---------------------------------------------------------------

def mensagem_commit(titulo: str, registo: Registo) -> str:
    """Título da PR e um `Co-authored-by` por autor (distinto) das propostas aplicadas."""
    vistos: list[tuple[str, int]] = []
    for i in registo.itens:
        if i.estado in _FORA or i.autor_id is None or not i.autor:
            continue
        if (i.autor, i.autor_id) not in vistos:
            vistos.append((i.autor, i.autor_id))
    trailers = [f"Co-authored-by: {a} <{n}+{a}@users.noreply.github.com>" for a, n in vistos]
    return titulo + ("\n\n" + "\n".join(trailers) if trailers else "")


def _curto(texto: str, limite: int = _MAX_ESTADO) -> str:
    texto = " ".join(texto.split())
    return texto if len(texto) <= limite else texto[:limite - 1].rstrip() + "…"


def _lista(linhas: list[str]) -> str:
    return "\n".join(f"- {l}" for l in linhas)


def _nomes(rotulos: list[dict] | None) -> list[str]:
    return [r.get("name") for r in rotulos or []]


def _impressao(erros: list[str]) -> str:
    return hashlib.sha1("\n".join(sorted(erros)).encode("utf-8")).hexdigest()


def _ultima_impressao(corpo: str) -> str | None:
    achadas = _IMPRESSAO.findall(corpo or "")
    return achadas[-1] if achadas else None


def _com_impressao(corpo: str, erros: list[str]) -> str:
    """O mesmo corpo, com a impressão dos erros trocada pela de `erros`."""
    return _IMPRESSAO_LINHA.sub("", corpo) + f"\n<!-- secclass-erros:{_impressao(erros)} -->"


def _corpo(registo: Registo, erros: list[str], avisada: bool = False, texto: str | None = None) -> str:
    """O corpo da PR; `texto` (já com o registo oculto) substitui o que `corpo_pr` geraria."""
    corpo = corpo_pr(registo) if texto is None else texto
    if registo.issue is not None:
        corpo = f"Resolve #{registo.issue}\n\n{corpo}"
    if erros:
        corpo += f"\n<!-- secclass-erros:{_impressao(erros)} -->"
    if avisada:
        corpo += f"\n{_AVISO_ISSUE}"
    return corpo


def _rotulos_sugestao(registo: Registo) -> list[str]:
    """`sugestão` mais o rótulo de cada tipo de proposta presente."""
    tipos = {i.tipo for i in registo.itens}
    return [ROTULO_SUGESTAO] + [r for t, r in _ROTULO_POR_TIPO.items() if t in tipos]


def _sha_cabeca(ctx: Contexto, pr: dict) -> str:
    try:
        return ctx.git.sha(f"{ctx.git.remoto}/{pr['head']['ref']}")
    except ErroGit:
        return pr["head"]["sha"]


def _por_estado(ctx: Contexto, sha: str, estado: str, descricao: str) -> None:
    """Põe o estado `validar` do commit, só se ainda não for este.

    As atualizações repetem-se (a cada push para `main` e na reconciliação horária); o GitHub aceita
    no máximo 1000 estados por commit e contexto, por isso estados iguais não se repetem.
    """
    descricao = _curto(descricao)
    if ctx.gh.estado(sha) != (estado, descricao):
        ctx.gh.estado_commit(sha, estado, descricao)


def _ultimo_motivo(registo: Registo) -> str:
    motivos = [i.motivo.strip() for i in registo.itens if i.estado == "rejeitada" and i.motivo.strip()]
    return motivos[-1] if motivos else ""


def _fechar_issue_nao_planeada(ctx: Contexto, registo: Registo, ramo: str, texto: str) -> None:
    """Fecha a issue de uma sugestão da comunidade, só se o ramo for mesmo o dessa issue."""
    n = registo.issue
    if n is None or ramo != ramo_issue(n):
        return
    motivo = _ultimo_motivo(registo)
    if motivo:
        texto += f"\n\nMotivo indicado pelo administrador: {motivo}"
    ctx.gh.comentar(n, texto)
    ctx.gh.fechar_issue(n, "not_planned")


def _apagar_ramo(ctx: Contexto, ramo: str) -> None:
    try:
        ctx.git.apagar_ramo(ramo)
    except ErroGit:
        pass  # já não existe


def _fechar_sugestao(ctx: Contexto, numero_pr: int, ramo: str, registo: Registo, corpo: str | None,
                     motivo_pr: str, motivo_issue: str) -> None:
    """Fecha uma PR do bot e apaga o ramo.

    Fechar com o `GITHUB_TOKEN` não dispara o evento `closed`, por isso a issue de origem
    é fechada aqui (como «não planeada») em vez de em `tratar_pr_fechado`.
    """
    ctx.gh.comentar(numero_pr, motivo_pr)
    if corpo is not None:
        ctx.gh.editar_pr(numero_pr, corpo=corpo)
    ctx.gh.fechar_pr(numero_pr)
    _apagar_ramo(ctx, ramo)
    _fechar_issue_nao_planeada(ctx, registo, ramo, f"A pull request #{numero_pr} foi fechada: {motivo_issue}")


def _codigos_ativos(registo: Registo) -> set[str]:
    return {i.codigo for i in registo.itens if i.estado not in _FORA}


def ligar_mesmo_codigo(ctx: Contexto, numero_pr: int, registo: Registo) -> None:
    """Comenta nas duas PRs quando outra PR aberta do bot propõe alterações aos mesmos códigos.

    As propostas rejeitadas ou desatualizadas não contam: já não estão em nenhum ramo.
    """
    codigos = _codigos_ativos(registo)
    if not codigos:
        return
    for pr in ctx.gh.listar_prs("open"):
        if pr["number"] == numero_pr:
            continue
        outro = registo_confiavel(pr)
        if outro is None:
            continue
        comuns = sorted(codigos & _codigos_ativos(outro))
        if not comuns:
            continue
        lista = ", ".join(comuns)
        ctx.gh.comentar(numero_pr, f"Há outra sugestão aberta para o mesmo código: a pull request #{pr['number']} "
                                   f"também propõe alterações a {lista}.")
        ctx.gh.comentar(pr["number"], f"Há outra sugestão aberta para o mesmo código: a pull request #{numero_pr} "
                                      f"também propõe alterações a {lista}.")


def _tentar(falhas: list[Exception], descricao: str, fazer: Callable, *args) -> None:
    """Corre `fazer(*args)`; uma falha fica registada, mas não impede o resto (as outras PRs ou issues)."""
    try:
        fazer(*args)
    except Exception as e:
        print(f"secclass: falhou {descricao}: {e!r}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        falhas.append(e)


def _relancar(falhas: list[Exception]) -> None:
    """Depois de tratar tudo o que era possível, a execução falha à vista se alguma parte falhou."""
    if falhas:
        raise falhas[0]


# ---- sincronizar ----------------------------------------------------------------

def _avisar_desatualizadas(ctx: Contexto, numero_pr: int, antes: Registo, depois: Registo) -> None:
    """§6.6: comenta as propostas que ficaram desatualizadas nesta sincronização (só da primeira vez)."""
    novas = [d for a, d in zip(antes.itens, depois.itens)
             if a.estado != "desatualizada" and d.estado == "desatualizada"]
    if novas:
        ctx.gh.comentar(numero_pr, "Entretanto `main` mudou e estas propostas ficaram desatualizadas; "
                                   "foram retiradas desta pull request:\n\n"
                                   + _lista([f"{i.codigo}: {i.motivo}" for i in novas])
                                   + "\n\nUm administrador pode repô-las com `/repor <códigos>`.")


def _lote_de_cada_codigo(ctx: Contexto) -> dict[str, int]:
    """Código → número do lote da revisão que o propõe (vazio se o repositório não tiver os lotes)."""
    try:
        lotes = ler_lotes(ctx.git.raiz / _LOTES)
    except (OSError, ValueError, TypeError, KeyError):  # sem a pasta (ou com um lote ilegível): sem a indicação
        return {}
    return {i.codigo: lote.lote for lote in lotes for i in lote.itens}


def sincronizar(ctx: Contexto, numero_pr: int | None, ramo: str, titulo: str, registo: Registo,
                estrutural: bool = False, rotulos: list[str] | None = None,
                preparar: Callable[[Dados], tuple[Dados, str]] | None = None) -> int | None:
    """Cria ou atualiza a PR de sugestão `ramo` a partir de `registo` + a `main` atual.

    Devolve o número da PR, ou `None` se não houver (ou deixar de haver) PR. Repetir sem mudanças
    não escreve nada: nem commits, nem corpos, nem estados, nem comentários. O que uma execução
    interrompida deixou por fazer (rótulos, aviso na issue) é feito na seguinte.

    `preparar(main) -> (dados, corpo)` substitui a aplicação das propostas (PR de versão, sem propostas):
    os dados do ramo e o corpo da PR saem da mesma `main` que serve de base ao ramo.
    """
    gh, git = ctx.gh, ctx.git
    git.buscar()
    main = git.ler_dados(f"{git.remoto}/main")
    if preparar is None:
        ap, texto = aplicar(registo, main), None
    else:
        dados, texto = preparar(main)
        ap = Aplicacao(dados, copy.deepcopy(registo), [])
    reg = ap.registo

    if reg.itens and all(i.estado in _FORA for i in reg.itens):
        if numero_pr is not None:
            _fechar_sugestao(ctx, numero_pr, ramo, reg, _corpo(reg, [], texto=texto), _TODAS_FORA,
                             "todas as propostas foram rejeitadas ou ficaram desatualizadas.")
        return None

    validacao = validar_alteracoes(main, ap.dados, estrutural)
    if reg.tipo == "revisao" and any(e.regra == "pai-inexistente" for e in validacao):
        # §6.11: num lote da revisão, a mensagem diz em que lote está o código-pai em falta
        validacao = validar_alteracoes(main, ap.dados, estrutural, lotes=_lote_de_cada_codigo(ctx))
    erros = [e.mensagem for e in ap.erros] + [e.mensagem for e in validacao]
    sha = git.escrever_ramo(ramo, f"{git.remoto}/main", ficheiros_de_dados(ap.dados), mensagem_commit(titulo, reg))
    if sha is None:
        if numero_pr is not None:
            _fechar_sugestao(ctx, numero_pr, ramo, reg, None, f"{_SEM_ALTERACAO} A pull request foi fechada.",
                             "a sugestão já não altera nada em relação à versão atual das tabelas.")
        return None

    if numero_pr is None:
        numero_pr = gh.criar_pr(titulo, ramo, _corpo(reg, erros, texto=texto))
        atuais: list[str] = []
        anterior, avisada = None, False
    else:
        pr = gh.obter_pr(numero_pr)
        antigo = pr.get("body") or ""
        anterior, avisada = _ultima_impressao(antigo), _AVISO_ISSUE in antigo
        atuais = _nomes(pr.get("labels"))
        corpo = _corpo(reg, erros, avisada, texto)
        if corpo != antigo or titulo != pr.get("title"):
            gh.editar_pr(numero_pr, titulo=titulo, corpo=corpo)
    faltam = [r for r in rotulos or [] if r not in atuais]
    if faltam:
        gh.rotular(numero_pr, faltam)

    if erros:
        _por_estado(ctx, sha, "failure", erros[0])
        if _impressao(erros) != anterior:
            gh.comentar(numero_pr, "A validação automática encontrou problemas nesta sugestão:\n\n" + _lista(erros))
    else:
        _por_estado(ctx, sha, "success", _VALIDADO)
    _avisar_desatualizadas(ctx, numero_pr, registo, reg)

    # o aviso na issue só se dá uma vez; a marca no corpo da PR regista que já foi dado
    if not avisada and reg.issue is not None and ramo == ramo_issue(reg.issue):
        gh.comentar(reg.issue, f"Obrigado pela sugestão! Foi aberta a pull request #{numero_pr} com a alteração "
                               "proposta, que vai ser analisada por um administrador. Se editar esta issue, "
                               "a pull request é atualizada automaticamente.")
        gh.editar_pr(numero_pr, corpo=_corpo(reg, erros, avisada=True, texto=texto))
    return numero_pr


# ---- issues ---------------------------------------------------------------------

def tratar_issue(ctx: Contexto, evento: dict) -> None:
    """`issues` `opened`/`edited`/`reopened` com o rótulo `sugestão`: valida e abre ou atualiza a PR.

    Reabrir é tratado como abrir: um administrador que reabre uma issue de sugestão volta a submetê-la.
    """
    if evento.get("action") not in ("opened", "edited", "reopened"):
        return
    _tratar_issue(ctx, evento.get("issue") or {})


def _marcar_pr_invalida(ctx: Contexto, pr: dict, n: int, problemas: list[str]) -> None:
    """A issue `n` deixou de ser válida: a PR fica vermelha e é avisada uma vez por conjunto de problemas."""
    corpo = pr.get("body") or ""
    if _impressao(problemas) != _ultima_impressao(corpo):
        ctx.gh.comentar(pr["number"], f"A issue #{n} foi editada e a sugestão deixou de ser válida:\n\n"
                                      f"{_lista(problemas)}\n\n"
                                      "A verificação `validar` fica a falhar até a issue ser corrigida.")
        ctx.gh.editar_pr(pr["number"], corpo=_com_impressao(corpo, problemas))
    _por_estado(ctx, _sha_cabeca(ctx, pr), "failure", problemas[0])


def _tratar_issue(ctx: Contexto, issue: dict) -> None:
    """Uma issue de sugestão aberta (de um evento ou da reconciliação): valida e abre ou atualiza a PR."""
    if issue.get("state") != "open" or "pull_request" in issue:
        return
    rotulos = _nomes(issue.get("labels"))
    if ROTULO_SUGESTAO not in rotulos:
        return
    gh, git = ctx.gh, ctx.git
    n = issue["number"]
    autor = issue.get("user") or {}
    ramo = ramo_issue(n)

    git.buscar()
    item, problemas = item_de_issue(rotulos, issue.get("body") or "", autor.get("login", ""), autor.get("id"), n,
                                    git.ler_dados(f"{git.remoto}/main"))
    pr = pr_aberta(ctx, ramo)

    if problemas:
        gh.comentar(n, "Obrigado pela sugestão! Antes de poder ser analisada, é preciso corrigir o seguinte:\n\n"
                       f"{_lista(problemas)}\n\n"
                       "Edite esta issue para corrigir; a verificação é repetida automaticamente.")
        gh.rotular(n, [ROTULO_INVALIDA])
        if pr is not None:
            _marcar_pr_invalida(ctx, pr, n, problemas)
        return

    if ROTULO_INVALIDA in rotulos:  # só se a tiver: a reconciliação relê a issue de hora a hora
        gh.retirar_rotulo(n, ROTULO_INVALIDA)
    rotulo_formulario = next(r for r in rotulos if r in _ROTULOS_FORMULARIO)
    titulo = f"Sugestão #{n} · {item.codigo} · {_ROTULOS_FORMULARIO[rotulo_formulario]}"
    existente = registo_confiavel(pr) if pr is not None else None
    if existente is not None and (existente.tipo != "comunidade" or existente.issue != n):
        existente = None
    registo, substituidas = manter_decisoes(existente, Registo("comunidade", [item], issue=n))
    anterior = pr["number"] if pr is not None else None
    numero = sincronizar(ctx, anterior, ramo, titulo, registo, rotulos=[ROTULO_SUGESTAO, rotulo_formulario])
    if numero is None:
        if anterior is None:
            gh.comentar(n, "A sugestão é válida, mas não altera nada em relação à versão atual das tabelas, "
                           "por isso não foi aberta nenhuma pull request.")
        return
    _avisar_decisoes_substituidas(ctx, numero, f"A issue #{n} foi editada", substituidas)
    if anterior is None:
        ligar_mesmo_codigo(ctx, numero, registo)


def _avisar_decisoes_substituidas(ctx: Contexto, numero_pr: int, origem: str, substituidas: list[Item]) -> None:
    """Uma edição mudou propostas com uma decisão de um administrador: a nova proposta substituiu-a (I1)."""
    if substituidas:
        ctx.gh.comentar(numero_pr, f"{origem} e a proposta mudou, por isso estas decisões anteriores de um "
                                   "administrador foram substituídas pela nova proposta:\n\n"
                                   + _lista([descrever_decisao(i) for i in substituidas])
                                   + "\n\nSe ainda se aplicarem, repita os comandos.")


# ---- PRs fechadas ---------------------------------------------------------------

def tratar_pr_fechado(ctx: Contexto, evento: dict) -> None:
    """PR do bot fechada: fecha a issue de origem (concluída ou não planeada) e repõe a fila da revisão."""
    if evento.get("action") != "closed":
        return
    _pr_fechada(ctx, evento.get("pull_request") or {})


def _pr_fechada(ctx: Contexto, pr: dict) -> None:
    """Uma PR fechada (de um evento ou da reconciliação). As PRs da listagem não trazem `merged`, só `merged_at`."""
    registo = registo_confiavel(pr)
    if registo is None:
        return
    if registo.tipo == "revisao":
        encher_fila(ctx)
    n = registo.issue
    if n is None or (pr.get("head") or {}).get("ref") != ramo_issue(n):
        return
    if pr.get("merged") or pr.get("merged_at"):
        ctx.gh.comentar(n, _ACEITE)
        ctx.gh.fechar_issue(n, "completed")
    else:
        _fechar_issue_nao_planeada(ctx, registo, ramo_issue(n),
                                   f"A pull request #{pr.get('number')} foi fechada sem que a sugestão fosse aceite.")


# ---- comandos do administrador ------------------------------------------------------

def tratar_comentario(ctx: Contexto, evento: dict) -> None:
    """`issue_comment` `created` numa PR do bot: executa os comandos de um administrador.

    Ordem: `executar` → `sincronizar` → 👍 no comentário (o comando correu) → um comentário com as
    mensagens de `executar`, se as houver → se o bot fechou um lote da revisão, o lote seguinte (por último:
    uma falha aí não esconde que o comando correu).
    """
    if evento.get("action") != "created":
        return
    issue = evento.get("issue") or {}
    comentario = evento.get("comment") or {}
    utilizador = comentario.get("user") or {}
    if not issue.get("pull_request") or utilizador.get("type") == "Bot":
        return
    cmds = ler_comandos(comentario.get("body") or "")
    if not cmds:
        return
    gh, git = ctx.gh, ctx.git
    n = issue["number"]
    pr = gh.obter_pr(n)
    registo = registo_confiavel(pr)
    if registo is None:
        return
    autor = utilizador.get("login") or ""
    if not e_admin(ctx, autor):
        gh.comentar(n, _SO_ADMINS)
        return
    if pr.get("state") != "open":
        gh.comentar(n, "Esta pull request já está fechada; os comandos não têm efeito.")
        return
    if registo.tipo == "versao":
        _comandos_versao(ctx, n, registo, cmds, comentario.get("id"))
        return

    git.buscar()
    novo, mensagens = executar(registo, cmds, autor, git.ler_dados(f"{git.remoto}/main"))
    numero = sincronizar(ctx, n, pr["head"]["ref"], pr.get("title") or "", novo,
                         estrutural=registo.tipo == "estrutural")
    gh.reagir(comentario.get("id"), "+1")
    if mensagens:
        gh.comentar(n, "Alguns comandos não foram aplicados:\n\n" + _lista(mensagens))
    if numero is None and registo.tipo == "revisao":
        encher_fila(ctx)  # o bot fechou o lote, e um fecho com o GITHUB_TOKEN não dispara `closed`


def _comandos_versao(ctx: Contexto, n: int, registo: Registo, cmds: list[Comando], comentario_id: int) -> None:
    """Na PR de versão só `/atualizar` faz sentido: as decisões tomam-se nas PRs de sugestão."""
    if any(c.nome == "atualizar" for c in cmds):
        regenerar_versao(ctx, n, registo)
        ctx.gh.reagir(comentario_id, "+1")
    if any(c.nome != "atualizar" for c in cmds):
        ctx.gh.comentar(n, "Na pull request de versão só está disponível o comando `/atualizar`. "
                           "As decisões sobre cada proposta tomam-se nas pull requests de sugestão.")


# ---- atualização depois de mudanças em main ----------------------------------------

def atualizar_abertos(ctx: Contexto) -> None:
    """Reconstrói todas as PRs abertas do bot a partir dos registos e da `main` atual (§6.6)."""
    _relancar(_atualizar_abertos(ctx))


def _atualizar_abertos(ctx: Contexto) -> list[Exception]:
    ctx.git.buscar()
    invalidas = {i["number"] for i in ctx.gh.listar_issues(ROTULO_INVALIDA, "open")}
    falhas: list[Exception] = []
    for pr in ctx.gh.listar_prs("open"):
        registo = registo_confiavel(pr)
        if registo is not None:
            _tentar(falhas, f"a atualização da pull request #{pr['number']}", _atualizar_pr, ctx, pr, registo,
                    invalidas)
    return falhas


def _atualizar_pr(ctx: Contexto, pr: dict, registo: Registo, invalidas: set[int]) -> None:
    n, ramo = pr["number"], pr["head"]["ref"]
    if registo.tipo == "versao":
        regenerar_versao(ctx, n, registo)
        return
    if registo.tipo == "comunidade" and registo.issue in invalidas and ramo == ramo_issue(registo.issue):
        # o registo é o da última versão válida da issue: reconstruí-lo poria a PR verde
        _por_estado(ctx, _sha_cabeca(ctx, pr), "failure",
                    f"A issue #{registo.issue} tem problemas por corrigir; veja os comentários na issue.")
        return
    sincronizar(ctx, n, ramo, pr.get("title") or "", registo, estrutural=registo.tipo == "estrutural",
                rotulos=_rotulos_devidos(pr, registo))


def _rotulos_devidos(pr: dict, registo: Registo) -> list[str] | None:
    """Os rótulos que a PR do bot deve ter; a atualização repõe os que faltarem (uma rotulagem que falhou)."""
    if registo.tipo in ("comunidade", "manual"):
        return _rotulos_sugestao(registo)
    if _e_lote(pr, registo):
        return rotulos_lote(registo)
    if _e_estrutural_da_revisao(pr, registo):
        return [ROTULO_ESTRUTURAL, ROTULO_REVISAO]
    return None


# ---- PRs feitas à mão -----------------------------------------------------------------

def _pr_manual_a_tratar(ctx: Contexto, pr: dict) -> bool:
    autor = (pr.get("user") or {}).get("login") or ""
    if not autor or autor == AUTOR_BOT or pr.get("state", "open") != "open":
        return False
    if (pr.get("base") or {}).get("ref") != "main":
        return False
    # um fork pode ter um ramo chamado `sugestao/…`: só os ramos deste repositório são do bot
    if _mesmo_repositorio(pr) and ((pr.get("head") or {}).get("ref") or "").startswith(RAMOS_DO_BOT):
        return False
    return not e_admin(ctx, autor)


def _itens_do_diff(antes: Dados, depois: Dados, autor: str, autor_id: int | None, n: int) -> list[Item]:
    """Uma proposta de título por linha alterada (`de` da base) e uma de código novo por linha acrescentada."""
    anteriores = {t.codigo: t for termos in antes.tabelas.values() for t in termos}
    credito = {"autor": autor, "autor_id": autor_id, "fonte": f"#{n}"}
    itens = []
    for termos in depois.tabelas.values():
        for t in termos:
            a = anteriores.get(t.codigo)
            if a is None:
                itens.append(Item("novo", t.codigo, t.titulo_pt, titulo_en=t.titulo_en, origem=t.origem, **credito))
            elif a.titulo_pt != t.titulo_pt:
                itens.append(Item("titulo", t.codigo, t.titulo_pt, de=a.titulo_pt, **credito))
    return sorted(itens, key=lambda i: i.codigo)


def tratar_pr_manual(ctx: Contexto, evento: dict) -> None:
    """`pull_request_target` `opened`/`reopened`/`synchronize` de uma PR feita à mão: converte-a numa sugestão.

    Segurança: o conteúdo da PR só é lido como objetos git (`buscar_pr`, `git show`/`ls-tree`/`diff`);
    nada da PR é extraído para disco, importado ou executado.
    """
    if evento.get("action") not in ("opened", "reopened", "synchronize"):
        return
    pr = evento.get("pull_request") or {}
    if not _pr_manual_a_tratar(ctx, pr):
        return
    gh, git = ctx.gh, ctx.git
    n = pr["number"]
    utilizador = pr.get("user") or {}

    git.buscar()
    ref = git.buscar_pr(n)
    base = git.merge_base(f"{git.remoto}/main", ref)
    proibidos = validar_caminhos(git.ficheiros_alterados(base, ref), estrutural=False)
    if proibidos:
        gh.comentar(n, f"{_OUTROS_FICHEIROS}\n\n{_lista([e.mensagem for e in proibidos])}")
        return
    erros = validar_ficheiros(git.ler_ficheiros(ref))
    if not erros:
        antes, depois = git.ler_dados(base), git.ler_dados(ref)
        erros = validar_alteracoes(antes, depois)
    if erros:
        gh.comentar(n, "A validação automática encontrou problemas nesta pull request:\n\n"
                       f"{_lista([e.mensagem for e in erros])}\n\n"
                       "Pode corrigi-los com novos commits nesta pull request; a verificação é repetida "
                       "automaticamente. Para propor alterações, os formulários de sugestão são o caminho mais simples.")
        return

    itens = _itens_do_diff(antes, depois, utilizador.get("login") or "", utilizador.get("id"), n)
    k = len(itens)
    titulo = f"Sugestão (PR #{n}) · {k} {'alteração' if k == 1 else 'alterações'}"
    existente = pr_aberta(ctx, ramo_pr(n))
    anterior = existente["number"] if existente is not None else None
    registo_anterior = registo_confiavel(existente) if existente is not None else None
    if registo_anterior is not None and (registo_anterior.tipo != "manual" or registo_anterior.pr_origem != n):
        registo_anterior = None
    registo, substituidas = manter_decisoes(registo_anterior, Registo("manual", itens, pr_origem=n))
    numero = sincronizar(ctx, anterior, ramo_pr(n), titulo, registo, rotulos=_rotulos_sugestao(registo))
    if numero is None:
        gh.comentar(n, "A sugestão é válida, mas não altera nada em relação à versão atual das tabelas em `main` "
                       "(as linhas alteradas podem ter mudado entretanto), por isso não foi aberta nenhuma pull "
                       "request de sugestão. Atualize esta pull request a partir de `main` para continuar.")
        return
    _avisar_decisoes_substituidas(ctx, numero, f"A pull request #{n} foi atualizada", substituidas)
    gh.comentar(n, f"Obrigado pela sugestão! As alterações foram convertidas na pull request #{numero}, que vai ser "
                   f"analisada por um administrador. Esta pull request vai ser fechada; a discussão continua na "
                   f"#{numero}.")
    gh.fechar_pr(n)
    if anterior is None:
        ligar_mesmo_codigo(ctx, numero, registo)


# ---- versões ------------------------------------------------------------------------------

def ramo_versao(versao: str) -> str:
    return f"versao/v{versao}"


def _pr_versao_aberta(ctx: Contexto) -> tuple[dict, Registo] | None:
    for pr in ctx.gh.listar_prs("open"):
        registo = registo_confiavel(pr)
        if registo is not None and registo.tipo == "versao":
            return pr, registo
    return None


def _etiqueta_anterior(ctx: Contexto) -> str:
    tag = ctx.git.ultima_tag()
    if tag is None:
        raise ValueError("Não há nenhuma etiqueta de versão (v*) no repositório: a versão anterior tem de estar "
                         "etiquetada para se calcularem as alterações.")
    return tag


def _prs_fundidas_desde(ctx: Contexto, tag: str) -> list[dict]:
    """As PRs de confiança fundidas depois da etiqueta `tag`, como a listagem do GitHub as dá (sem `merged_by`)."""
    return [p for p in ctx.gh.listar_prs_fundidos_desde(data_utc(ctx.git.data_tag(tag))) if pr_confiavel(p)]


def _sincronizar_versao(ctx: Contexto, numero_pr: int | None, registo: Registo, hoje: date) -> int | None:
    tag = _etiqueta_anterior(ctx)
    antes = ctx.git.ler_dados(tag)
    # a pré-visualização dispensa quem aprovou: refaz-se a cada push para main, sem um pedido por PR fundida
    atr = atribuicoes(_prs_fundidas_desde(ctx, tag))
    versao = registo.versao

    def preparar(main: Dados) -> tuple[Dados, str]:
        dados = preparar_versao(main, versao, registo.notas, hoje)
        alts = calcular_alteracoes(antes, dados, atr)
        return dados, corpo_versao(registo, dados.historico[0], alts, tag[1:])

    return sincronizar(ctx, numero_pr, ramo_versao(versao), f"Versão {versao}", registo, estrutural=True,
                       rotulos=[ROTULO_VERSAO, ROTULO_ESTRUTURAL], preparar=preparar)


def publicar(ctx: Contexto, versao: str | None, notas: str, hoje: date) -> int | None:
    """`workflow_dispatch` «publicar»: abre a PR «Versão X» a partir da `main` atual; devolve o número.

    Sem `versao`, é a versão menor seguinte; mas se a `VERSAO` de `main` ainda não tiver etiqueta (a PR de
    versão foi fundida desatualizada e não foi lançada), é essa, para a preparar de novo. Se já houver uma PR
    de versão aberta: para a mesma versão, refaz essa PR (as notas novas, se as houver, substituem as
    anteriores); para outra versão, é um erro.
    """
    git, notas = ctx.git, notas or ""
    git.buscar()
    _etiqueta_anterior(ctx)
    atual = git.ler_dados(f"{git.remoto}/main").versao
    lancada = f"v{atual}" in git.tags_versao()
    versao = (versao or "").strip() or (proxima_versao(atual) if lancada else atual)
    pedida, corrente = numeros_versao(versao), numeros_versao(atual)
    if pedida < corrente or (pedida == corrente and lancada):
        raise ValueError(f"A versão {versao} não é posterior à versão atual ({atual}).")
    numero = None
    aberta = _pr_versao_aberta(ctx)
    if aberta is not None:
        pr, existente = aberta
        if existente.versao != versao:
            raise ValueError(f"Já existe uma pull request de versão aberta (#{pr['number']}, «Versão "
                             f"{existente.versao}»): faça Merge dela ou feche-a antes de publicar a versão {versao}.")
        numero = pr["number"]
        notas = notas if notas.strip() else existente.notas
    return _sincronizar_versao(ctx, numero, Registo("versao", [], versao=versao, notas=notas), hoje)


def regenerar_versao(ctx: Contexto, numero_pr: int, registo: Registo, hoje: date | None = None) -> None:
    """Refaz a PR de versão `numero_pr` a partir da `main` atual (`main` pode mudar antes do Merge)."""
    ctx.git.buscar()
    _sincronizar_versao(ctx, numero_pr, registo, hoje or date.today())


def _versoes_etiquetadas(git: RepoGit) -> dict[str, tuple[int, ...]]:
    """Etiqueta → números de versão, só para as etiquetas `v<números>`."""
    etiquetas: dict[str, tuple[int, ...]] = {}
    for tag in git.tags_versao():
        try:
            etiquetas[tag] = numeros_versao(tag[1:])
        except ValueError:
            continue
    return etiquetas


def _release_da_etiqueta(gh: GitHub, tag: str) -> dict | None:
    """A release de `tag`, rascunhos incluídos; uma publicada tem prioridade sobre os rascunhos."""
    releases = [r for r in gh.listar_releases() if r.get("tag_name") == tag]
    return next((r for r in releases if not r.get("draft")), releases[0] if releases else None)


def _pr_versao_fundida(prs: list[dict], versao: str) -> dict | None:
    """A PR de versão `versao` fundida mais recentemente, entre `prs` (já de confiança)."""
    def da_versao(pr: dict) -> bool:
        r = ler_corpo_pr(pr.get("body") or "")
        return r is not None and r.tipo == "versao" and r.versao == versao
    return max((p for p in prs if da_versao(p)), key=lambda p: (p.get("merged_at") or "", p["number"]), default=None)


def _aviso_versao(versao: str, problemas: list[str], pr: str) -> str:
    return (f"A versão {versao} não foi lançada: o commit da fusão {pr} não tem os dados preparados para a "
            "versão, porque `main` mudou antes do Merge e a pull request de versão ainda não tinha sido "
            f"reconstruída.\n\n{_lista(problemas)}\n\nExecute de novo «Publicar versão» (a versão sugerida "
            f"continua a ser a {versao}) e faça Merge da nova pull request «Versão {versao}».")


def _commit_da_versao(ctx: Contexto, pr: dict | None, versao: str, anterior: str) -> str:
    """O commit da fusão da PR de versão, se tiver mesmo a versão preparada; senão, avisa na PR (uma vez
    por conjunto de problemas) e falha."""
    if pr is None:
        raise ValueError(f"A versão {versao} (ficheiro VERSAO em main) não foi lançada: não há nenhuma pull request "
                         f"«Versão {versao}» do bot fundida depois de {anterior}. Prepare a versão com «Publicar versão».")
    sha = pr.get("merge_commit_sha") or ""
    problemas = (problemas_versao(ctx.git.ler_dados(sha), versao) if sha
                 else [f"A pull request #{pr['number']} não indica o commit da fusão."])
    if problemas:
        corpo = pr.get("body") or ""
        if _impressao(problemas) != _ultima_impressao(corpo):
            ctx.gh.comentar(pr["number"], _aviso_versao(versao, problemas, "desta pull request"))
            ctx.gh.editar_pr(pr["number"], corpo=_com_impressao(corpo, problemas))
        raise ValueError(_aviso_versao(versao, problemas, f"da pull request #{pr['number']}"))
    return sha


def _enviar_em_falta(gh: GitHub, release: dict, ficheiros: list[Path]) -> None:
    """Envia os ficheiros que a release ainda não tem; um envio interrompido (estado ≠ `uploaded`) é refeito."""
    existentes = {a.get("name"): a for a in release.get("assets") or []}
    for f in ficheiros:
        atual = existentes.get(f.name)
        if atual is not None and atual.get("state") == "uploaded":
            continue
        if atual is not None:
            gh.apagar_ficheiro_release(atual["id"])
        gh.enviar_ficheiro_release(release, f)


def lancar_se_necessario(ctx: Contexto, pasta: Path = Path("dist")) -> None:
    """Lança a versão `VERSAO` de `main` depois do Merge da sua PR de versão: etiqueta `v<VERSAO>` e release.

    - Sem etiquetas `v*`, ou com `VERSAO` não posterior à última etiqueta (e sem etiqueta própria), não faz nada.
    - A etiqueta vai para o commit da fusão da PR de versão de confiança (não para a `main` atual, que pode já
      ter outras sugestões), depois de confirmar que esse commit tem a versão preparada; senão, falha com uma
      mensagem e avisa na PR de versão.
    - A release é criada como rascunho, recebe os ficheiros que lhe faltam (gerados de novo em `pasta`, a partir
      do commit etiquetado e da etiqueta anterior) e só então é publicada. Uma execução interrompida é retomada
      na seguinte: a etiqueta já existe e a release está em rascunho ou não existe. As releases publicadas nunca
      são alteradas (as da v1.0 e da v2.0 têm só o ficheiro original).
    - Depois de publicada, pede a reconstrução do site (`site.yml`); se o pedido falhar, só avisa.
    """
    gh, git = ctx.gh, ctx.git
    git.buscar()
    etiquetas = _versoes_etiquetadas(git)
    if not etiquetas:
        return
    versao = git.ler_dados(f"{git.remoto}/main").versao
    numeros, tag = numeros_versao(versao), f"v{versao}"
    existe = tag in etiquetas
    if not existe and numeros <= max(etiquetas.values()):
        return
    anteriores = [t for t, n in etiquetas.items() if n < numeros]
    if not anteriores:
        return
    anterior = max(anteriores, key=etiquetas.__getitem__)
    release = _release_da_etiqueta(gh, tag)
    if release is not None and not release.get("draft"):
        return
    fundidas = _prs_fundidas_desde(ctx, anterior)
    pr = _pr_versao_fundida(fundidas, versao)
    pr = gh.obter_pr(pr["number"]) if pr is not None else None
    if existe:
        if pr is None:
            return  # etiqueta que o bot não criou a partir de uma PR de versão: não lhe toca
        sha = git.sha(tag)
    else:
        sha = _commit_da_versao(ctx, pr, versao, anterior)
        git.etiquetar(tag, sha, f"SECClasS {versao}")
    d = git.ler_dados(sha)
    # só contam as PRs fundidas até à PR de versão (as seguintes não estão no commit etiquetado)
    ate = pr.get("merged_at") or ""
    atr = atribuicoes([gh.obter_pr(p["number"]) for p in fundidas if (p.get("merged_at") or "") <= ate])
    alts = calcular_alteracoes(git.ler_dados(anterior), d, atr)
    shutil.rmtree(pasta, ignore_errors=True)
    ficheiros = ficheiros_release(d, versao, alts, pasta, repo=gh.repo)
    if release is None:
        release = gh.criar_rascunho_release(tag, f"SECClasS {versao}", corpo_release(d, versao, alts))
    _enviar_em_falta(gh, release, ficheiros)
    gh.publicar_release(release["id"])
    try:
        gh.despachar_workflow("site.yml")  # o site mostra a versão nova; se falhar, o `push` seguinte reconstrói-o
    except Exception as e:  # a release é o que importa
        print(f"Aviso: não foi possível pedir a reconstrução do site: {e}")


# ---- revisão da v2.0: importação e fila de lotes ------------------------------------------

def _ramo(pr: dict) -> str | None:
    return (pr.get("head") or {}).get("ref")


def _e_lote(pr: dict, registo: Registo) -> bool:
    """Uma PR de lote: registo de confiança com `lote` e o ramo desse lote (nunca só pelos rótulos)."""
    return registo.tipo == "revisao" and registo.lote is not None and _ramo(pr) == ramo_lote(registo.lote)


def _e_estrutural_da_revisao(pr: dict, registo: Registo) -> bool:
    return registo.tipo == "estrutural" and _ramo(pr) == RAMO_ESTRUTURAL


def importar(ctx: Contexto, pasta_lotes: Path = _LOTES, xlsx: Path = _REVISAO) -> None:
    """`workflow_dispatch` «importar»: PR estrutural das tabelas PC e RK, issue dos títulos ingleses alterados
    e os primeiros lotes da revisão. Repetir não abre nada de novo.

    Os caminhos relativos são relativos à raiz do repositório. Os lotes e o Excel da revisão são lidos antes
    de qualquer escrita, para uma falha não deixar a importação a meio.
    """
    gh, raiz = ctx.gh, ctx.git.raiz
    linhas = ingleses_alterados(raiz / xlsx)
    if not ler_lotes(raiz / pasta_lotes):
        raise ValueError(f"Não há lotes da revisão em {pasta_lotes}.")
    if not any((r := registo_confiavel(pr)) is not None and _e_estrutural_da_revisao(pr, r)
               for pr in gh.listar_prs("all")):
        sincronizar(ctx, None, RAMO_ESTRUTURAL, TITULO_ESTRUTURAL, registo_estrutural(), estrutural=True,
                    rotulos=[ROTULO_ESTRUTURAL, ROTULO_REVISAO])
    titulo = titulo_ingleses(linhas)
    if linhas and not any(i.get("title") == titulo for i in gh.listar_issues(ROTULO_ESTRUTURAL)):
        gh.criar_issue(titulo, corpo_ingleses(linhas), [ROTULO_ESTRUTURAL])
    _encher_fila(ctx, pasta_lotes, MAX_LOTES_ABERTOS, importada=True)


def encher_fila(ctx: Contexto, pasta_lotes: Path = _LOTES, max_abertos: int = MAX_LOTES_ABERTOS) -> None:
    """Abre os lotes seguintes da revisão, por ordem, até haver `max_abertos` PRs de lote abertas.

    Não faz nada enquanto `importar` não tiver corrido (nenhuma PR estrutural ou de lote do bot, em nenhum
    estado). Um lote já usado (aberto, fundido ou fechado) nunca volta a abrir; os lotes das tabelas PC e RK
    esperam pelo Merge da PR estrutural (`proximos_lotes`).
    """
    _encher_fila(ctx, pasta_lotes, max_abertos, importada=False)


def _encher_fila(ctx: Contexto, pasta_lotes: Path, max_abertos: int, importada: bool) -> None:
    usados: set[int] = set()
    abertos = 0
    for pr in ctx.gh.listar_prs("all"):
        registo = registo_confiavel(pr)
        if registo is None:
            continue
        if _e_lote(pr, registo):
            usados.add(registo.lote)
            abertos += pr.get("state") == "open"
        importada = importada or _e_lote(pr, registo) or _e_estrutural_da_revisao(pr, registo)
    if not importada or abertos >= max_abertos:
        return
    git = ctx.git
    git.buscar()
    main = git.ler_dados(f"{git.remoto}/main")
    nomes = nomes_tabelas(main)
    for lote in proximos_lotes(ler_lotes(git.raiz / pasta_lotes), usados, main):
        if abertos >= max_abertos:
            break
        if sincronizar(ctx, None, ramo_lote(lote.lote), titulo_lote(lote, nomes), lote,
                       rotulos=rotulos_lote(lote)) is not None:
            abertos += 1


# ---- reconciliação ----------------------------------------------------------------------

def reconciliar(ctx: Contexto) -> None:
    """Faz o que eventos perdidos deixaram por fazer (o GitHub só guarda uma execução pendente por grupo).

    Atualiza as PRs abertas; depois, para cada issue `sugestão` aberta:
    - com PR aberta do bot e sem a etiqueta `sugestão-inválida`: relê-a como numa edição (recupera uma edição cujo
      evento se perdeu); as decisões dos administradores mantêm-se nas propostas que não mudaram, e sem mudanças
      nada é escrito;
    - sem PR aberta: se houver uma PR fechada do bot para ela, trata esse fecho; senão, se não estiver marcada como
      inválida, trata-a como aberta.
    No fim, publica a versão se for preciso e enche a fila da revisão.
    """
    falhas = _atualizar_abertos(ctx)
    issues = ctx.gh.listar_issues(ROTULO_SUGESTAO, "open")
    if issues:
        com_pr = {_ramo(p) for p in ctx.gh.listar_prs("open") if pr_confiavel(p)}
        fechadas: dict[str, dict] | None = None
        for issue in issues:
            n = issue["number"]
            if ramo_issue(n) in com_pr:
                if ROTULO_INVALIDA not in _nomes(issue.get("labels")):
                    _tentar(falhas, f"a releitura da issue #{n}", _tratar_issue, ctx, issue)
                continue
            if fechadas is None:
                fechadas = _prs_fechadas_por_ramo(ctx)
            _tentar(falhas, f"a reconciliação da issue #{n}", _reconciliar_issue, ctx, issue, fechadas)
    _tentar(falhas, "a publicação da versão", lancar_se_necessario, ctx)
    _tentar(falhas, "o enchimento da fila da revisão", encher_fila, ctx)
    _relancar(falhas)


def _prs_fechadas_por_ramo(ctx: Contexto) -> dict[str, dict]:
    """A PR fechada do bot mais recente de cada ramo."""
    fechadas: dict[str, dict] = {}
    for pr in ctx.gh.listar_prs("closed"):
        ref = (pr.get("head") or {}).get("ref")
        if ref and pr_confiavel(pr) and (ref not in fechadas or pr["number"] > fechadas[ref]["number"]):
            fechadas[ref] = pr
    return fechadas


def _reconciliar_issue(ctx: Contexto, issue: dict, fechadas: dict[str, dict]) -> None:
    pr = fechadas.get(ramo_issue(issue["number"]))
    if pr is not None:
        _pr_fechada(ctx, pr)
    elif ROTULO_INVALIDA not in _nomes(issue.get("labels")):
        _tratar_issue(ctx, issue)


# ---- ponto de entrada: python -m secclass.bot ----------------------------------------------

_PUSH_MAIN = "refs/heads/main"
_ACOES = ("publicar", "importar", "reconciliar")


def tratar_push(ctx: Contexto, evento: dict) -> None:
    """`push` para `main` (um Merge ou um push de um administrador): reconstrói as PRs abertas do bot, lança a
    versão se a PR de versão foi fundida e enche a fila da revisão.

    Cada passo corre mesmo que um anterior falhe; no fim, a execução falha com a primeira falha. Os pushes para
    outros ramos e de etiquetas são ignorados.
    """
    if evento.get("ref") != _PUSH_MAIN:
        return
    falhas: list[Exception] = []
    _tentar(falhas, "a atualização das pull requests abertas", atualizar_abertos, ctx)
    _tentar(falhas, "a publicação da versão", lancar_se_necessario, ctx)
    _tentar(falhas, "o enchimento da fila da revisão", encher_fila, ctx)
    _relancar(falhas)


def _executar_acao(ctx: Contexto, acao: str, versao: str, notas: str) -> None:
    """`workflow_dispatch`: a ação escolhida pelo administrador no separador Actions."""
    acao = acao.strip()
    if acao == "publicar":
        numero = publicar(ctx, versao.strip() or None, notas, date.today())
        if numero is not None:
            print(f"secclass: pull request de versão #{numero}.")
    elif acao == "importar":
        importar(ctx)
    elif acao == "reconciliar":
        reconciliar(ctx)
    else:
        raise ValueError(f"Ação desconhecida: «{acao}». As ações possíveis são {', '.join(_ACOES)}.")


def despachar(ctx: Contexto, nome: str, evento: dict, acao: str = "", versao: str = "", notas: str = "") -> None:
    """Chama o tratador do evento `nome` do GitHub Actions; os eventos sem tratador são ignorados."""
    if nome == "issues":
        tratar_issue(ctx, evento)
    elif nome == "issue_comment":
        tratar_comentario(ctx, evento)
    elif nome == "pull_request_target":
        if evento.get("action") == "closed":
            tratar_pr_fechado(ctx, evento)
        else:
            tratar_pr_manual(ctx, evento)
    elif nome == "push":
        tratar_push(ctx, evento)
    elif nome == "schedule":
        reconciliar(ctx)
    elif nome == "workflow_dispatch":
        _executar_acao(ctx, acao, versao, notas)
    else:
        print(f"secclass: o evento «{nome}» não tem tratamento; nada a fazer.")


def _variavel(nome: str) -> str:
    valor = os.environ.get(nome)
    if not valor:
        raise ValueError(f"Falta a variável de ambiente {nome}.")
    return valor


def main() -> int:
    """`python -m secclass.bot` no GitHub Actions.

    Lê o evento (`GITHUB_EVENT_NAME`, `GITHUB_EVENT_PATH`), o acesso (`GITHUB_TOKEN`, `GITHUB_REPOSITORY`) e as
    entradas do `workflow_dispatch` (`ACAO`, `VERSAO`, `NOTAS`) do ambiente; a raiz do repositório é a do checkout
    (`GITHUB_WORKSPACE`, ou a pasta atual). Devolve 0, também nos eventos ignorados; 1 se alguma coisa falhou,
    com uma linha em português e o traceback no stderr.
    """
    nome = os.environ.get("GITHUB_EVENT_NAME", "")
    try:
        caminho = os.environ.get("GITHUB_EVENT_PATH")
        evento = json.loads(Path(caminho).read_text(encoding="utf-8")) if caminho else {}
        ctx = Contexto(GitHub(_variavel("GITHUB_TOKEN"), _variavel("GITHUB_REPOSITORY")),
                       RepoGit(os.environ.get("GITHUB_WORKSPACE") or Path.cwd()))
        despachar(ctx, nome, evento, os.environ.get("ACAO", ""), os.environ.get("VERSAO", ""),
                  os.environ.get("NOTAS", ""))
    except Exception as e:
        print(f"secclass: o bot falhou ao tratar o evento «{nome}»: {str(e) or repr(e)}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
