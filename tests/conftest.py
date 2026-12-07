from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def fontes() -> Path:
    pasta = RAIZ / "fontes"
    ficheiros = [
        "Tabelas SECClasS v1.0.xlsx",
        "Tabelas.SECClasS.V2.0.xlsx",
        "Tabelas.SECClasS.V2.0_revisao.xlsx",
    ]
    if not all((pasta / f).exists() for f in ficheiros):
        pytest.skip("fontes/ não disponível")
    return pasta


@pytest.fixture
def dados_mini(tmp_path_factory):
    """Mini v2.0 fictício; novo `Dados` por teste (é mutável)."""
    from secclass.ficticio import criar_v2
    from secclass.importar_v2 import importar_v2

    xlsx = tmp_path_factory.mktemp("mini") / "v2.xlsx"
    criar_v2(xlsx)
    return importar_v2(xlsx)


BOT = ["-c", "user.name=github-actions[bot]",
       "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]


@pytest.fixture
def repo_git(tmp_path, dados_mini):
    """`origin` bare + clone cuja `main` contém os ficheiros de `dados_mini`."""
    import subprocess

    from secclass.dados import ficheiros_de_dados
    from secclass.git_ops import RepoGit

    def git(*args, cwd=tmp_path):
        subprocess.run(["git", *BOT, *args], cwd=cwd, check=True, capture_output=True, text=True)

    origin = tmp_path / "origin.git"
    git("init", "--bare", "-b", "main", str(origin))
    clone = tmp_path / "clone"
    git("clone", str(origin), str(clone))
    git("checkout", "-b", "main", cwd=clone)
    for rel, texto in ficheiros_de_dados(dados_mini).items():
        p = clone / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(texto.encode("utf-8"))
    git("add", "-A", cwd=clone)
    git("commit", "-m", "base", cwd=clone)
    git("push", "origin", "main", cwd=clone)
    git("fetch", "origin", cwd=clone)
    return RepoGit(clone)


@pytest.fixture
def ctx(repo_git):
    """Contexto do bot: GitHub falso em memória + `repo_git`."""
    from falso_github import FalsoGitHub

    from secclass.bot import Contexto

    return Contexto(FalsoGitHub(), repo_git)
