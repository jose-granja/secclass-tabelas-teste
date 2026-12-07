import subprocess

import pytest
import yaml
from ajudas import adiciona, copia, nova_tabela, remove, troca

from secclass.dados import CABECALHO, Termo, ficheiros_de_dados
from secclass.validar import (
    Erro,
    problemas_titulo,
    validar_alteracoes,
    validar_caminhos,
    validar_ficheiros,
    validar_integridade,
)


def regras(erros):
    return {e.regra for e in erros}


CASOS = [
    ("campo-bloqueado", lambda d: troca(d, "Pr_15", titulo_en="Other")),
    ("campo-bloqueado", lambda d: troca(d, "Pr_15", nivel=3)),
    ("remocao", lambda d: remove(d, "Pr_15_31_04_02")),
    ("pai-inexistente", lambda d: adiciona(d, Termo("Pr_15_99_01", "Novo", "New", 4, "uniclass", ""))),
    ("codigo-formato", lambda d: adiciona(d, Termo("Pr_15_3", "Novo", "New", 3, "uniclass", ""))),
    ("codigo-formato", lambda d: adiciona(d, Termo("Pr_15_31_04_02_01_01", "Novo", "New", 6, "uniclass", ""))),
    ("espacos", lambda d: troca(d, "Pr_15", titulo_pt="Produtos  preparatórios")),
    ("espacos", lambda d: troca(d, "Pr_15", titulo_pt="Produtos ")),
    ("caracteres-invalidos", lambda d: troca(d, "Pr_15", titulo_pt="Produtos\npreparatórios")),
    ("caracteres-invalidos", lambda d: troca(d, "Pr_15", titulo_pt="Produtos\u00a0x")),
    ("placeholder", lambda d: troca(d, "Pr_15", titulo_pt="A aguardar tradução")),
    ("titulo-vazio", lambda d: troca(d, "Pr_15", titulo_pt="  ")),
    ("titulo-en-vazio", lambda d: adiciona(d, Termo("Pr_15_31_99", "Novo", "", 4, "uniclass", ""))),
    ("adicionado-preenchido", lambda d: adiciona(d, Termo("Co_20_99", "Novo", "New", 3, "secclass", "Julho 2025"))),
    ("codigo-formato", lambda d: adiciona(d, Termo("Pr_15_\u0669\u0669", "Novo", "New", 3, "uniclass", ""))),
    ("codigo-formato", lambda d: adiciona(d, Termo("Pr_15_\uff19\uff19", "Novo", "New", 3, "uniclass", ""))),
    ("tabela-nova", lambda d: nova_tabela(d, "RK")),
    ("sem-alteracao", lambda d: troca(d, "Pr_15", titulo_pt="Produtos de cerâmica")),
    ("codigo-existente", lambda d: _mover(d)),
    ("espacos", lambda d: adiciona(d, Termo("Pr_15_31_99", "Novo", "New  one", 4, "uniclass", ""))),
]


def _mover(d):
    """Código existente em Pr passa a existir também noutra tabela."""
    novo = copia(d)
    t = novo.termo("Pr_20")
    novo.tabelas["Pr"] = [x for x in novo.tabelas["Pr"] if x.codigo != "Pr_20"]
    novo.tabelas["Co"].append(t)
    return novo


@pytest.mark.parametrize("regra,mudanca", CASOS)
def test_regra_falha(dados_mini, regra, mudanca):
    assert regra in regras(validar_alteracoes(dados_mini, mudanca(copia(dados_mini))))


def test_mensagem_inclui_regra(dados_mini):
    erros = validar_alteracoes(dados_mini, remove(dados_mini, "Pr_15_31_04_02"))
    assert erros and all(e.mensagem.startswith(f"[{e.regra}] ") for e in erros)


def test_mensagens_em_portugues_com_codigo(dados_mini):
    erros = validar_alteracoes(dados_mini, troca(dados_mini, "Pr_15", titulo_en="Other"))
    e = next(e for e in erros if e.regra == "campo-bloqueado")
    assert isinstance(e, Erro) and e.codigo == "Pr_15" and "Pr_15" in e.mensagem


def test_titulo_valido_passa(dados_mini):
    assert validar_alteracoes(dados_mini, troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos")) == []


def test_novo_codigo_valido_passa(dados_mini):
    novo = adiciona(dados_mini, Termo("Pr_15_31_04_04", "Tijolos novos", "New bricks", 5, "secclass", ""))
    assert validar_alteracoes(dados_mini, novo) == []


def com_pc(d):
    """Uma tabela PC com a cadeia de pais até PC_20_65_72_18 (como no Uniclass 2026-10)."""
    d = nova_tabela(d, "PC")
    for codigo in ("PC_20", "PC_20_65", "PC_20_65_72", "PC_20_65_72_18"):
        d = adiciona(d, Termo(codigo, f"Propriedade {codigo}", f"Property {codigo}", len(codigo.split("_")),
                              "uniclass", ""))
    return d


def test_codigo_com_5_grupos_passa(dados_mini):
    # o Uniclass 2026-10 tem 37 códigos PC com 5 grupos de dois dígitos (p. ex. PC_20_65_72_18_26)
    base = com_pc(dados_mini)
    novo = adiciona(base, Termo("PC_20_65_72_18_26", "Propriedade", "Property", 6, "uniclass", ""))
    assert validar_alteracoes(base, novo) == []


def test_codigo_com_6_grupos_falha(dados_mini):
    base = adiciona(com_pc(dados_mini), Termo("PC_20_65_72_18_26", "Propriedade", "Property", 6, "uniclass", ""))
    novo = adiciona(base, Termo("PC_20_65_72_18_26_01", "Propriedade", "Property", 7, "uniclass", ""))
    [erro] = [e for e in validar_alteracoes(base, novo) if e.regra == "codigo-formato"]
    assert erro.codigo == "PC_20_65_72_18_26_01"
    assert "PC_NN com 1 a 5 grupos de dois dígitos" in erro.mensagem


def test_titulos_antigos_com_espacos_nao_contam(dados_mini):
    # Pr_15_31_04_03 tem um espaço final na v2.0 e não foi tocado
    assert dados_mini.termo("Pr_15_31_04_03").titulo_pt.endswith(" ")
    novo = troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos")
    assert "espacos" not in regras(validar_alteracoes(dados_mini, novo))


def test_estrutural_permite_ingles_e_tabela_nova(dados_mini):
    novo = nova_tabela(troca(dados_mini, "Pr_15", titulo_en="Other"), "RK")
    assert validar_alteracoes(dados_mini, novo, estrutural=True) == []
    assert validar_alteracoes(dados_mini, dados_mini, estrutural=True) == []


def test_estrutural_nao_dispensa_integridade(dados_mini):
    novo = adiciona(dados_mini, Termo("Pr_15_99_01", "Novo", "New", 4, "uniclass", ""))
    assert "pai-inexistente" in regras(validar_alteracoes(dados_mini, novo, estrutural=True))


def test_sem_alteracao_so_se_nada_mudou(dados_mini):
    assert "sem-alteracao" in regras(validar_alteracoes(dados_mini, copia(dados_mini)))
    assert "sem-alteracao" not in regras(
        validar_alteracoes(dados_mini, troca(dados_mini, "Pr_15", titulo_pt="Outro")))


def test_caminhos():
    assert validar_caminhos(["tabelas/Pr.csv"], False) == []
    erros = validar_caminhos(["scripts/x.py", "tabelas/tabelas.yml", "tabelas/Pr.csv"], False)
    assert [e.regra for e in erros] == ["ficheiro-nao-permitido"] * 2
    assert validar_caminhos(["scripts/x.py"], True) == []


@pytest.mark.parametrize("titulo,esperado", [
    ("Tijolos", []),
    ("", ["titulo-vazio"]),
    ("   ", ["titulo-vazio"]),
    (" Tijolos", ["espacos"]),
    ("Tijolos ", ["espacos"]),
    ("Tijolos  cerâmicos", ["espacos"]),
    ("Tijolos\ncerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\tcerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u00a0cerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u200bcerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u2028cerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u2029cerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u202fcerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u2007cerâmicos", ["caracteres-invalidos"]),
    ("Tijolos\u3000cerâmicos", ["caracteres-invalidos"]),
    ("A aguardar tradução", ["placeholder"]),
])
def test_problemas_titulo(titulo, esperado):
    assert problemas_titulo(titulo) == esperado


# ---- integridade --------------------------------------------------------

def test_integridade_mini_ok(dados_mini):
    assert validar_integridade(dados_mini) == []


def _desordenar(d):
    d.tabelas["Pr"].reverse()


def _duplicar(d):
    d.tabelas["Pr"].append(d.tabelas["Pr"][-1])
    d.tabelas["Pr"].sort(key=lambda t: t.codigo)


def _nivel(d):
    d.tabelas["Pr"][0] = Termo("Pr_15", "a", "b", 3, "uniclass", "")


def _prefixo(d):
    d.tabelas["Pr"].append(Termo("Zz_20", "a", "b", 2, "uniclass", ""))


def _origem(d):
    d.tabelas["Pr"][0] = Termo("Pr_15", "a", "b", 2, "outra", "")


def _sem_yml(d):
    d.metadados = [m for m in d.metadados if m.prefixo != "Pr"]


@pytest.mark.parametrize("regra,muda", [
    ("ordenacao", _desordenar), ("duplicado", _duplicar), ("nivel", _nivel),
    ("prefixo", _prefixo), ("origem", _origem), ("metadados", _sem_yml),
])
def test_integridade_falha(dados_mini, regra, muda):
    d = copia(dados_mini)
    muda(d)
    assert regra in regras(validar_integridade(d))


def test_integridade_pai_inexistente(dados_mini):
    d = remove(dados_mini, "Pr_15_31_04")
    erros = validar_integridade(d)
    assert "pai-inexistente" in regras(erros)


# ---- ficheiros brutos ---------------------------------------------------

@pytest.fixture
def ficheiros(dados_mini):
    return {k: v for k, v in ficheiros_de_dados(dados_mini).items() if k.startswith("tabelas/")}


def test_ficheiros_ok(ficheiros):
    assert validar_ficheiros(ficheiros) == []


def test_ficheiros_yml_invalido(ficheiros):
    ficheiros["tabelas/tabelas.yml"] = "a: [b"
    assert regras(validar_ficheiros(ficheiros)) == {"metadados"}
    ficheiros["tabelas/tabelas.yml"] = "- prefixo: Pr\n"
    assert "metadados" in regras(validar_ficheiros(ficheiros))
    del ficheiros["tabelas/tabelas.yml"]
    assert "metadados" in regras(validar_ficheiros(ficheiros))


def test_ficheiros_csv_em_falta_ou_a_mais(ficheiros):
    del ficheiros["tabelas/Pr.csv"]
    assert "metadados" in regras(validar_ficheiros(ficheiros))
    ficheiros["tabelas/Xx.csv"] = ",".join(CABECALHO) + "\n"
    erros = validar_ficheiros(ficheiros)
    assert any(e.regra == "metadados" and "Xx" in e.mensagem for e in erros)


def test_ficheiros_cabecalho(ficheiros):
    ficheiros["tabelas/Pr.csv"] = "codigo,titulo\nPr_15,x\n"
    assert "cabecalho" in regras(validar_ficheiros(ficheiros))
    ficheiros["tabelas/Pr.csv"] = ""
    assert "cabecalho" in regras(validar_ficheiros(ficheiros))


@pytest.mark.parametrize("corpo", [
    "Pr_15,a,b,2,uniclass\n",
    "Pr_15,a,b,dois,uniclass,\n",
    "Pr_15,a,b,2,uniclass,,extra\n",
    "Pr_15,\"a,b,2,uniclass,\n",
    "\n",
])
def test_ficheiros_linha_invalida(ficheiros, corpo):
    ficheiros["tabelas/Pr.csv"] = ",".join(CABECALHO) + "\n" + corpo
    erros = validar_ficheiros(ficheiros)
    assert regras(erros) == {"csv-invalido"}
    assert "Pr.csv" in erros[0].mensagem and "linha" in erros[0].mensagem


def test_ficheiros_nao_utf8(ficheiros):
    # um CSV gravado pelo Excel em Windows-1252 chega em bytes (`RepoGit.ler_ficheiros`)
    ficheiros["tabelas/Pr.csv"] = ficheiros["tabelas/Pr.csv"].encode("cp1252")
    erros = validar_ficheiros(ficheiros)
    assert [(e.regra, e.codigo) for e in erros] == [("csv-invalido", None)]
    assert "tabelas/Pr.csv" in erros[0].mensagem and "UTF-8" in erros[0].mensagem

    ficheiros["tabelas/tabelas.yml"] = ficheiros["tabelas/tabelas.yml"].encode("cp1252")
    ficheiros["tabelas/introducao.md"] = "Introdução".encode("cp1252")
    erros = validar_ficheiros(ficheiros)
    # cada ficheiro é apontado uma vez, sem erros em cascata (p. ex. «não tem entrada em tabelas.yml»)
    assert sorted((e.regra, e.mensagem.split()[1]) for e in erros) == [
        ("codificacao", "tabelas/introducao.md"), ("csv-invalido", "tabelas/Pr.csv"),
        ("metadados", "tabelas/tabelas.yml")]
    assert all("não está codificado em UTF-8" in e.mensagem for e in erros)


def test_ficheiros_nunca_levanta(ficheiros):
    ficheiros["tabelas/tabelas.yml"] = "- 1\n- 2\n"
    assert validar_ficheiros(ficheiros)
    ficheiros["tabelas/tabelas.yml"] = yaml.safe_dump([{"prefixo": "Pr", "ordem": "x"}])
    assert validar_ficheiros(ficheiros)
    assert validar_ficheiros({})


# ---- CLI ----------------------------------------------------------------

def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def _escrever(repo, dados):
    for rel, texto in ficheiros_de_dados(dados).items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(texto.encode("utf-8"))


def test_cli(dados_mini, tmp_path):
    from secclass.validar import main

    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _escrever(repo, dados_mini)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "sug")
    _escrever(repo, troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos"))
    _git(repo, "commit", "-am", "ok")
    args = ["--repo", str(repo), "--base", "main", "--head", "sug"]
    assert main(args) == 0
    _git(repo, "checkout", "-b", "mau", "main")
    _escrever(repo, troca(dados_mini, "Pr_15", titulo_en="Other"))
    _git(repo, "commit", "-am", "mau")
    assert main(["--repo", str(repo), "--base", "main", "--head", "mau"]) == 1
    assert main(["--repo", str(repo), "--base", "main", "--head", "mau", "--estrutural"]) == 0


def test_cli_csv_nao_utf8_falha_com_mensagem(dados_mini, tmp_path, capsys):
    from secclass.validar import main

    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _escrever(repo, dados_mini)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "excel")
    csv_pr = ficheiros_de_dados(troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos"))["tabelas/Pr.csv"]
    (repo / "tabelas" / "Pr.csv").write_bytes(csv_pr.encode("cp1252"))  # 0xE2 em «cerâmicos»
    _git(repo, "commit", "-am", "gravado pelo Excel")

    for extra in ([], ["--estrutural"]):
        capsys.readouterr()
        assert main(["--repo", str(repo), "--base", "main", "--head", "excel", *extra]) == 1
        saida = capsys.readouterr().out.splitlines()
        assert [l for l in saida if l.startswith("[csv-invalido] ")] == saida
        [linha] = saida
        assert "tabelas/Pr.csv" in linha and "UTF-8" in linha


# ---- CLI: estado `validar` publicado no commit da PR (validar.yml) -----------------------

LIGACAO = "https://github.com/dono/tabelas/actions/runs/99"
NAO_TERMINOU = "A validação não terminou"


def _sha(repo, ref):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", ref], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo_cli(dados_mini, tmp_path):
    """Repositório com `main`, um ramo válido `sug` e um inválido `mau` (título inglês alterado)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _escrever(repo, dados_mini)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "sug")
    _escrever(repo, troca(dados_mini, "Pr_15", titulo_pt="Produtos cerâmicos"))
    _git(repo, "commit", "-am", "ok")
    _git(repo, "checkout", "-b", "mau", "main")
    _escrever(repo, troca(dados_mini, "Pr_15", titulo_en="Other"))
    _git(repo, "commit", "-am", "mau")
    return repo


@pytest.fixture
def estados(monkeypatch):
    """`GitHub` substituído por um gravador (regista também a criação do cliente); o ambiente do `validar.yml`."""
    import secclass.github_api as github_api

    feitos: list[tuple] = []

    class Gravador:
        def __init__(self, token, repo):
            feitos.append(("cliente", token, repo))

        def estado_commit(self, sha, estado, descricao, url=None):
            feitos.append((sha, estado, descricao, url))

    monkeypatch.setattr(github_api, "GitHub", Gravador)
    for nome, valor in {"GITHUB_TOKEN": "tok", "GITHUB_REPOSITORY": "dono/tabelas",
                        "GITHUB_SERVER_URL": "https://github.com", "GITHUB_RUN_ID": "99"}.items():
        monkeypatch.setenv(nome, valor)
    return feitos


def publicar(monkeypatch, repo, head, *extra, base="main", sha_pr=None):
    """Corre o CLI como o `validar.yml`; `SHA_PR` é, por omissão, o commit de `head`."""
    from secclass.validar import main

    monkeypatch.setenv("SHA_PR", sha_pr or _sha(repo, head))
    return main(["--repo", str(repo), "--base", base, "--head", head, *extra, "--publicar-estado"])


def test_cli_publica_estado_sucesso(repo_cli, estados, monkeypatch):
    sha = _sha(repo_cli, "sug")
    assert publicar(monkeypatch, repo_cli, "sug") == 0
    assert estados[0] == ("cliente", "tok", "dono/tabelas")
    assert [e[:2] for e in estados[1:]] == [(sha, "pending"), (sha, "success")]
    assert estados[2] == (sha, "success", "Validação concluída sem erros.", LIGACAO)
    assert estados[1][3] == LIGACAO and estados[1][2]


def test_cli_publica_estado_falha_com_a_primeira_regra(repo_cli, estados, monkeypatch, capsys):
    """O estado leva o primeiro erro (com a regra); todos os erros ficam no registo da execução. A saída é 0:
    o resultado é o estado publicado, e a execução (no contexto de `main`) não marca `main` a vermelho."""
    sha = _sha(repo_cli, "mau")
    assert publicar(monkeypatch, repo_cli, "mau") == 0
    linhas = capsys.readouterr().out.splitlines()
    assert linhas and linhas[0].startswith("[campo-bloqueado] ")
    assert [e[:2] for e in estados[1:]] == [(sha, "pending"), (sha, "failure")]
    assert estados[2] == (sha, "failure", linhas[0], LIGACAO)


def test_cli_publica_estrutural(repo_cli, estados, monkeypatch):
    assert publicar(monkeypatch, repo_cli, "mau", "--estrutural") == 0
    assert estados[-1][:2] == (_sha(repo_cli, "mau"), "success")


def test_cli_publica_falha_se_a_validacao_rebentar(repo_cli, estados, monkeypatch, capsys):
    sha = _sha(repo_cli, "sug")
    assert publicar(monkeypatch, repo_cli, "sug", base="nao-existe") == 1
    assert [e[:2] for e in estados[1:]] == [(sha, "pending"), (sha, "failure")]
    assert estados[2][2].startswith(NAO_TERMINOU) and estados[2][3] == LIGACAO
    assert "nao-existe" in capsys.readouterr().err  # o traceback fica no registo


def test_cli_nao_publica_se_a_cabeca_nao_for_o_commit_da_pr(repo_cli, estados, monkeypatch, capsys):
    """A cópia da PR já tem outro commit (houve um push depois do evento): o veredicto seria de outro commit,
    por isso não se publica nada (nem `pending`); a execução do commit novo publica o seu."""
    antigo = _sha(repo_cli, "mau")
    assert publicar(monkeypatch, repo_cli, "sug", sha_pr=antigo) == 0
    assert estados == []
    saida = capsys.readouterr().out
    assert antigo in saida and _sha(repo_cli, "sug") in saida


@pytest.mark.parametrize("ramo", ["sugestao/issue-12", "revisao/lote-001", "versao/v2.1"])
def test_cli_nao_publica_em_commits_dos_ramos_do_bot(repo_cli, estados, monkeypatch, capsys, ramo):
    """Um estado é do commit, não da PR: uma PR de fora com a ponta de um ramo do bot não pode substituir o estado
    `validar` que o bot pôs nesse commit. Fica sem estado (bloqueada)."""
    sha = _sha(repo_cli, "mau")
    _git(repo_cli, "update-ref", f"refs/remotes/origin/{ramo}", sha)
    assert publicar(monkeypatch, repo_cli, "mau") == 0
    assert estados == []
    assert f"origin/{ramo}" in capsys.readouterr().out


def test_cli_publica_se_o_ramo_so_parecer_do_bot(repo_cli, estados, monkeypatch):
    sha = _sha(repo_cli, "sug")
    _git(repo_cli, "update-ref", "refs/remotes/origin/sugestaoX/y", sha)
    _git(repo_cli, "update-ref", "refs/remotes/origin/feature/sugestao/z", sha)
    _git(repo_cli, "update-ref", "refs/heads/sugestao/local", sha)
    assert publicar(monkeypatch, repo_cli, "sug") == 0
    assert [e[:2] for e in estados[1:]] == [(sha, "pending"), (sha, "success")]


def test_cli_sem_publicar_nao_usa_o_github(repo_cli, estados):
    from secclass.validar import main

    assert main(["--repo", str(repo_cli), "--base", "main", "--head", "mau"]) == 1
    assert estados == []


@pytest.mark.parametrize("falta", ["GITHUB_TOKEN", "GITHUB_REPOSITORY", "SHA_PR"])
def test_cli_publicar_sem_ambiente_recusa(repo_cli, estados, monkeypatch, capsys, falta):
    from secclass.validar import main

    monkeypatch.setenv("SHA_PR", _sha(repo_cli, "sug"))
    monkeypatch.delenv(falta)
    with pytest.raises(SystemExit) as e:
        main(["--repo", str(repo_cli), "--base", "main", "--head", "sug", "--publicar-estado"])
    assert e.value.code == 2 and falta in capsys.readouterr().err
    assert estados == []


def test_cli_publica_sem_ligacao_fora_do_actions(repo_cli, estados, monkeypatch):
    monkeypatch.delenv("GITHUB_RUN_ID")
    assert publicar(monkeypatch, repo_cli, "sug") == 0
    assert [e[3] for e in estados[1:]] == [None, None]


@pytest.mark.dados_reais
def test_v2_real_integro(fontes):
    from secclass.importar_v2 import importar_v2

    assert validar_integridade(importar_v2(fontes / "Tabelas.SECClasS.V2.0.xlsx")) == []


def test_pai_inexistente_indica_o_lote_do_pai(dados_mini):
    """§6.11: com os lotes da revisão, a mensagem diz em que lote está o código-pai em falta."""
    novo = adiciona(dados_mini, Termo("Pr_15_99_01", "Novo", "New", 4, "uniclass", ""))

    def mensagem(**k):
        [e] = [e for e in validar_alteracoes(dados_mini, novo, **k) if e.regra == "pai-inexistente"]
        return e.mensagem

    assert mensagem(lotes={"Pr_15_99": 7, "Pr_20": 3}) == \
        "[pai-inexistente] O código Pr_15_99_01 não tem o código-pai Pr_15_99 (o código-pai está no lote 007)."
    sem = "[pai-inexistente] O código Pr_15_99_01 não tem o código-pai Pr_15_99."
    assert mensagem() == mensagem(lotes=None) == mensagem(lotes={}) == mensagem(lotes={"Pr_20": 3}) == sem
    assert [e.mensagem for e in validar_integridade(novo, {"Pr_15_99": 12})
            if e.regra == "pai-inexistente"] == [sem[:-1] + " (o código-pai está no lote 012)."]
