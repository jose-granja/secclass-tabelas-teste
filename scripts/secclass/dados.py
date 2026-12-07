"""Modelo de dados do SECClasS e leitura/escrita dos ficheiros do repositório."""
from __future__ import annotations

import csv
import io
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import yaml

CABECALHO = ["codigo", "titulo_pt", "titulo_en", "nivel", "origem", "adicionado"]
_CABECALHO_HISTORICO = "# Histórico de versões\n\n"
_SEPARADOR_HISTORICO = "\n\n---\n\n"


@dataclass(frozen=True)
class Termo:
    codigo: str
    titulo_pt: str
    titulo_en: str
    nivel: int
    origem: str
    adicionado: str


@dataclass(frozen=True)
class Tabela:
    prefixo: str
    nome: str
    folha: str
    descricao: str
    ordem: int


@dataclass
class Dados:
    tabelas: dict[str, list[Termo]] = field(default_factory=dict)
    metadados: list[Tabela] = field(default_factory=list)
    historico: list[str] = field(default_factory=list)
    introducao: str = ""
    versao: str = ""

    def termo(self, codigo: str) -> Termo | None:
        for termos in self.tabelas.values():
            for t in termos:
                if t.codigo == codigo:
                    return t
        return None

    def metadado(self, prefixo: str) -> Tabela | None:
        for m in self.metadados:
            if m.prefixo == prefixo:
                return m
        return None


def segmentos(codigo: str) -> int:
    return len(codigo.split("_"))


def pai(codigo: str) -> str | None:
    partes = codigo.split("_")
    return "_".join(partes[:-1]) if len(partes) > 2 else None


def prefixo_de(codigo: str) -> str:
    return codigo.split("_", 1)[0]


def _csv_de_termos(termos: list[Termo]) -> str:
    saida = io.StringIO(newline="")
    w = csv.writer(saida, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    w.writerow(CABECALHO)
    for t in sorted(termos, key=lambda t: t.codigo):
        w.writerow([t.codigo, t.titulo_pt, t.titulo_en, t.nivel, t.origem, t.adicionado])
    return saida.getvalue()


def _termos_de_csv(texto: str) -> list[Termo]:
    leitor = csv.reader(io.StringIO(texto, newline=""))
    linhas = list(leitor)
    if not linhas or linhas[0] != CABECALHO:
        raise ValueError("cabeçalho CSV inválido")
    return [Termo(c, pt, en, int(n), o, a) for c, pt, en, n, o, a in linhas[1:]]


def _sem_nova_linha(texto: str) -> str:
    return texto[:-1] if texto.endswith("\n") else texto


def ficheiros_de_dados(d: Dados) -> dict[str, str]:
    metadados = sorted(d.metadados, key=lambda m: m.ordem)
    f: dict[str, str] = {
        "tabelas/tabelas.yml": yaml.safe_dump(
            [asdict(m) for m in metadados], allow_unicode=True, sort_keys=False, width=10**6),
        "tabelas/introducao.md": d.introducao + "\n",
        "HISTORICO.md": _CABECALHO_HISTORICO + _SEPARADOR_HISTORICO.join(d.historico) + "\n",
        "VERSAO": d.versao + "\n",
    }
    for m in metadados:
        f[f"tabelas/{m.prefixo}.csv"] = _csv_de_termos(d.tabelas.get(m.prefixo, []))
    return f


def dados_de_ficheiros(ler: Callable[[str], str | None]) -> Dados:
    yml = ler("tabelas/tabelas.yml")
    metadados = [Tabela(**m) for m in (yaml.safe_load(yml) or [])] if yml else []
    tabelas: dict[str, list[Termo]] = {}
    for m in metadados:
        texto = ler(f"tabelas/{m.prefixo}.csv")
        tabelas[m.prefixo] = _termos_de_csv(texto) if texto is not None else []
    hist = ler("HISTORICO.md")
    historico: list[str] = []
    if hist:
        corpo = _sem_nova_linha(hist)
        if corpo.startswith(_CABECALHO_HISTORICO):
            corpo = corpo[len(_CABECALHO_HISTORICO):]
        historico = corpo.split(_SEPARADOR_HISTORICO) if corpo else []
    return Dados(
        tabelas=tabelas,
        metadados=metadados,
        historico=historico,
        introducao=_sem_nova_linha(ler("tabelas/introducao.md") or ""),
        versao=_sem_nova_linha(ler("VERSAO") or ""),
    )


def carregar(raiz: Path) -> Dados:
    def ler(rel: str) -> str | None:
        p = raiz / rel
        return p.read_bytes().decode("utf-8") if p.exists() else None

    return dados_de_ficheiros(ler)


def gravar(raiz: Path, d: Dados) -> None:
    ficheiros = ficheiros_de_dados(d)
    pasta = raiz / "tabelas"
    pasta.mkdir(parents=True, exist_ok=True)
    esperados = {rel for rel in ficheiros if rel.endswith(".csv")}
    for csv_antigo in pasta.glob("*.csv"):
        if f"tabelas/{csv_antigo.name}" not in esperados:
            csv_antigo.unlink()
    for rel, texto in ficheiros.items():
        (raiz / rel).write_bytes(texto.encode("utf-8"))
