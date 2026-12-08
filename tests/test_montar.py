import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

from secclass.dados import carregar, dados_de_ficheiros
from secclass.excel import gerar_excel, valores_folha
from secclass.importar_v2 import importar_v2
from secclass.montar import main, montar, rotulos

RAIZ = Path(__file__).resolve().parent.parent


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture(scope="module")
def repo_ficticio(tmp_path_factory):
    destino = tmp_path_factory.mktemp("montar") / "r"
    montar(destino, RAIZ, ficticio=True)
    return destino


def test_montar_ficticio_tem_historia_e_tags(repo_ficticio):
    r = repo_ficticio
    log = git(r, "log", "--format=%s|%aI", "--reverse").splitlines()
    assert [l.split("|")[0] for l in log] == ["SECClasS v1.0", "SECClasS v2.0", "Ferramentas de sugestões e versões"]
    assert log[0].split("|")[1].startswith("2022-07-01") and log[1].split("|")[1].startswith("2025-07-21")
    assert git(r, "tag").split() == ["v1.0", "v2.0"]
    assert git(r, "cat-file", "-t", "v1.0").strip() == "tag" and git(r, "cat-file", "-t", "v2.0").strip() == "tag"
    assert carregar(r).versao == "2.0" and any((r / "importacao/lotes").iterdir())


def test_datas_de_autor_e_de_committer_nos_commits_historicos(repo_ficticio):
    datas = git(repo_ficticio, "log", "--format=%aI|%cI", "--reverse").splitlines()
    assert datas[0] == "2022-07-01T12:00:00+01:00|2022-07-01T12:00:00+01:00"
    assert datas[1] == "2025-07-21T14:03:39+00:00|2025-07-21T14:03:39+00:00"


def test_autor_e_o_utilizador_local_e_trailer_so_no_terceiro(repo_ficticio):
    r = repo_ficticio
    nome = git(RAIZ, "config", "user.name").strip()
    assert set(git(r, "log", "--format=%an").splitlines()) == {nome}
    corpos = git(r, "log", "--format=%B%x00", "--reverse").split("\0")
    assert "Co-Authored-By" not in corpos[0] and "Co-Authored-By" not in corpos[1]
    assert corpos[2].strip().endswith("Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")


def test_versoes_e_ficheiros_de_cada_commit(repo_ficticio):
    r = repo_ficticio
    assert git(r, "show", "v1.0:VERSAO").strip() == "1.0" and git(r, "show", "v2.0:VERSAO").strip() == "2.0"
    v1 = git(r, "ls-tree", "-r", "--name-only", "v1.0").split()
    assert sorted(v1) == sorted(["HISTORICO.md", "VERSAO", "tabelas/introducao.md", "tabelas/tabelas.yml",
                                 "tabelas/Co.csv", "tabelas/SL.csv"])
    assert "tabelas/Pr.csv" in git(r, "ls-tree", "-r", "--name-only", "v2.0").split()
    assert git(r, "status", "--porcelain").strip() == ""


def test_ferramentas_copiadas_e_o_que_fica_de_fora(repo_ficticio):
    r = repo_ficticio
    ficheiros = set(git(r, "ls-files").splitlines())
    for esperado in ("scripts/secclass/montar.py", "scripts/configurar_github.sh", "scripts/proteger_main.sh",
                     "tests/test_montar.py", ".github/workflows/bot.yml", ".github/ISSUE_TEMPLATE/novo-codigo.yml",
                     "pyproject.toml", "requirements.txt", "requirements-dev.txt", "README.md", "CONTRIBUIR.md",
                     "ADMIN.md", ".gitignore", "historico/notas-v1.0.md", "historico/notas-v2.0.md",
                     "fontes/Tabelas SECClasS v1.0.xlsx", "fontes/Tabelas.SECClasS.V2.0.xlsx",
                     "fontes/Tabelas.SECClasS.V2.0_revisao.xlsx", "importacao/lotes/001.json"):
        assert esperado in ficheiros, esperado
    proibidos = ("__pycache__", ".pytest_cache", ".venv", ".superpowers", "docs/superpowers", "sources/",
                 "dist/", ".DS_Store")
    assert not [f for f in ficheiros if any(p in f for p in proibidos)]


def test_notas_historicas(repo_ficticio):
    v1 = (repo_ficticio / "historico/notas-v1.0.md").read_text(encoding="utf-8")
    v2 = (repo_ficticio / "historico/notas-v2.0.md").read_text(encoding="utf-8")
    assert "2 tabelas" in v1 and "3 tabelas" in v2 and "SL" in v1 and "Pr" in v2
    assert "sem código" in v1 and "não foi alterado" in v2


def test_destino_nao_vazio_e_recusado(tmp_path, capsys):
    (tmp_path / "x").write_text("ocupado")
    assert main([str(tmp_path), "--ficticio"]) == 2
    assert "não está vazia" in capsys.readouterr().err
    assert [p.name for p in tmp_path.iterdir()] == ["x"]
    with pytest.raises(ValueError):
        montar(tmp_path, RAIZ, ficticio=True)


def test_destino_existente_mas_vazio_serve(tmp_path):
    (tmp_path / "v").mkdir()
    montar(tmp_path / "v", RAIZ, ficticio=True)
    assert (tmp_path / "v/.git").is_dir()


def test_rotulos_do_repositorio_ficticio(repo_ficticio):
    r = rotulos(repo_ficticio)
    fixos = ["sugestão", "sugestão:título", "sugestão:novo-código", "sugestão-inválida", "revisão-v2.0",
             "estrutural", "versão"]
    assert r[:7] == fixos and len(r) == len(set(r))
    assert {"tabela:Co", "tabela:SL", "tabela:Pr", "tabela:PC", "tabela:RK"} <= set(r)
    assert {"tipo:brasileirismo", "tipo:novo-código", "tipo:gralha", "tipo:por-traduzir"} <= set(r)
    assert {"prioridade:alta", "prioridade:média", "prioridade:baixa"} <= set(r)


def test_cli_rotulos_uma_por_linha(repo_ficticio):
    out = subprocess.run([sys.executable, "-m", "secclass.montar", "--rotulos", str(repo_ficticio)],
                         cwd=RAIZ, env={"PYTHONPATH": str(RAIZ / "scripts"), "PATH": ""}, check=True,
                         capture_output=True, text=True).stdout
    assert out.splitlines() == rotulos(repo_ficticio)


@pytest.mark.parametrize("script", ["configurar_github.sh", "proteger_main.sh"])
def test_scripts_shell_sintaxe(script):
    subprocess.run(["bash", "-n", str(RAIZ / "scripts" / script)], check=True)


def test_scripts_shell_conteudo():
    cfg = (RAIZ / "scripts/configurar_github.sh").read_text(encoding="utf-8")
    for parte in ("set -euo pipefail", "gh auth status", "--delete-branch-on-merge", "--enable-squash-merge",
                  "--enable-merge-commit=false", "--enable-rebase-merge=false", "push origin --tags",
                  "secclass.montar --rotulos", "label create", "--force", "SECClasS v1.0", "SECClasS v2.0",
                  "default_workflow_permissions=write", "can_approve_pull_request_reviews=true"):
        assert parte in cfg, parte
    prot = (RAIZ / "scripts/proteger_main.sh").read_text(encoding="utf-8")
    for parte in ("set -euo pipefail", '"contexts": ["validar"]', '"strict": false', '"enforce_admins": false',
                  '"required_approving_review_count": 0', '"restrictions": null', "isPrivate"):
        assert parte in prot, parte


def test_guias_em_portugues_com_o_essencial():
    readme = (RAIZ / "README.md").read_text(encoding="utf-8")
    assert "Conteúdo derivado do Uniclass 2015 (NBS); publicação sujeita a acordo com o Iscte" in readme
    assert "issues/new?template=alterar-titulo.yml" in readme and "issues/new?template=novo-codigo.yml" in readme
    assert "Releases" in readme
    admin = (RAIZ / "ADMIN.md").read_text(encoding="utf-8")
    for parte in ("/rejeitar", "/repor", "/alterar", "/atualizar", "estrutural", "revisao/estrutural-pc-rk",
                  "proteger_main.sh", "_99", "validar", "pai-inexistente", "importacao/lotes", "acao",
                  "reconciliar"):
        assert parte in admin, parte
    contribuir = (RAIZ / "CONTRIBUIR.md").read_text(encoding="utf-8")
    assert "UTF-8 sem BOM" in contribuir and "5 grupos" in contribuir.replace("cinco", "5")


def test_contribuir_explica_os_botoes_do_site():
    contribuir = (RAIZ / "CONTRIBUIR.md").read_text(encoding="utf-8")
    # os formulários do site vêm começados, não prontos: o título atual substitui-se, o código completa-se
    assert "só falta confirmar e enviar" not in contribuir
    for parte in ("«Sugerir novo título»", "título atual", "«Propor subcódigo»", "`_`", "«About»"):
        assert parte in contribuir, parte


def test_admin_avisos_da_revisao_final():
    admin = (RAIZ / "ADMIN.md").read_text(encoding="utf-8")
    for parte in ("2000 minutos", "60 dias", "Enable workflow",  # minutos das Actions e workflows agendados
                  "fontes/Tabelas.SECClasS.V2.0_revisao.xlsx", "reescrita",  # antes de tornar público
                  "Ordem dos lotes", "prioridade:…",  # a ordem dos lotes não segue a prioridade
                  "Não edite a descrição das PRs do robô"):
        assert parte in admin, parte


# ---- dados reais -------------------------------------------------------------------

@pytest.fixture(scope="module")
def repo_real(tmp_path_factory):
    if not all((RAIZ / "fontes" / f).exists() for f in (
            "Tabelas SECClasS v1.0.xlsx", "Tabelas.SECClasS.V2.0.xlsx", "Tabelas.SECClasS.V2.0_revisao.xlsx")):
        pytest.skip("fontes/ não disponível")
    destino = tmp_path_factory.mktemp("montar_real") / "r"
    montar(destino, RAIZ)
    return destino


@pytest.mark.dados_reais
def test_montar_v2_regenera_igual(repo_real, tmp_path):
    original = RAIZ / "fontes" / "Tabelas.SECClasS.V2.0.xlsx"
    d = dados_de_ficheiros(lambda rel: subprocess.run(
        ["git", "show", f"v2.0:{rel}"], cwd=repo_real, capture_output=True).stdout.decode("utf-8") or None)
    gerar_excel(d, tmp_path / "v2.xlsx")
    a, b = load_workbook(original, data_only=True), load_workbook(tmp_path / "v2.xlsx")
    assert a.sheetnames == b.sheetnames
    for nome in a.sheetnames:
        assert valores_folha(a[nome]) == valores_folha(b[nome]), nome
    assert importar_v2(original).tabelas == d.tabelas
    assert len(git(repo_real, "ls-tree", "-r", "--name-only", "v1.0").split()) == 8 + 4


@pytest.mark.dados_reais
def test_rotulos_reais_incluem_pc_e_rk(repo_real):
    r = rotulos(repo_real)
    assert {"tabela:PC", "tabela:RK", "tabela:Pr", "tabela:Ro"} <= set(r) and len(r) == len(set(r))
