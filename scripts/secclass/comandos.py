"""Comandos do administrador nos comentários de uma PR de sugestão."""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, replace
from typing import Literal

from secclass.dados import Dados
from secclass.registo import Item, Registo

_NOMES = ("rejeitar", "repor", "alterar", "atualizar")
_COMANDO = re.compile(r"^ {0,3}/(\S+)(?:[ \t]+(.*))?$")
_CITACAO = re.compile(r"^ {0,3}>")
_CERCA = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_SEP_MOTIVO = re.compile(r"\s*(?:—|–|--)\s*")
_SEP_CODIGOS = re.compile(r"[\s,]+")


@dataclass
class Comando:
    nome: Literal["rejeitar", "repor", "alterar", "atualizar"]
    codigos: list[str]
    titulo: str | None = None
    motivo: str = ""


def _codigos(texto: str) -> list[str]:
    return [c for c in _SEP_CODIGOS.split(texto.strip()) if c]


def _comando(nome: str, args: str) -> Comando:
    if nome == "atualizar":
        return Comando("atualizar", [])
    if nome == "rejeitar":
        partes = _SEP_MOTIVO.split(args, maxsplit=1)
        motivo = partes[1].strip() if len(partes) > 1 else ""
        return Comando("rejeitar", _codigos(partes[0]), motivo=motivo)
    if nome == "alterar":
        esq, igual, dir_ = args.partition("=")
        return Comando("alterar", _codigos(esq), titulo=dir_.strip() if igual else None)
    return Comando("repor", _codigos(args))


def ler_comandos(texto: str) -> list[Comando]:
    cmds: list[Comando] = []
    cerca: tuple[str, int] | None = None
    for linha in (texto or "").splitlines():
        m = _CERCA.match(linha)
        if cerca is not None:
            if m and m.group(1)[0] == cerca[0] and len(m.group(1)) >= cerca[1] and not m.group(2).strip():
                cerca = None
            continue
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            cerca = (m.group(1)[0], len(m.group(1)))
            continue
        if _CITACAO.match(linha):
            continue
        m = _COMANDO.match(linha)
        if not m:
            continue
        nome = m.group(1).lower()
        if nome in _NOMES:
            cmds.append(_comando(nome, m.group(2) or ""))
    return cmds


def _por_codigo(r: Registo, codigo: str) -> list[Item]:
    return [i for i in r.itens if i.codigo.lower() == codigo.lower()]


def executar(r: Registo, cmds: list[Comando], autor: str, main: Dados) -> tuple[Registo, list[str]]:
    r = copy.deepcopy(r)
    msgs: list[str] = []
    for c in cmds:
        if c.nome == "atualizar":
            continue
        if not c.codigos:
            msgs.append(f"/{c.nome}: faltam os códigos (por exemplo, `/{c.nome} Pr_15`).")
            continue
        if c.nome == "alterar":
            if len(c.codigos) != 1:
                msgs.append("/alterar: indique exatamente um código (`/alterar <código> = <título>`).")
                continue
            if c.titulo is None:
                msgs.append("/alterar: falta o sinal `=` (`/alterar <código> = <título>`).")
                continue
            if not c.titulo.strip():
                msgs.append("/alterar: falta o novo título depois do sinal `=`.")
                continue
        for codigo in c.codigos:
            itens = _por_codigo(r, codigo)
            if not itens:
                msgs.append(f"{codigo} não faz parte desta sugestão.")
                continue
            for i in itens:
                _aplicar(c, i, autor, main)
    return r, msgs


def _titulo_em_main(i: Item, main: Dados) -> str | None:
    atual = main.termo(i.codigo)
    return atual.titulo_pt if atual else None


def _aplicar(c: Comando, i: Item, autor: str, main: Dados) -> None:
    if c.nome == "rejeitar":
        i.estado, i.motivo, i.decidido_por = "rejeitada", c.motivo, autor
    elif c.nome == "alterar":
        if i.para_original is None:
            i.para_original = i.para  # a proposta do contribuidor, para a comparar com edições posteriores
        # como `/repor`: uma proposta desatualizada alterada não volta a ficar desatualizada logo a seguir
        i.de = _titulo_em_main(i, main)
        i.para, i.estado, i.decidido_por, i.motivo = (c.titulo or "").strip(), "alterada", autor, ""
    elif c.nome == "repor":
        i.de = _titulo_em_main(i, main)
        if i.estado in ("rejeitada", "desatualizada"):
            i.estado, i.motivo, i.decidido_por = "proposta", "", ""


# ---- decisões do administrador numa proposta relida (issue editada, PR feita à mão reaberta) --------------------

_DECIDIDAS = ("rejeitada", "alterada")


def proposta_do_contribuidor(i: Item) -> tuple:
    """O que o contribuidor propôs: tipo, código, título PT (o de antes de um `/alterar`), título EN e origem."""
    return (i.tipo, i.codigo, i.para if i.para_original is None else i.para_original, i.titulo_en, i.origem)


def manter_decisoes(anterior: Registo | None, novo: Registo) -> tuple[Registo, list[Item]]:
    """`novo` (relido do formulário ou do diff) com as decisões de `anterior` nas propostas que não mudaram.

    Uma proposta que não mudou (`proposta_do_contribuidor` igual) fica como estava no registo anterior (estado,
    título do administrador, motivo, `de`); só o racional passa a ser o novo. Devolve também os itens de `anterior`
    com uma decisão de um administrador (rejeitada ou alterada) que deixou de se aplicar, porque a proposta mudou
    ou saiu da sugestão.
    """
    novo = copy.deepcopy(novo)
    if anterior is None:
        return novo, []
    antigos = {i.codigo: i for i in anterior.itens}
    mantidos: set[str] = set()
    for k, i in enumerate(novo.itens):
        a = antigos.get(i.codigo)
        if a is not None and proposta_do_contribuidor(a) == proposta_do_contribuidor(i):
            novo.itens[k] = replace(copy.deepcopy(a), racional=i.racional)
            mantidos.add(i.codigo)
    return novo, [a for a in anterior.itens if a.estado in _DECIDIDAS and a.codigo not in mantidos]


def descrever_decisao(i: Item) -> str:
    quem = i.decidido_por or "um administrador"
    if i.estado == "alterada":
        return f"{i.codigo}: alterada por {quem} para «{i.para}»"
    motivo = f" ({i.motivo.strip()})" if i.motivo.strip() else ""
    return f"{i.codigo}: rejeitada por {quem}{motivo}"
