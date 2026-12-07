"""Ajudas de teste: devolvem sempre um novo `Dados`, sem alterar o original."""
from __future__ import annotations

import copy
from dataclasses import replace

from secclass.dados import Dados, Tabela, Termo, prefixo_de


def copia(d: Dados) -> Dados:
    return copy.deepcopy(d)


def troca(d: Dados, codigo: str, **campos) -> Dados:
    novo = copia(d)
    for termos in novo.tabelas.values():
        for i, t in enumerate(termos):
            if t.codigo == codigo:
                termos[i] = replace(t, **campos)
                return novo
    raise KeyError(codigo)


def remove(d: Dados, codigo: str) -> Dados:
    novo = copia(d)
    for prefixo, termos in novo.tabelas.items():
        novo.tabelas[prefixo] = [t for t in termos if t.codigo != codigo]
    return novo


def adiciona(d: Dados, termo: Termo) -> Dados:
    novo = copia(d)
    termos = novo.tabelas.setdefault(prefixo_de(termo.codigo), [])
    termos.append(termo)
    termos.sort(key=lambda t: t.codigo)
    return novo


def nova_tabela(d: Dados, prefixo: str) -> Dados:
    novo = copia(d)
    ordem = max((m.ordem for m in novo.metadados), default=0) + 1
    novo.metadados.append(Tabela(prefixo, f"Tabela {prefixo}", f"{prefixo}-Nova", "Tabela nova (teste)", ordem))
    novo.tabelas[prefixo] = []
    return novo
