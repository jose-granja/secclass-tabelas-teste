"""Registo de sugestões: corpo das PRs (legível + registo oculto) e aplicação aos dados."""
from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Literal

from secclass.dados import Dados, Tabela, Termo, prefixo_de, segmentos
from secclass.validar import Erro

_MARCA = "<!-- secclass-registo\n"
# o editor web do GitHub grava o corpo com `\r\n`: o registo lê-se na mesma (e a sincronização seguinte repara-o)
_REGISTO = re.compile(r"<!-- secclass-registo\r?\n(.*?)\r?\n-->", re.DOTALL)
_MAX_RACIONAL = 200


@dataclass
class Item:
    tipo: Literal["titulo", "novo"]
    codigo: str
    para: str
    de: str | None = None
    titulo_en: str | None = None
    origem: str | None = None
    autor: str = ""
    autor_id: int | None = None
    fonte: str = ""
    tipo_problema: str = ""
    prioridade: str = ""
    racional: str = ""
    estado: str = "proposta"  # proposta | rejeitada | alterada | desatualizada
    motivo: str = ""
    decidido_por: str = ""
    # a proposta do contribuidor antes do primeiro `/alterar` (None: nunca alterada; os registos antigos não a têm)
    para_original: str | None = None


@dataclass
class Registo:
    tipo: Literal["comunidade", "manual", "revisao", "estrutural", "versao"]
    itens: list[Item]
    issue: int | None = None
    pr_origem: int | None = None
    lote: int | None = None
    total_lotes: int | None = None
    tabelas_novas: list[dict] = field(default_factory=list)
    versao: str | None = None
    notas: str = ""


@dataclass
class Aplicacao:
    dados: Dados
    registo: Registo
    erros: list[Erro]


_INTRO = {
    "comunidade": "Esta pull request resulta de uma sugestão da comunidade para as tabelas SECClasS.",
    "manual": "Esta pull request contém uma sugestão para as tabelas SECClasS.",
    "revisao": "Esta pull request contém um lote da revisão linguística das tabelas SECClasS.",
    "estrutural": "Esta pull request contém uma alteração estrutural às tabelas SECClasS.",
    "versao": "Esta pull request prepara uma nova versão das tabelas SECClasS.",
}

_AJUDA = """### Comandos (apenas administradores)

- `/rejeitar <códigos> — motivo opcional` rejeita as propostas indicadas (separe os códigos por espaços ou vírgulas; o motivo também pode vir depois de `--`).
- `/repor <códigos>` repõe propostas rejeitadas ou desatualizadas.
- `/alterar <código> = <novo título>` altera o título proposto.
- `/atualizar` reconstrói a proposta a partir da versão atual de `main`.
- Para aceitar, faça **Merge** desta pull request."""


def _celula(texto: str | None, limite: int | None = None) -> str:
    t = (texto or "").replace("\r", "")
    t = " ".join(t.split("\n"))
    if limite is not None and len(t) > limite:
        t = t[:limite].rstrip() + "…"
    return t.replace("|", "\\|").replace("<", "&lt;")


def _linha(i: Item, atual: str) -> str:
    cel = [i.codigo, atual, i.para, i.titulo_en or "", i.prioridade, i.tipo_problema, _celula(i.racional, _MAX_RACIONAL), i.estado]
    cel = [c if k == 6 else _celula(c) for k, c in enumerate(cel)]
    return "| " + " | ".join(cel) + " |"


def corpo_pr(r: Registo) -> str:
    linhas = [
        _INTRO.get(r.tipo, _INTRO["manual"]),
        "",
        "| Código | Título atual | Proposta | Título EN | Prioridade | Tipo | Racional | Estado |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i in r.itens:
        linhas.append(_linha(i, i.de or ""))
    linhas += ["", _AJUDA, ""]
    return "\n".join(linhas) + "\n" + registo_oculto(r)


def registo_oculto(r: Registo) -> str:
    """O registo em JSON num comentário HTML (invisível no corpo da PR); `ler_corpo_pr` lê o último.

    `para_original` só aparece nos itens alterados com `/alterar` (os outros ficam como antes do campo existir).
    """
    dados = asdict(r)
    for i in dados["itens"]:
        if i.get("para_original") is None:
            i.pop("para_original", None)
    registo = json.dumps(dados, ensure_ascii=False).replace("-->", "--\\u003e")
    return _MARCA + registo + "\n-->"


def ler_corpo_pr(corpo: str) -> Registo | None:
    try:
        achados = _REGISTO.findall((corpo or "").replace("\r\n", "\n"))
        if not achados:
            return None
        dados = json.loads(achados[-1])
        if not isinstance(dados, dict):
            return None
        itens = [Item(**i) for i in dados.pop("itens")]
        return Registo(itens=itens, **dados)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def aplicar(r: Registo, d: Dados) -> Aplicacao:
    reg = copy.deepcopy(r)
    dados = copy.deepcopy(d)
    erros: list[Erro] = []
    for nt in reg.tabelas_novas:
        t = Tabela(**nt)
        if dados.metadado(t.prefixo) is None:
            dados.metadados.append(t)
        dados.tabelas.setdefault(t.prefixo, [])
    for i in reg.itens:
        if i.estado in ("rejeitada", "desatualizada"):
            continue
        if i.tipo == "titulo":
            _aplicar_titulo(i, dados)
        else:
            _aplicar_novo(i, dados, erros)
    return Aplicacao(dados, reg, erros)


def _desatualizar(i: Item, motivo: str) -> None:
    i.estado = "desatualizada"
    i.motivo = motivo


def _aplicar_titulo(i: Item, dados: Dados) -> None:
    for termos in dados.tabelas.values():
        for k, t in enumerate(termos):
            if t.codigo != i.codigo:
                continue
            if t.titulo_pt != i.de:
                _desatualizar(i, f"o título atual mudou para «{t.titulo_pt}»")
            else:
                termos[k] = replace(t, titulo_pt=i.para)
            return
    _desatualizar(i, "código inexistente")


def _aplicar_novo(i: Item, dados: Dados, erros: list[Erro]) -> None:
    prefixo = prefixo_de(i.codigo)
    if dados.metadado(prefixo) is None:
        erros.append(Erro("tabela-inexistente", i.codigo, f"a tabela «{prefixo}» não existe (código {i.codigo})"))
        return
    if dados.termo(i.codigo) is not None:
        _desatualizar(i, "o código já existe")
        return
    termos = dados.tabelas.setdefault(prefixo, [])
    termos.append(Termo(i.codigo, i.para, i.titulo_en or "", segmentos(i.codigo), i.origem or "", ""))
    termos.sort(key=lambda t: t.codigo)
