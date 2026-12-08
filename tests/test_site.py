import copy
import dataclasses
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import BOT
from test_site_js import _precisa_node

from secclass.bot import AUTOR_BOT, pr_confiavel
from secclass.dados import Termo, ficheiros_de_dados, gravar
from secclass.registo import Item, Registo, corpo_pr, registo_oculto
from secclass import site as modulo_site
from secclass.site import (TIPOS, construir, diferencas, escrever_dados, main, recolher_sugestoes,
                           reduzir_pr, termos_de, versoes)

RAIZ = Path(__file__).resolve().parent.parent
CASOS = json.loads((Path(__file__).parent / "fixtures" / "diferencas.json").read_text(encoding="utf-8"))


def _termos(linhas):
    return [Termo(c, pt, en, len(c.split("_")), origem, "") for c, pt, en, origem in linhas]


@pytest.mark.parametrize("caso", CASOS, ids=[c["nome"] for c in CASOS])
def test_diferencas_partilhadas_com_o_js(caso):
    assert [list(x) for x in diferencas(_termos(caso["a"]), _termos(caso["b"]))] == caso["esperado"]


def test_fixture_cobre_todos_os_tipos():
    usados = {x[1] for c in CASOS for x in c["esperado"]}
    assert usados == set(TIPOS)


def _git(cwd, *args, env=None):
    subprocess.run(["git", *BOT, *args], cwd=cwd, check=True, capture_output=True, text=True,
                   env={**os.environ, **(env or {})})


def _escrever_e_commitar(raiz, dados, mensagem, data=None):
    gravar(raiz, dados)
    _git(raiz, "add", "-A")
    env = {"GIT_COMMITTER_DATE": data, "GIT_AUTHOR_DATE": data} if data else None
    _git(raiz, "commit", "-m", mensagem, env=env)


@pytest.fixture
def repo_versoes(tmp_path, dados_mini):
    raiz = tmp_path / "repo"
    raiz.mkdir()
    _git(raiz, "init", "-b", "main")
    v1 = copy.deepcopy(dados_mini)
    ultima = max(v1.metadados, key=lambda m: m.ordem).prefixo
    v1.metadados = [m for m in v1.metadados if m.prefixo != ultima]
    del v1.tabelas[ultima]
    v1.tabelas = {p: [dataclasses.replace(t, titulo_en="") for t in ts] for p, ts in v1.tabelas.items()}
    _escrever_e_commitar(raiz, v1, "v1.0", data="2022-07-01T12:00:00+01:00")
    _git(raiz, "tag", "-a", "v1.0", "-m", "v1.0")
    _escrever_e_commitar(raiz, dados_mini, "v2.0", data="2023-03-02T09:00:00+00:00")
    for tag in ("v2.0", "v2.1-rc", "vteste"):
        _git(raiz, "tag", "-a", tag, "-m", tag)
    dados_mini.historico = [*dados_mini.historico, "nota"]
    _escrever_e_commitar(raiz, dados_mini, "só histórico")
    return raiz


@pytest.fixture
def repo_versoes_com_proxima(repo_versoes, dados_mini):
    d = copy.deepcopy(dados_mini)
    d.historico = [*d.historico, "nota"]
    co = d.tabelas["Co"]
    i = next(k for k, t in enumerate(co) if t.codigo == "Co_20_10")
    co[i] = dataclasses.replace(co[i], titulo_pt="Título novo")
    co.insert(i + 1, Termo("Co_20_10_50", "Novo código", "New code", 4, "secclass", ""))
    _escrever_e_commitar(repo_versoes, d, "dados novos")
    return repo_versoes


def test_versoes_ignora_etiquetas_que_nao_sao_versoes_e_sem_proxima(repo_versoes):
    vs = versoes(repo_versoes)
    assert [(v.id, v.tag, v.data) for v in vs][:1] == [("1.0", "v1.0", "2022-07-01")]
    assert [v.id for v in vs] == ["1.0", "2.0"]


def test_versoes_ordena_numericamente(repo_versoes):
    _git(repo_versoes, "tag", "-a", "v10.0", "-m", "x", "v2.0")
    _git(repo_versoes, "tag", "-a", "v2.10", "-m", "x", "v2.0")
    assert [v.id for v in versoes(repo_versoes)] == ["1.0", "2.0", "2.10", "10.0"]


def test_proxima_quando_main_muda_dados(repo_versoes_com_proxima):
    vs = versoes(repo_versoes_com_proxima)
    assert [v.id for v in vs] == ["1.0", "2.0", "proxima"]
    assert vs[-1].tag is None and vs[-1].data is None


def test_escrever_dados_formas(repo_versoes_com_proxima, tmp_path):
    escrever_dados(versoes(repo_versoes_com_proxima), tmp_path, repo="dono/nome", agora="2026-12-08T10:00:00Z")
    m = json.loads((tmp_path / "dados" / "manifesto.json").read_text(encoding="utf-8"))
    assert m["repo"] == "dono/nome" and m["atual"] == "2.0" and m["ficticio"] is True
    assert m["construido"] == "2026-12-08T10:00:00Z"
    assert [v["id"] for v in m["versoes"]] == ["1.0", "2.0", "proxima"] and m["versoes"][-1]["n"] == 2
    assert m["versoes"][0] == {"id": "1.0", "tag": "v1.0", "data": "2022-07-01", "termos": m["versoes"][0]["termos"]}
    v1 = json.loads((tmp_path / "dados" / "1.0.json").read_text(encoding="utf-8"))
    assert [t["prefixo"] for t in v1["tabelas"]] == ["Co", "SL"]          # v1.0 has no Pr
    assert set(v1["tabelas"][0]) == {"prefixo", "nome", "descricao", "ordem"}
    assert v1["termos"][0] == ["Co_20", "Complexos de serviços públicos", "", "uniclass"]
    assert m["versoes"][0]["termos"] == len(v1["termos"])
    pares = json.loads((tmp_path / "dados" / "diferencas.json").read_text(encoding="utf-8"))
    assert [(p["de"], p["para"]) for p in pares] == [("1.0", "2.0"), ("2.0", "proxima")]
    assert ["Co_20", "en_acrescentado", "", "Public service complexes"] in pares[0]["alteracoes"]
    assert (tmp_path / "dados" / "proxima.json").exists()
    csv_bytes = (tmp_path / "descarregar" / "SECClasS-2.0.csv").read_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbftabela,codigo,titulo_pt,titulo_en,nivel,origem")
    assert b"Co,Co_20,Complexos de servi\xc3\xa7os p\xc3\xbablicos," in csv_bytes
    bruto = (tmp_path / "dados" / "manifesto.json").read_text(encoding="utf-8")
    assert ": " not in bruto and ", " not in bruto


def test_ficticio_falso_sem_marca(repo_versoes, tmp_path, dados_mini):
    d = copy.deepcopy(dados_mini)
    d.introducao = d.introducao.replace("(fictício)", "")
    d.historico = [*d.historico, "outra"]
    _escrever_e_commitar(repo_versoes, d, "sem marca")
    vs = versoes(repo_versoes)
    assert [v.id for v in vs] == ["1.0", "2.0"]      # só a introdução mudou: sem diferenças de termos
    # a Próxima só existe se houver diferenças; força-a mudando um título
    d.tabelas["Co"][0] = dataclasses.replace(d.tabelas["Co"][0], titulo_pt="Outro")
    _escrever_e_commitar(repo_versoes, d, "título")
    escrever_dados(versoes(repo_versoes), tmp_path / "s", repo=None, agora="x")
    m = json.loads((tmp_path / "s" / "dados" / "manifesto.json").read_text(encoding="utf-8"))
    assert m["ficticio"] is False and m["repo"] is None


def test_sem_etiquetas_so_proxima(tmp_path, dados_mini):
    raiz = tmp_path / "repo"
    raiz.mkdir()
    _git(raiz, "init", "-b", "main")
    _escrever_e_commitar(raiz, dados_mini, "base")
    vs = versoes(raiz)
    assert [v.id for v in vs] == ["proxima"]
    escrever_dados(vs, tmp_path / "s", repo=None, agora="x")
    m = json.loads((tmp_path / "s" / "dados" / "manifesto.json").read_text(encoding="utf-8"))
    assert m["atual"] is None
    assert [v["id"] for v in m["versoes"]] == ["proxima"] and m["versoes"][0]["n"] == m["versoes"][0]["termos"]
    assert json.loads((tmp_path / "s" / "dados" / "diferencas.json").read_text(encoding="utf-8")) == []


def test_termos_de_segue_a_ordem_das_tabelas(dados_mini):
    codigos = [t.codigo for t in termos_de(dados_mini)]
    esperado = [t.codigo for m in sorted(dados_mini.metadados, key=lambda m: m.ordem)
                for t in dados_mini.tabelas[m.prefixo]]
    assert codigos == esperado


PR_COMPLETO = {
    "number": 7, "html_url": "https://github.com/o/r/pull/7", "created_at": "2026-12-01T10:00:00Z",
    "title": "x", "labels": [{"name": "a"}], "body": None,
    "user": {"login": "github-actions[bot]", "id": 1},
    "head": {"repo": {"full_name": "o/r", "id": 2}, "ref": "b"},
    "base": {"repo": {"full_name": "o/r"}},
}


class ClienteFalso:
    def __init__(self, token, repo, prs=None, erro=None):
        self.prs, self.erro = prs or [], erro

    def listar_prs(self, estado="open"):
        if self.erro:
            raise self.erro
        return self.prs


def test_reduzir_pr_guarda_so_os_campos():
    r = reduzir_pr(PR_COMPLETO)
    assert "labels" not in r and "title" not in r
    assert r["body"] is None and r["number"] == 7
    assert r["user"] == {"login": "github-actions[bot]"}
    assert r["head"] == {"repo": {"full_name": "o/r"}}
    assert reduzir_pr({"number": 1})["head"] == {"repo": {"full_name": None}}


def test_recolher_sem_token_ou_repo_nao_chama_a_api():
    def proibido(*a):
        raise AssertionError("não devia chamar a API")
    vazio = {"obtido": None, "prs": []}
    assert recolher_sugestoes(None, "o/r", cliente=proibido) == vazio
    assert recolher_sugestoes("t", None, cliente=proibido) == vazio


def test_recolher_com_erro_da_api_nao_falha(capsys):
    r = recolher_sugestoes("t", "o/r", cliente=lambda t, repo: ClienteFalso(t, repo, erro=RuntimeError("403")))
    assert r == {"obtido": None, "prs": []}
    assert "403" in capsys.readouterr().err


def test_recolher_devolve_prs_reduzidos():
    r = recolher_sugestoes("t", "o/r", cliente=lambda t, repo: ClienteFalso(t, repo, prs=[PR_COMPLETO]))
    assert r["obtido"].endswith("Z") and r["prs"] == [reduzir_pr(PR_COMPLETO)]


def test_construir_escreve_pagina_dados_e_sugestoes(repo_versoes, tmp_path):
    saida = tmp_path / "s"
    construir(repo_versoes, saida, repo="o/r", token="t",
              cliente=lambda t, repo: ClienteFalso(t, repo, prs=[PR_COMPLETO]))
    for f in ("index.html", ".nojekyll", "dados/manifesto.json", "dados/sugestoes.json"):
        assert (saida / f).exists(), f
    sug = json.loads((saida / "dados" / "sugestoes.json").read_text(encoding="utf-8"))
    assert [p["number"] for p in sug["prs"]] == [7]


def test_construir_nao_copia_ds_store(repo_versoes, tmp_path, monkeypatch):
    pagina = tmp_path / "pagina"
    shutil.copytree(modulo_site.PAGINA, pagina)
    (pagina / ".DS_Store").write_bytes(b"x")
    (pagina / "fontes" / ".DS_Store").write_bytes(b"x")
    monkeypatch.setattr(modulo_site, "PAGINA", pagina)
    saida = tmp_path / "s"
    construir(repo_versoes, saida, repo=None, token=None)
    assert (saida / "index.html").exists()
    assert list(saida.rglob(".DS_Store")) == []


def test_construir_limpa_a_saida(repo_versoes, tmp_path):
    saida = tmp_path / "s"
    (saida / "dados").mkdir(parents=True)
    (saida / ".nojekyll").write_text("")
    (saida / "dados" / "velho.json").write_text("{}")
    construir(repo_versoes, saida, repo=None, token=None)
    assert not (saida / "dados" / "velho.json").exists()
    assert (saida / "dados" / "sugestoes.json").exists()


def test_main_sem_repo_gera_sem_sugestoes(repo_versoes, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    saida = tmp_path / "s"
    assert main(["--raiz", str(repo_versoes), "--saida", str(saida)]) == 0
    m = json.loads((saida / "dados" / "manifesto.json").read_text(encoding="utf-8"))
    assert m["repo"] is None
    assert json.loads((saida / "dados" / "sugestoes.json").read_text(encoding="utf-8")) == {"obtido": None, "prs": []}
    assert "Site gerado em" in capsys.readouterr().out


def test_construir_recusa_pasta_nao_vazia_sem_nojekyll(repo_versoes, tmp_path):
    saida = tmp_path / "importante"
    saida.mkdir()
    (saida / "ficheiro.txt").write_text("não apagar")
    with pytest.raises(SystemExit, match="nojekyll"):
        construir(repo_versoes, saida, repo=None, token=None)
    assert (saida / "ficheiro.txt").exists()


def test_construir_recusa_saida_igual_ou_acima_da_raiz(repo_versoes):
    for saida in (repo_versoes, repo_versoes.parent):
        with pytest.raises(SystemExit, match="Recuso apagar"):
            construir(repo_versoes, saida, repo=None, token=None)
    assert (repo_versoes / ".git").exists()


def test_construir_aceita_pasta_vazia(repo_versoes, tmp_path):
    saida = tmp_path / "vazia"
    saida.mkdir()
    construir(repo_versoes, saida, repo=None, token=None)
    assert (saida / "index.html").exists()


def test_contrato_python_js_no_site_construido(repo_versoes_com_proxima, tmp_path):
    """O logica.js lê o site que o Python constrói e chega ao mesmo: as diferenças entre cada par de
    versões e as sugestões em espera do registo escondido na PR do bot (tests/js/contrato_site.mjs)."""
    _precisa_node()
    repo = "dono/tabelas"
    registo = Registo("comunidade", [
        Item("titulo", "Co_20_10", "Título sugerido", de="Título novo", autor="maria"),
        Item("novo", "Co_20_10_60", "Outro código", titulo_en="Other code", origem="secclass", autor="rui",
             estado="rejeitada", motivo="não", decidido_por="admin"),
    ], issue=12)
    pr = {
        "number": 31, "html_url": f"https://github.com/{repo}/pull/31", "created_at": "2026-12-01T10:00:00Z",
        "title": "Alterar título: Co_20_10", "labels": [{"name": "sugestao"}],
        "body": f"Resolve #12\n\n{corpo_pr(registo)}",
        "user": {"login": AUTOR_BOT, "id": 41898282},
        "head": {"repo": {"full_name": repo}, "ref": "sugestao/issue-12"}, "base": {"repo": {"full_name": repo}},
    }
    assert registo_oculto(registo) in pr["body"] and pr_confiavel(pr)  # a regra do Python confia nela
    saida = tmp_path / "site"
    sugestoes = construir(repo_versoes_com_proxima, saida, repo=repo, token="t", agora="2026-12-08T10:00:00Z",
                          cliente=lambda t, r: ClienteFalso(t, r, prs=[pr]))
    assert sugestoes["prs"] == [reduzir_pr(pr)]
    pares = json.loads((saida / "dados" / "diferencas.json").read_text(encoding="utf-8"))
    assert [(p["de"], p["para"]) for p in pares] == [("1.0", "2.0"), ("2.0", "proxima")]
    assert all(p["alteracoes"] for p in pares)  # pares com alterações: a comparação não é vazia
    esperado = tmp_path / "esperado.json"
    esperado.write_text(json.dumps([{
        "tipo": "titulo", "codigo": "Co_20_10", "para": "Título sugerido", "titulo_en": None, "autor": "maria",
        "numero": 31, "url": f"https://github.com/{repo}/pull/31", "lote": None, "total_lotes": None,
        "criada": "2026-12-01T10:00:00Z",
    }], ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(["node", "tests/js/contrato_site.mjs", str(saida), str(esperado)],
                       cwd=RAIZ, capture_output=True, text=True)
    assert r.returncode == 0, f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    assert "2 pares" in r.stdout
