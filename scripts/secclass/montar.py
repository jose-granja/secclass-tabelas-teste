"""Monta o repositório publicável: história das versões 1.0 e 2.0, ferramentas e lotes da revisão.

Uso: `python -m secclass.montar <destino> [--ficticio]` e `python -m secclass.montar --rotulos <raiz>`.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from secclass.dados import Dados, carregar, gravar, prefixo_de
from secclass.importar_v1 import RelatorioV1, importar_v1
from secclass.importar_v2 import importar_v2
from secclass.revisao import ROTULO_TIPO, criar_lotes, gravar_lotes, ler_lotes, ler_revisao, tabelas_novas

V1 = "Tabelas SECClasS v1.0.xlsx"
V2 = "Tabelas.SECClasS.V2.0.xlsx"
REVISAO = "Tabelas.SECClasS.V2.0_revisao.xlsx"
DATA_V1 = "2022-07-01T12:00:00+01:00"
DATA_V2 = "2025-07-21T14:03:39Z"
TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"

_COPIAR = ["scripts", "tests", ".github", "pyproject.toml", "requirements.txt", "requirements-dev.txt",
           "README.md", "CONTRIBUIR.md", "ADMIN.md", ".gitignore"]
_IGNORAR = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".venv", ".superpowers", "dist", ".DS_Store")

_ROTULOS_FIXOS = ["sugestão", "sugestão:título", "sugestão:novo-código", "sugestão-inválida", "revisão-v2.0",
                  "estrutural", "versão"]
_PRIORIDADES = ["prioridade:alta", "prioridade:média", "prioridade:baixa"]


def rotulos(raiz: Path) -> list[str]:
    """Todas as etiquetas que o sistema usa no repositório em `raiz`, sem repetições."""
    prefixos = [m.prefixo for m in carregar(raiz).metadados] + [t.prefixo for t in tabelas_novas()]
    pasta = raiz / "importacao" / "lotes"
    if pasta.is_dir():
        prefixos += [prefixo_de(i.codigo) for lote in ler_lotes(pasta) for i in lote.itens]
    todas = [*_ROTULOS_FIXOS, *(f"tabela:{p}" for p in prefixos), *ROTULO_TIPO.values(), *_PRIORIDADES]
    return list(dict.fromkeys(todas))


def _git(repo: Path, *args: str, datas: str | None = None) -> None:
    env = dict(os.environ)
    if datas:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = datas
    subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                   cwd=repo, env=env, check=True, capture_output=True, text=True)


def _commit(repo: Path, mensagem: str, tag: str | None = None, datas: str | None = None) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", mensagem, datas=datas)
    if tag:
        _git(repo, "tag", "-a", tag, "-m", mensagem, datas=datas)


def _escrever_dados(repo: Path, d: Dados) -> None:
    shutil.rmtree(repo / "tabelas", ignore_errors=True)
    gravar(repo, d)


def _lista(contagens: dict[str, int]) -> str:
    return "\n".join(f"- {p}: {n}" for p, n in contagens.items())


def _notas_v1(v1: Dados, v2: Dados, rel: RelatorioV1) -> str:
    so_v2 = [f"{m.prefixo} ({m.nome})" for m in v2.metadados if m.prefixo not in v1.tabelas]
    return (
        "# SECClasS v1.0\n\n"
        "Notas desta importação para o repositório; o ficheiro da release é o publicado originalmente.\n\n"
        f"## {len(v1.tabelas)} tabelas na v1.0, {len(v2.tabelas)} na v2.0\n\n"
        f"O Excel publicado da v1.0 contém {len(v1.tabelas)} tabelas, enquanto a v2.0 tem {len(v2.tabelas)}. "
        f"As tabelas que só existem a partir da v2.0: {', '.join(so_v2) or 'nenhuma'}.\n\n"
        "## Normalização\n\n"
        "- Os títulos em português foram guardados sem espaços no início ou no fim.\n"
        "- Na tabela SL, o título e o inglês vinham juntos («português - English»); foram separados com a "
        "ajuda da coluna D. Quando a coluna D não permitia separar (vazia ou `#VALUE!`), ficou o texto "
        "inteiro como título em português e o inglês vazio.\n"
        "- As colunas de nível em falta foram calculadas pelo número de grupos do código.\n\n"
        "## Contagens\n\n"
        f"Termos por tabela:\n\n{_lista({p: len(ts) for p, ts in v1.tabelas.items()})}\n\n"
        f"Linhas sem código (notas, cabeçalhos e linhas por atribuir), ignoradas:\n\n"
        f"{_lista(rel.linhas_sem_codigo)}\n\n"
        f"Termos da tabela SL sem título em inglês separável: {rel.sl_sem_ingles}.\n"
    )


def _notas_v2(v2: Dados) -> str:
    return (
        "# SECClasS v2.0\n\n"
        f"O ficheiro publicado da v2.0 ({V2}) não foi alterado; os dados deste repositório foram "
        f"importados dele e voltam a gerar um Excel igual.\n\n"
        f"## {len(v2.tabelas)} tabelas\n\n"
        f"Termos por tabela:\n\n{_lista({p: len(ts) for p, ts in v2.tabelas.items()})}\n\n"
        "Os títulos em português ficam exatamente como foram publicados, mesmo os que têm espaços a mais.\n"
    )


def _fontes(raiz_ferramentas: Path, ficticio: bool, temp: Path) -> Path:
    if not ficticio:
        pasta = raiz_ferramentas / "fontes"
        em_falta = [f for f in (V1, V2, REVISAO) if not (pasta / f).exists()]
        if em_falta:
            raise ValueError(f"Faltam ficheiros em {pasta}: {', '.join(em_falta)}.")
        return pasta
    from secclass.ficticio import criar_revisao, criar_v1, criar_v2
    criar_v1(temp / V1)
    criar_v2(temp / V2)
    criar_revisao(temp / REVISAO)
    return temp


def montar(destino: Path, raiz_ferramentas: Path, ficticio: bool = False) -> None:
    destino = Path(destino)
    if destino.exists() and (not destino.is_dir() or any(destino.iterdir())):
        raise ValueError(f"A pasta {destino} não está vazia: escolha uma pasta nova.")
    with tempfile.TemporaryDirectory() as t:
        fontes = _fontes(raiz_ferramentas, ficticio, Path(t))
        v2 = importar_v2(fontes / V2)
        v1, rel = importar_v1(fontes / V1, {m.prefixo: m.nome for m in v2.metadados}, v2.historico[-1:])
        itens = ler_revisao(fontes / REVISAO, v2)
        destino.mkdir(parents=True, exist_ok=True)
        _git(destino, "init", "-b", "main")

        _escrever_dados(destino, v1)
        _commit(destino, "SECClasS v1.0", "v1.0", DATA_V1)
        _escrever_dados(destino, v2)
        _commit(destino, "SECClasS v2.0", "v2.0", DATA_V2)

        for nome in _COPIAR:
            origem = raiz_ferramentas / nome
            if origem.is_dir():
                shutil.copytree(origem, destino / nome, ignore=_IGNORAR)
            else:
                shutil.copy2(origem, destino / nome)
        (destino / "fontes").mkdir()
        for f in (V1, V2, REVISAO):
            shutil.copy2(fontes / f, destino / "fontes" / f)
        gravar_lotes(criar_lotes(itens, v2), destino / "importacao" / "lotes")
        (destino / "historico").mkdir()
        (destino / "historico" / "notas-v1.0.md").write_bytes(_notas_v1(v1, v2, rel).encode("utf-8"))
        (destino / "historico" / "notas-v2.0.md").write_bytes(_notas_v2(v2).encode("utf-8"))
        _commit(destino, f"Ferramentas de sugestões e versões\n\n{TRAILER}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="secclass.montar", description="Monta o repositório publicável do SECClasS.")
    ap.add_argument("destino", nargs="?", type=Path, help="pasta nova onde criar o repositório")
    ap.add_argument("--ficticio", action="store_true", help="usar folhas de cálculo fictícias em vez das reais")
    ap.add_argument("--rotulos", type=Path, metavar="RAIZ", help="listar as etiquetas do repositório em RAIZ")
    a = ap.parse_args(argv)
    try:
        if a.rotulos:
            print("\n".join(rotulos(a.rotulos)))
        elif a.destino:
            montar(a.destino, Path(__file__).resolve().parents[2], ficticio=a.ficticio)
            print(f"Repositório criado em {a.destino}.")
        else:
            ap.error("indique a pasta de destino ou --rotulos RAIZ")
    except (ValueError, subprocess.CalledProcessError) as e:
        print(getattr(e, "stderr", None) or e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
