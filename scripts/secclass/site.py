"""Dados do site de consulta: versões, diferenças entre versões, ficheiros JSON e CSV descarregáveis."""
from __future__ import annotations

import csv
import io
import json
import argparse
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from secclass.dados import Dados, Termo, carregar
from secclass.git_ops import RepoGit
from secclass.github_api import GitHub

Alteracao = tuple[str, str, str, str]  # (código, tipo, antes, depois)
TIPOS = ("titulo_pt", "titulo_en", "en_acrescentado", "novo", "removido")

PAGINA = Path(__file__).with_name("pagina")
CAMPOS_PR = ("number", "html_url", "created_at", "user.login", "head.repo.full_name", "base.repo.full_name", "body")

_VERSAO = re.compile(r"^v(\d+)\.(\d+)$")
_CABECALHO_CSV = ["tabela", "codigo", "titulo_pt", "titulo_en", "nivel", "origem"]


@dataclass(frozen=True)
class Versao:
    id: str
    tag: str | None
    data: str | None
    dados: Dados


def termos_de(d: Dados) -> list[Termo]:
    """Todos os termos: tabelas pela `ordem`, códigos pela ordem do CSV."""
    return [t for m in sorted(d.metadados, key=lambda m: m.ordem) for t in d.tabelas.get(m.prefixo, [])]


def diferencas(a: Iterable[Termo], b: Iterable[Termo]) -> list[Alteracao]:
    """Alterações de `a` para `b`, por código e, dentro do código, pela ordem de `TIPOS`.

    `origem` e `nivel` não contam. As mesmas regras estão em `logica.js`.
    """
    antes = {t.codigo: t for t in a}
    depois = {t.codigo: t for t in b}
    saida: list[Alteracao] = []
    for c in sorted(antes.keys() | depois.keys()):
        x, y = antes.get(c), depois.get(c)
        if x is None:
            saida.append((c, "novo", "", y.titulo_pt))
        elif y is None:
            saida.append((c, "removido", x.titulo_pt, ""))
        else:
            if x.titulo_pt != y.titulo_pt:
                saida.append((c, "titulo_pt", x.titulo_pt, y.titulo_pt))
            if x.titulo_en != y.titulo_en:
                tipo = "en_acrescentado" if not x.titulo_en else "titulo_en"
                saida.append((c, tipo, x.titulo_en, y.titulo_en))
    # a ordem de inserção já é por código e, em cada código, titulo_pt, titulo_en/en_acrescentado
    return saida


def versoes(raiz: Path) -> list[Versao]:
    """As versões publicadas (etiquetas `vN.M`), da mais antiga à mais recente, e a «proxima» se `main` diferir."""
    repo = RepoGit(raiz)
    tags = sorted((t for t in repo.tags_versao() if _VERSAO.match(t)),
                  key=lambda t: tuple(int(n) for n in _VERSAO.match(t).groups()))
    resultado = [Versao(t[1:], t, repo.data_tag(t)[:10], repo.ler_dados(t)) for t in tags]
    atual = carregar(raiz)
    if not resultado or diferencas(termos_de(resultado[-1].dados), termos_de(atual)):
        resultado.append(Versao("proxima", None, None, atual))
    return resultado


def _json(caminho: Path, valor: object) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(valor, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _csv(d: Dados) -> bytes:
    saida = io.StringIO(newline="")
    escritor = csv.writer(saida)
    escritor.writerow(_CABECALHO_CSV)
    for m in sorted(d.metadados, key=lambda m: m.ordem):
        for t in d.tabelas.get(m.prefixo, []):
            escritor.writerow([m.prefixo, t.codigo, t.titulo_pt, t.titulo_en, t.nivel, t.origem])
    return b"\xef\xbb\xbf" + saida.getvalue().encode("utf-8")


def escrever_dados(versoes: list[Versao], saida: Path, *, repo: str | None, agora: str) -> None:
    """Escreve `dados/manifesto.json`, `dados/<id>.json`, `dados/diferencas.json` e `descarregar/SECClasS-<id>.csv`."""
    pares = [(a, b) for a, b in zip(versoes, versoes[1:])]
    alteracoes = {(a.id, b.id): diferencas(termos_de(a.dados), termos_de(b.dados)) for a, b in pares}
    publicadas = [v for v in versoes if v.tag is not None]
    manifesto_versoes = []
    for i, v in enumerate(versoes):
        entrada: dict = {"id": v.id, "tag": v.tag, "data": v.data, "termos": len(termos_de(v.dados))}
        if v.tag is None:
            anteriores = versoes[:i]
            antes = termos_de(anteriores[-1].dados) if anteriores else []
            entrada["n"] = len({x[0] for x in diferencas(antes, termos_de(v.dados))})
        manifesto_versoes.append(entrada)
    _json(saida / "dados" / "manifesto.json", {
        "repo": repo,
        "construido": agora,
        "ficticio": "(fictício)" in versoes[-1].dados.introducao if versoes else False,
        "atual": publicadas[-1].id if publicadas else None,
        "versoes": manifesto_versoes,
    })
    for v in versoes:
        _json(saida / "dados" / f"{v.id}.json", {
            "id": v.id,
            "tabelas": [{"prefixo": m.prefixo, "nome": m.nome, "descricao": m.descricao, "ordem": m.ordem}
                        for m in sorted(v.dados.metadados, key=lambda m: m.ordem)],
            "termos": [[t.codigo, t.titulo_pt, t.titulo_en, t.origem] for t in termos_de(v.dados)],
        })
        destino = saida / "descarregar" / f"SECClasS-{v.id}.csv"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(_csv(v.dados))
    _json(saida / "dados" / "diferencas.json", [
        {"de": a.id, "para": b.id, "alteracoes": [list(x) for x in alteracoes[(a.id, b.id)]]} for a, b in pares])


def _agora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reduzir_pr(pr: dict) -> dict:
    """Só os campos de `CAMPOS_PR`, com os mesmos nomes da API; valores em falta ficam `None`."""
    saida: dict = {}
    for caminho in CAMPOS_PR:
        *pais, folha = caminho.split(".")
        valor = pr
        for chave in caminho.split("."):
            valor = valor.get(chave) if isinstance(valor, dict) else None
        destino = saida
        for chave in pais:
            destino = destino.setdefault(chave, {})
        destino[folha] = valor
    return saida


def recolher_sugestoes(token: str | None, repo: str | None, *, cliente=GitHub) -> dict:
    """Os PRs abertos, reduzidos. Sem token ou repositório, ou se a API falhar, devolve a lista vazia sem falhar."""
    if not token or not repo:
        return {"obtido": None, "prs": []}
    try:
        prs = cliente(token, repo).listar_prs("open")
        return {"obtido": _agora(), "prs": [reduzir_pr(p) for p in prs]}
    except Exception as erro:  # a construção do site nunca falha por causa do GitHub
        print(f"Aviso: sugestões em espera não obtidas ({erro})", file=sys.stderr)
        return {"obtido": None, "prs": []}


def _verificar_saida(raiz: Path, saida: Path) -> None:
    """Recusa (SystemExit) esvaziar uma pasta que possa ser outra coisa que não uma saída anterior."""
    s = saida.resolve()
    if s == raiz.resolve() or s in raiz.resolve().parents:
        raise SystemExit(f"Recuso apagar {saida}: é o repositório ou uma pasta que o contém. "
                         "Escolha uma pasta nova ou vazia.")
    if not s.exists():
        return
    if not s.is_dir():
        raise SystemExit(f"Recuso apagar {saida}: não é uma pasta. Escolha uma pasta nova ou vazia.")
    if any(s.iterdir()) and not ((s / ".nojekyll").exists() or (s / "dados" / "manifesto.json").exists()):
        raise SystemExit(f"Recuso apagar {saida}: não parece uma saída anterior do site (falta .nojekyll). "
                         "Escolha uma pasta nova ou vazia.")


def construir(raiz: Path, saida: Path, *, repo: str | None, token: str | None,
              agora: str | None = None, cliente=GitHub) -> dict:
    """Gera o site em `saida` (esvaziada primeiro) e devolve o registo das sugestões.

    `cliente` é o construtor do cliente da API (`(token, repo) -> obj com listar_prs`), injetável nos testes.
    `saida` só é esvaziada se não existir, estiver vazia ou parecer uma saída anterior do site.
    """
    _verificar_saida(raiz, saida)
    vs = versoes(raiz)
    if saida.exists():
        shutil.rmtree(saida)
    shutil.copytree(PAGINA, saida, ignore=shutil.ignore_patterns(".DS_Store"))
    (saida / ".nojekyll").write_text("", encoding="utf-8")
    escrever_dados(vs, saida, repo=repo, agora=agora or _agora())
    sugestoes = recolher_sugestoes(token, repo, cliente=cliente)
    _json(saida / "dados" / "sugestoes.json", sugestoes)
    return sugestoes


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="secclass.site", description="Gera o site de consulta do SECClasS.")
    p.add_argument("--raiz", type=Path, default=Path("."))
    p.add_argument("--saida", type=Path, default=Path("_site"))
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or None)
    a = p.parse_args(argv)
    sugestoes = construir(a.raiz, a.saida, repo=a.repo, token=os.environ.get("GITHUB_TOKEN") or None)
    n = len(json.loads((a.saida / "dados" / "manifesto.json").read_text(encoding="utf-8"))["versoes"])
    print(f"Site gerado em {a.saida}: {n} versões, {len(sugestoes['prs'])} sugestões em espera (PRs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
