"""Validação de sugestões e integridade dos dados do SECClasS."""
from __future__ import annotations

import argparse
import csv
import io
import os
import re
import sys
import traceback
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, fields

import yaml

from secclass.dados import CABECALHO, Dados, Tabela, Termo, pai, prefixo_de, segmentos

PLACEHOLDER = "A aguardar tradução"
ORIGENS = ("uniclass", "secclass")
_CAMINHO_PERMITIDO = re.compile(r"^tabelas/[A-Za-z0-9]+\.csv$")
_CAMPOS_BLOQUEADOS = ("titulo_en", "nivel", "origem", "adicionado")


@dataclass(frozen=True)
class Erro:
    regra: str
    codigo: str | None
    mensagem: str

    def __post_init__(self) -> None:
        # a mensagem inclui sempre o id da regra (é publicada sozinha nos comentários)
        prefixo = f"[{self.regra}] "
        if not self.mensagem.startswith(prefixo):
            object.__setattr__(self, "mensagem", prefixo + self.mensagem)


# ---- títulos ------------------------------------------------------------

def _invalido(c: str) -> bool:
    cat = unicodedata.category(c)
    return cat in ("Cc", "Cf", "Zl", "Zp") or (cat == "Zs" and c != " ")


def problemas_titulo(t: str) -> list[str]:
    """Ids das regras de título violadas por `t`."""
    if not t.strip():
        return ["titulo-vazio"]
    problemas = []
    if t != t.strip() or "  " in t:
        problemas.append("espacos")
    if any(_invalido(c) for c in t):
        problemas.append("caracteres-invalidos")
    if t.strip().casefold() == PLACEHOLDER.casefold():
        problemas.append("placeholder")
    return problemas


_MSG_TITULO = {
    "titulo-vazio": "o título está vazio",
    "espacos": "o título tem espaços no início, no fim ou duplicados",
    "caracteres-invalidos": "o título tem caracteres inválidos (quebras de linha, tabulações ou espaços não separáveis)",
    "placeholder": f"o título é o texto provisório «{PLACEHOLDER}»",
}


# ---- ficheiros brutos ---------------------------------------------------

def _nao_utf8(regra: str, caminho: str) -> Erro:
    return Erro(regra, None, f"{caminho} não está codificado em UTF-8 (por exemplo, foi gravado pelo Excel "
                             "noutra codificação); grave-o em UTF-8, sem BOM.")


def validar_ficheiros(ficheiros: dict[str, str | bytes]) -> list[Erro]:
    """Integridade dos ficheiros de `tabelas/`; nunca levanta exceções.

    Um ficheiro que não esteja em UTF-8 chega em `bytes` (`RepoGit.ler_ficheiros`) e é apontado uma vez.
    """
    erros: list[Erro] = []
    yml = ficheiros.get("tabelas/tabelas.yml")
    prefixos: list[str] = []
    cruzar = True  # comparar as tabelas de tabelas.yml com os CSV
    if yml is None:
        erros.append(Erro("metadados", None, "Falta o ficheiro tabelas/tabelas.yml."))
    elif isinstance(yml, bytes):
        erros.append(_nao_utf8("metadados", "tabelas/tabelas.yml"))
        cruzar = False  # sem metadados legíveis, a comparação só daria erros em cascata
    else:
        try:
            lista = yaml.safe_load(yml) or []
        except yaml.YAMLError as e:
            erros.append(Erro("metadados", None, f"O ficheiro tabelas/tabelas.yml não é YAML válido: {e}"))
            lista = None
        if lista is not None:
            if not isinstance(lista, list):
                erros.append(Erro("metadados", None, "tabelas/tabelas.yml deve ser uma lista de tabelas."))
            else:
                chaves = {f.name for f in fields(Tabela)}
                for i, m in enumerate(lista, 1):
                    if not isinstance(m, dict) or set(m) != chaves:
                        erros.append(Erro("metadados", None,
                                          f"A entrada {i} de tabelas/tabelas.yml deve ter exatamente os campos: "
                                          f"{', '.join(sorted(chaves))}."))
                        continue
                    if not all(isinstance(m[c], str) for c in chaves - {"ordem"}) or \
                            not isinstance(m["ordem"], int) or isinstance(m["ordem"], bool):
                        erros.append(Erro("metadados", None,
                                          f"A entrada {i} de tabelas/tabelas.yml tem valores de tipo inválido."))
                        continue
                    if m["prefixo"] in prefixos:
                        erros.append(Erro("metadados", None,
                                          f"A tabela {m['prefixo']} está repetida em tabelas/tabelas.yml."))
                        continue
                    prefixos.append(m["prefixo"])
    csvs = {k[len("tabelas/"):-len(".csv")] for k in ficheiros
            if k.startswith("tabelas/") and k.endswith(".csv") and "/" not in k[len("tabelas/"):]}
    if cruzar:
        for p in prefixos:
            if p not in csvs:
                erros.append(Erro("metadados", None, f"A tabela {p} consta de tabelas.yml mas falta tabelas/{p}.csv."))
        for p in sorted(csvs - set(prefixos)):
            erros.append(Erro("metadados", None, f"O ficheiro tabelas/{p}.csv não tem entrada em tabelas.yml."))
    for p in sorted(csvs):
        erros.extend(_validar_csv(p, ficheiros[f"tabelas/{p}.csv"]))
    vistos = {"tabelas/tabelas.yml"} | {f"tabelas/{p}.csv" for p in csvs}
    for k in sorted(set(ficheiros) - vistos):
        if isinstance(ficheiros[k], bytes):
            erros.append(_nao_utf8("codificacao", k))
    return erros


def _validar_csv(prefixo: str, texto: str | bytes) -> list[Erro]:
    nome = f"tabelas/{prefixo}.csv"
    if isinstance(texto, bytes):
        return [_nao_utf8("csv-invalido", nome)]
    leitor = csv.reader(io.StringIO(texto, newline=""))
    try:
        cabecalho = next(leitor, None)
        if cabecalho != CABECALHO:
            return [Erro("cabecalho", None,
                         f"O cabeçalho de {nome} deve ser exatamente: {','.join(CABECALHO)}.")]
        erros: list[Erro] = []
        for linha in leitor:
            n = leitor.line_num
            if len(linha) != len(CABECALHO):
                erros.append(Erro("csv-invalido", linha[0] if linha else None,
                                  f"{nome}, linha {n}: esperadas {len(CABECALHO)} colunas, encontradas {len(linha)}."))
                continue
            try:
                int(linha[3])
            except ValueError:
                erros.append(Erro("csv-invalido", linha[0],
                                  f"{nome}, linha {n}: o nível «{linha[3]}» não é um número inteiro."))
        return erros
    except csv.Error as e:
        return [Erro("csv-invalido", None, f"{nome}, linha {leitor.line_num}: CSV inválido ({e}).")]


# ---- integridade --------------------------------------------------------

def validar_integridade(d: Dados, lotes: Mapping[str, int] | None = None) -> list[Erro]:
    """Integridade de `d`. `lotes` (código → número do lote da revisão, §6.11): a mensagem de um código-pai em falta
    diz em que lote ele está."""
    erros: list[Erro] = []
    prefixos_yml = {m.prefixo for m in d.metadados}
    for p in sorted(set(d.tabelas) - prefixos_yml):
        erros.append(Erro("metadados", None, f"A tabela {p} tem dados mas não consta de tabelas.yml."))
    for p in sorted(prefixos_yml - set(d.tabelas)):
        erros.append(Erro("metadados", None, f"A tabela {p} consta de tabelas.yml mas não tem dados."))
    vistos: set[str] = set()
    for prefixo, termos in d.tabelas.items():
        codigos_tabela = {t.codigo for t in termos}
        anterior = None
        for t in termos:
            c = t.codigo
            if anterior is not None and c < anterior:
                erros.append(Erro("ordenacao", c, f"O código {c} está fora de ordem na tabela {prefixo} (depois de {anterior})."))
            anterior = c
            if c in vistos:
                erros.append(Erro("duplicado", c, f"O código {c} aparece mais do que uma vez."))
            vistos.add(c)
            if prefixo_de(c) != prefixo:
                erros.append(Erro("prefixo", c, f"O código {c} não pertence à tabela {prefixo}: o prefixo deve ser {prefixo}."))
            if t.nivel != segmentos(c):
                erros.append(Erro("nivel", c, f"O nível de {c} é {t.nivel}, mas o código tem {segmentos(c)} segmentos."))
            p = pai(c)
            if p is not None and p not in codigos_tabela:
                onde = f" (o código-pai está no lote {lotes[p]:03d})" if lotes and p in lotes else ""
                erros.append(Erro("pai-inexistente", c, f"O código {c} não tem o código-pai {p}{onde}."))
            if t.origem not in ORIGENS:
                erros.append(Erro("origem", c, f"A origem «{t.origem}» de {c} é inválida (deve ser uniclass ou secclass)."))
    return erros


# ---- alterações ---------------------------------------------------------

def _indice(d: Dados) -> dict[str, tuple[str, Termo]]:
    return {t.codigo: (p, t) for p, termos in d.tabelas.items() for t in termos}


def _erros_titulo(codigo: str, titulo: str, lingua: str) -> list[Erro]:
    saida = []
    for r in problemas_titulo(titulo):
        if lingua == "EN" and r == "titulo-vazio":
            saida.append(Erro("titulo-en-vazio", codigo, f"O título em inglês de {codigo} está vazio."))
        else:
            saida.append(Erro(r, codigo, f"{codigo}: {_MSG_TITULO[r]} (título {lingua})."))
    return saida


def validar_alteracoes(base: Dados, novo: Dados, estrutural: bool = False,
                       lotes: Mapping[str, int] | None = None) -> list[Erro]:
    erros = validar_integridade(novo, lotes)
    if estrutural:
        return erros
    ib, inv = _indice(base), _indice(novo)
    diferencas = 0
    for p in sorted(set(novo.tabelas) - set(base.tabelas)):
        erros.append(Erro("tabela-nova", None, f"A tabela {p} é nova; só um administrador pode criar tabelas."))
        diferencas += 1
    for p in sorted(set(base.tabelas) - set(novo.tabelas)):
        erros.append(Erro("remocao", None, f"A tabela {p} foi removida."))
        diferencas += 1
    for m in novo.metadados:
        antigo = base.metadado(m.prefixo)
        if antigo is not None and antigo != m:
            erros.append(Erro("campo-bloqueado", None, f"Os metadados da tabela {m.prefixo} não podem ser alterados."))
            diferencas += 1
    for c in sorted(set(ib) - set(inv)):
        erros.append(Erro("remocao", c, f"O código {c} foi removido; as remoções não são permitidas."))
        diferencas += 1
    for c, (p, t) in inv.items():
        if c not in ib:
            diferencas += 1
            _novo_codigo(erros, c, p, t)
            continue
        pb, tb = ib[c]
        if pb != p:
            erros.append(Erro("codigo-existente", c, f"O código {c} já existe na tabela {pb}."))
            diferencas += 1
            continue
        if tb == t:
            continue
        diferencas += 1
        for campo in _CAMPOS_BLOQUEADOS:
            if getattr(tb, campo) != getattr(t, campo):
                erros.append(Erro("campo-bloqueado", c, f"O campo {campo} de {c} não pode ser alterado numa sugestão."))
        if tb.titulo_pt != t.titulo_pt:
            erros.extend(_erros_titulo(c, t.titulo_pt, "PT"))
    if diferencas == 0:
        erros.append(Erro("sem-alteracao", None, "A sugestão não altera nenhum termo."))
    return erros


def _novo_codigo(erros: list[Erro], c: str, tabela: str, t: Termo) -> None:
    if not re.fullmatch(rf"{re.escape(tabela)}(_[0-9]{{2}}){{1,5}}", c):
        erros.append(Erro("codigo-formato", c, f"O código {c} tem formato inválido; deve ser {tabela}_NN com 1 a 5 grupos de dois dígitos."))
    if t.adicionado != "":
        erros.append(Erro("adicionado-preenchido", c, f"O campo «adicionado» de {c} deve estar vazio; é preenchido na publicação."))
    erros.extend(_erros_titulo(c, t.titulo_pt, "PT"))
    erros.extend(_erros_titulo(c, t.titulo_en, "EN"))


# ---- caminhos -----------------------------------------------------------

def validar_caminhos(caminhos: list[str], estrutural: bool) -> list[Erro]:
    if estrutural:
        return []
    return [Erro("ficheiro-nao-permitido", None,
                 f"O ficheiro {c} não pode ser alterado numa sugestão; só são permitidos ficheiros tabelas/<prefixo>.csv.")
            for c in caminhos if not _CAMINHO_PERMITIDO.match(c)]


# ---- CLI ----------------------------------------------------------------

_SEM_ERROS = "Validação concluída sem erros."
_A_VALIDAR = "A validar a sugestão…"
_NAO_TERMINOU = "A validação não terminou por um erro interno; veja os detalhes da execução."
_AMBIENTE_ESTADO = ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "SHA_PR")


def _imprimir(erros: list[Erro]) -> int:
    for e in erros:
        print(e.mensagem)
    return 1 if erros else 0


def _validar_repo(a: argparse.Namespace) -> list[Erro]:
    from secclass.git_ops import RepoGit  # importação tardia: só existe a partir da Tarefa 9

    repo = RepoGit(a.repo)
    mb = repo.merge_base(a.base, a.head)
    erros = validar_caminhos(repo.ficheiros_alterados(mb, a.head), a.estrutural)
    erros_ficheiros = validar_ficheiros(repo.ler_ficheiros(a.head))
    erros += erros_ficheiros
    if not erros_ficheiros:
        erros += validar_alteracoes(repo.ler_dados(mb), repo.ler_dados(a.head), a.estrutural)
    return erros


def _ligacao_execucao() -> str | None:
    """A página desta execução do GitHub Actions (com todos os erros), para a ligação «Details» do estado."""
    servidor, repo, execucao = (os.environ.get(v) for v in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY",
                                                             "GITHUB_RUN_ID"))
    return f"{servidor}/{repo}/actions/runs/{execucao}" if servidor and repo and execucao else None


def _pode_publicar(a: argparse.Namespace, sha: str) -> bool:
    """Só se publica o estado de `sha` se o veredicto for mesmo desse commit e o commit não for de um ramo do bot.

    - A cópia da PR (`--head`) tem de ser o commit `sha`: depois do evento pode ter havido outro push, e então
      o veredicto seria de outro commit (a execução do commit novo publica o seu).
    - Um estado é do commit, não da PR: se `sha` for a ponta de um ramo do bot, o estado `validar` é o do bot, e
      uma PR de fora com esse commit não o pode substituir (fica sem estado, bloqueada).
    """
    from secclass.git_ops import RAMOS_DO_BOT, RepoGit

    repo = RepoGit(a.repo)
    cabeca = repo.sha(a.head)
    if cabeca != sha:
        print(f"A cópia da pull request está no commit {cabeca}, não no {sha} deste evento (houve outro push): "
              "o estado não é publicado aqui; a execução do commit mais recente publica o seu.")
        return False
    ramos = repo.ramos_em(sha, RAMOS_DO_BOT)
    if ramos:
        print(f"O commit {sha} é a ponta de um ramo do bot ({', '.join(ramos)}): o estado `validar` desse commit é "
              "posto pelo bot e não é substituído aqui.")
        return False
    return True


def _validar_e_publicar(a: argparse.Namespace) -> int:
    """`--publicar-estado` (validar.yml): o resultado é o estado `validar` do commit `SHA_PR` da PR.

    Primeiro `_pode_publicar` (sem chamar a API): se não puder, não publica nada e a saída é 0. Depois `pending`;
    no fim `success`, ou `failure` com o primeiro erro (todos ficam no registo). Se a validação rebentar, `failure`
    a dizer que não terminou, e a saída é 1. Com o estado publicado, a saída é 0 mesmo com erros: a execução corre
    no contexto de `main` e uma falha aí marcaria `main` a vermelho.
    """
    sha = os.environ["SHA_PR"].strip().lower()
    if not _pode_publicar(a, sha):
        return 0

    from secclass.github_api import GitHub

    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"])
    url = _ligacao_execucao()
    gh.estado_commit(sha, "pending", _A_VALIDAR, url=url)
    try:
        erros = _validar_repo(a)
    except Exception:
        traceback.print_exc()
        gh.estado_commit(sha, "failure", _NAO_TERMINOU, url=url)
        return 1
    if _imprimir(erros):
        gh.estado_commit(sha, "failure", erros[0].mensagem, url=url)
    else:
        print(_SEM_ERROS)
        gh.estado_commit(sha, "success", _SEM_ERROS, url=url)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="secclass.validar", description="Valida uma sugestão contra a base.")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--estrutural", action="store_true")
    ap.add_argument("--publicar-estado", action="store_true",
                    help="publica o resultado como estado `validar` do commit SHA_PR "
                         "(precisa de GITHUB_TOKEN, GITHUB_REPOSITORY e SHA_PR no ambiente)")
    a = ap.parse_args(argv)

    if a.publicar_estado:
        faltam = [v for v in _AMBIENTE_ESTADO if not os.environ.get(v)]
        if faltam:
            ap.error(f"--publicar-estado precisa das variáveis de ambiente {', '.join(faltam)}.")
        return _validar_e_publicar(a)
    codigo = _imprimir(_validar_repo(a))
    if codigo == 0:
        print(_SEM_ERROS)
    return codigo


if __name__ == "__main__":
    sys.exit(main())
