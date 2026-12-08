"""Verificação ponta a ponta num repositório de teste do GitHub, através do `gh`.

Uso: `python -m secclass.e2e <dono/repositório> [--dry-run] [--outra-conta VARIÁVEL] [--versao 2.1]`

Corre as verificações do §9 (3, 5, 6 e 7) da especificação, e a do site (a 10), num repositório **público de teste**, montado com
`python -m secclass.montar <pasta> --ficticio` e configurado com `configurar_github.sh` e `proteger_main.sh`.
Cria issues, comenta, faz Merge de pull requests e publica uma versão: por isso recusa um repositório sem os
dados fictícios. Cada verificação imprime `OK` ou `FALHOU` com o motivo; cada espera tem um limite de 5 minutos
(10 na verificação 10, porque o GitHub Pages demora a publicar); a saída é 1 se alguma verificação falhar.

Todos os comandos `gh` passam por um só executor (`Gh`, que chama `correr_gh`); os testes substituem-no.
"""
from __future__ import annotations

import argparse
import base64
import csv
import http.client
import io
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.request
from urllib.error import URLError
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from itertools import combinations
from typing import Callable, TypeVar
from urllib.parse import quote, urlencode

from secclass.bot import (_ACEITE, _FORA, _OUTROS_FICHEIROS, _PERMISSOES_ADMIN, _ROTULOS_FORMULARIO, _SO_ADMINS,
                          _TODAS_FORA, AUTOR_BOT, MAX_LOTES_ABERTOS, ROTULO_ESTRUTURAL, ROTULO_INVALIDA,
                          ROTULO_SUGESTAO, ROTULO_VERSAO, pr_confiavel, ramo_issue, ramo_pr, ramo_versao,
                          registo_confiavel)
from secclass.dados import Dados, _csv_de_termos, _termos_de_csv, dados_de_ficheiros, pai, prefixo_de
from secclass.importar_v2 import MARCADOR
from secclass.publicar import SEM_ATRIBUICAO, _mes, numeros_versao
from secclass.publicar import _celula as _celula_md
from secclass.registo import Item, Registo
from secclass.revisao import (RAMO_ESTRUTURAL, ROTULO_REVISAO, TITULO_ESTRUTURAL, ramo_lote, tabelas_novas,
                              titulo_ingleses)

T = TypeVar("T")

# os códigos dos dados fictícios (`secclass.ficticio`) que não estão em nenhum lote da revisão
CODIGO_TITULO = "Pr_15_31"
TITULOS_TITULO = ("Produtos em tijolo", "Produtos de tijolo")  # alterna entre execuções
TITULO_DESATUALIZADO = "Produtos de tijolo cerâmico"  # a 2.ª sugestão para CODIGO_TITULO, que fica desatualizada
PAI_NOVO = "Pr_20"  # os códigos novos aceites na verificação 3: Pr_20_90, Pr_20_91, ... (um por execução)
TITULO_NOVO, TITULO_NOVO_EN = "Produtos de madeira de ensaio", "Test timber products"
ORIGEM_NACIONAL = "Termo nacional SECClasS"  # a opção do formulário que dá a origem `secclass`
CODIGO_INEXISTENTE = "Pr_99_99"
CODIGO_SEM_PAI = "Pr_20_85_99_10"
CODIGO_FORK = "SL_20"
TITULOS_FORK = ("Espaços dos serviços públicos", "Espaços de serviços públicos")
SUFIXO_ALTERAR = " (verificação)"
MOTIVO = "verificação ponta a ponta"
NOTAS = "Versão de teste publicada pela verificação ponta a ponta."
MARCA_FICTICIA = "(fictício)"

_ROTULO_TITULO = "sugestão:título"
_ROTULO_NOVO = "sugestão:novo-código"
_AVISO_PR = "Obrigado pela sugestão! Foi aberta a pull request #{} "
_CORRIGIR = "Obrigado pela sugestão! Antes de poder ser analisada, é preciso corrigir o seguinte:"
_PROBLEMAS_PR = "A validação automática encontrou problemas nesta pull request:"
_CONVERTIDA = re.compile(r"As alterações foram convertidas na pull request #(\d+)")
_TITULO_INGLESES = titulo_ingleses([]).rsplit("(", 1)[0]
_DO_WORKFLOW = "/actions/runs/"  # o `validar` do workflow liga à execução; o do bot não tem ligação
_ROTULO_INOFENSIVO = "prioridade:baixa"  # uma etiqueta que existe e que nem o bot nem a validação leem
_MESMO_CODIGO = "Há outra sugestão aberta para o mesmo código: a pull request #{} "  # bot.ligar_mesmo_codigo


class Falha(Exception):
    """Uma verificação falhou; a mensagem diz porquê."""


class Ignorada(Exception):
    """Uma verificação não se pode fazer (falta uma opção); não conta como falha."""


class ErroGh(Exception):
    pass


# ---- o gh ----------------------------------------------------------------------------------------

@dataclass
class Resultado:
    codigo: int
    saida: str
    erro: str


Correr = Callable[[list[str], "str | None", "dict[str, str] | None"], Resultado]


def correr_gh(args: list[str], entrada: str | None = None, ambiente: dict[str, str] | None = None) -> Resultado:
    """O único sítio onde o `gh` é executado."""
    try:
        r = subprocess.run(["gh", *args], input=entrada, capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, **ambiente} if ambiente else None)
    except FileNotFoundError:
        raise ErroGh("o comando gh não está instalado (https://cli.github.com)") from None
    return Resultado(r.returncode, r.stdout, r.stderr)


def _resumo(texto: str, limite: int = 300) -> str:
    texto = " ".join((texto or "").split())
    return texto if len(texto) <= limite else texto[:limite - 1] + "…"


def _valores_json(texto: str) -> list:
    """Os valores JSON seguidos de `texto` (o `gh api --paginate` escreve uma lista por página)."""
    decoder, valores, k = json.JSONDecoder(), [], 0
    while True:
        while k < len(texto) and texto[k].isspace():
            k += 1
        if k >= len(texto):
            return valores
        valor, k = decoder.raw_decode(texto, k)
        valores.append(valor)


class Gh:
    """O `gh` de uma conta: a sessão do `gh`, ou o token `token` (`GH_TOKEN`) de outra conta."""

    def __init__(self, repo: str, correr: Correr = correr_gh, token: str | None = None):
        self.repo = repo
        self._correr = correr
        self._ambiente = {"GH_TOKEN": token} if token else None

    def correr(self, *args: str, entrada: str | None = None, falhar: bool = True) -> Resultado:
        r = self._correr(list(args), entrada, self._ambiente)
        if falhar and r.codigo != 0:
            raise ErroGh(f"gh {' '.join(args[:4])} falhou: {_resumo(r.erro or r.saida)}")
        return r

    def api(self, caminho: str, metodo: str = "GET", dados: dict | None = None, cabecalho: str | None = None,
            ok404: bool = False, bruto: bool = False):
        """`gh api`: o JSON da resposta (ou o texto, com `bruto`); `None` num 404 com `ok404`."""
        args = ["api", "-X", metodo, caminho, *(["-H", cabecalho] if cabecalho else []),
                *(["--input", "-"] if dados is not None else [])]
        r = self.correr(*args, entrada=None if dados is None else json.dumps(dados), falhar=False)
        if r.codigo != 0:
            if ok404 and "HTTP 404" in r.erro:
                return None
            raise ErroGh(f"gh api {metodo} {caminho} falhou: {_resumo(r.erro + ' ' + r.saida)}")
        if bruto:
            return r.saida
        return json.loads(r.saida) if r.saida.strip() else None

    def lista(self, caminho: str) -> list[dict]:
        """Todas as páginas de uma listagem da API."""
        itens: list[dict] = []
        for valor in _valores_json(self.correr("api", "--paginate", caminho).saida):
            itens.extend(valor if isinstance(valor, list) else [valor])
        return itens


def conteudo(gh: Gh, repo: str, caminho: str, ref: str) -> tuple[str, str] | None:
    """`(texto, sha do blob)` do ficheiro `caminho` de `repo` em `ref`, ou `None` se não existir."""
    f = gh.api(f"repos/{repo}/contents/{caminho}?{urlencode({'ref': ref})}", ok404=True)
    return None if f is None else (base64.b64decode(f["content"]).decode("utf-8"), f["sha"])


# ---- esperas --------------------------------------------------------------------------------------

@dataclass
class Esperas:
    limite: float = 300.0
    intervalo: float = 10.0
    dormir: Callable[[float], None] = time.sleep
    relogio: Callable[[], float] = time.monotonic

    def ate(self, descricao: str, condicao: Callable[[], T | None], limite: float | None = None) -> T:
        """Repete `condicao()` até devolver um valor verdadeiro; ao fim do limite, falha com `descricao`.

        `limite` substitui o limite de `Esperas` só nesta espera.

        Um erro do `gh` (uma falha passageira da API) não decide: repete-se, e o último fica na mensagem.
        """
        limite = self.limite if limite is None else limite
        fim = self.relogio() + limite
        while True:
            erro = None
            try:
                valor = condicao()
            except ErroGh as e:
                valor, erro = None, e
            if valor:
                return valor
            if self.relogio() >= fim:
                raise Falha(f"{descricao} ao fim de {limite / 60:g} min"
                            + (f" (último erro: {erro})" if erro else ""))
            self.dormir(self.intervalo)


# ---- auxiliares puros -------------------------------------------------------------------------------

def corpo_formulario(campos: dict[str, str]) -> str:
    """O corpo de uma issue como os formulários do GitHub o escrevem: `### <campo>`, linha vazia, valor."""
    return "\n\n".join(f"### {campo}\n\n{valor or '_No response_'}" for campo, valor in campos.items())


def outro_titulo(opcoes: tuple[str, ...], atual: str) -> str:
    """A primeira opção diferente do título atual (assim cada execução propõe uma alteração verdadeira)."""
    return next(o for o in opcoes if o != atual)


def _rotulos(item: dict) -> set[str]:
    return {r.get("name") for r in item.get("labels") or []}


def _ativos(r: Registo) -> list[Item]:
    return [i for i in r.itens if i.estado not in _FORA]


def _folhas(r: Registo) -> list[str]:
    """Os códigos ativos sem filhos ativos no registo (rejeitá-los não deixa nenhum código sem pai)."""
    codigos = [i.codigo for i in _ativos(r)]
    return [c for c in codigos if not any(o.startswith(c + "_") for o in codigos)]


def lote_para_comandos(lotes: dict[int, tuple[dict, Registo]]) -> tuple[int, str, str] | None:
    """`(PR, folha, pai)` do primeiro lote com uma folha e um código pai com filhos ativos no próprio lote.

    Rejeitar a folha não deixa nenhum código sem pai (o lote continua verde); rejeitar o pai põe o lote a
    vermelho (`pai-inexistente`). Um lote de uma só proposta não serve: rejeitá-la fecha a PR.
    """
    for n, (_, r) in lotes.items():
        codigos = [i.codigo for i in _ativos(r)]
        pais = [c for c in codigos if any(pai(o) == c for o in codigos)]
        if _folhas(r) and pais:
            return n, _folhas(r)[0], pais[0]
    return None


def _diferencas(item: Item, esperado: dict) -> str:
    return ", ".join(f"{k} «{getattr(item, k)}» em vez de «{v}»" for k, v in esperado.items()
                     if getattr(item, k) != v)


def pares_adjacentes(main: Dados, lotes: dict[int, Registo]) -> list[tuple[int, int]]:
    """Pares de PRs de lote (pelo número) com propostas em linhas adjacentes do mesmo CSV.

    As linhas são as do ficheiro depois do Merge das duas (os códigos de `main` mais os códigos novos das duas,
    pela ordem dos códigos). Cada par vem pela ordem das linhas: primeiro a PR da linha de cima.
    """
    ativos = {n: {i.codigo for i in _ativos(r)} for n, r in lotes.items()}
    existentes = {t.codigo for termos in main.tabelas.values() for t in termos}
    pares = []
    for a, b in combinations(sorted(lotes), 2):
        if not ativos[a] or not ativos[b] or ativos[a] & ativos[b]:
            continue
        linha = {c: k for k, c in enumerate(sorted(existentes | ativos[a] | ativos[b]))}
        juntas = sorted((min(linha[x], linha[y]), linha[x] < linha[y]) for x in ativos[a] for y in ativos[b]
                        if prefixo_de(x) == prefixo_de(y) and abs(linha[x] - linha[y]) == 1)
        if juntas:
            pares.append((a, b) if juntas[0][1] else (b, a))
    return pares


def escolher_pares(pares: list[tuple[int, int]], quantos: int = 2) -> list[tuple[int, int]]:
    """Os primeiros `quantos` pares sem PRs em comum."""
    escolhidos: list[tuple[int, int]] = []
    usadas: set[int] = set()
    for a, b in pares:
        if len(escolhidos) < quantos and not {a, b} & usadas:
            escolhidos.append((a, b))
            usadas |= {a, b}
    return escolhidos


def restos_da_verificacao(lotes: dict[int, tuple[dict, Registo]]) -> dict[int, list[str]]:
    """PR de lote → as propostas que uma execução interrompida deixou rejeitadas (com o motivo `MOTIVO`)."""
    restos = {n: [i.codigo for i in r.itens if i.estado == "rejeitada" and i.motivo == MOTIVO]
              for n, (_, r) in lotes.items()}
    return {n: codigos for n, codigos in restos.items() if codigos}


def codigo_novo_livre(main: Dados, ocupados: set[str]) -> str | None:
    """O primeiro de `PAI_NOVO`_90 … _99 que não existe em `main` nem está proposto (`ocupados`); `None` se não
    houver, ou se o código pai não existir. Estes códigos ficam depois de todas as linhas dos lotes adjacentes."""
    if main.termo(PAI_NOVO) is None:
        return None
    return next((c for c in (f"{PAI_NOVO}_{k}" for k in range(90, 100))
                 if main.termo(c) is None and c not in ocupados), None)


def com_limpeza(fazer: Callable[[], T], limpar: Callable[[], str]) -> T:
    """`fazer()`; se falhar, `limpar()` (repor o repositório de teste), sem que a limpeza esconda a falha.

    Numa falha da verificação (`Falha`, `ErroGh`), o que a limpeza fez (ou o seu erro) junta-se ao motivo; num
    erro inesperado, a limpeza também corre e o erro segue tal como estava.
    """
    try:
        return fazer()
    except Exception as e:
        try:
            feito = limpar()
        except Exception as erro:
            feito = f"também falhou: {_resumo(str(erro) or repr(erro))}"
        if isinstance(e, (Falha, ErroGh)):
            raise Falha(f"{e} (limpeza: {feito})") from e
        print(f"      · limpeza: {feito}", flush=True)
        raise


def problema_desatualizada(pr: dict, codigo: str, atual: str) -> str | None:
    """`None` se o registo da PR marcar a proposta de `codigo` como o bot marca uma desatualizada (§6.6): estado
    `desatualizada` e o motivo do `registo.aplicar`, com o título `atual` de `main`; senão, o que está mal."""
    r = registo_confiavel(pr)
    i = next((i for i in r.itens if i.codigo == codigo), None) if r else None
    if i is None:
        return f"a PR #{pr['number']} ficou sem registo da proposta {codigo}"
    motivo = f"o título atual mudou para «{atual}»"
    if i.estado != "desatualizada" or i.motivo != motivo:
        return (f"no registo da PR #{pr['number']}, a proposta {codigo} ficou «{i.estado}» («{i.motivo}») em vez de "
                f"«desatualizada» («{motivo}»)")
    return None


def _celulas_do_changelog(texto: str) -> dict[str, list[str]]:
    """Código → as células da sua linha na lista do `Alteracoes.V<versão>.md` (`publicar.escrever_alteracoes`):
    | Tabela | Código | Tipo | Antes | Depois | Título EN | Proposto por | Aprovado por | PR |"""
    linhas = [l[2:-2].split(" | ") for l in texto.splitlines() if l.startswith("| ") and l.endswith(" |")]
    return {c[1]: c for c in linhas if len(c) == 9}


def em_falta_no_changelog(texto: str, aceites: list[tuple[str, str, str]]) -> list[str]:
    """As alterações aceites `(código, proponente, título novo)` que o changelog não lista assim."""
    linhas = _celulas_do_changelog(texto)
    em_falta = []
    for codigo, proponente, depois in aceites:
        c = linhas.get(codigo)
        if c is None:
            em_falta.append(f"{codigo} não aparece")
        elif (c[4], c[6]) != (_celula_md(depois), _celula_md(proponente)):
            em_falta.append(f"{codigo} aparece como «{c[4]}», proposto por «{c[6]}», em vez de «{depois}», proposto "
                            f"por «{proponente}»")
    return em_falta


def meses_de_publicacao(criada_em: str, hoje: date) -> set[str]:
    """Os valores de `adicionado` possíveis (`publicar.preparar_versao`): o mês em que a PR de versão foi criada
    ou o de hoje (o ramo é refeito a cada push para `main`)."""
    return {_mes(datetime.fromisoformat(criada_em.replace("Z", "+00:00")).astimezone(timezone.utc).date()),
            _mes(hoje)}


def linha_publicada(texto: str, codigo: str) -> dict[str, str] | None:
    """A linha de `codigo` no CSV da release (`Tabelas.SECClasS.V<versão>.csv`, colunas de `Todas_Tabelas`)."""
    return next((l for l in csv.DictReader(io.StringIO(texto.lstrip("﻿"), newline=""))
                 if l.get("Codigo") == codigo), None)


def _aceites(r: Registo) -> list[tuple[str, str, str]]:
    """`(código, proponente, título novo)` das propostas aplicadas, como `publicar.calcular_alteracoes` as atribui."""
    return [(i.codigo, i.autor or i.fonte or SEM_ATRIBUICAO, i.para) for i in _ativos(r)]


def ler_url(url: str) -> bytes:
    """O corpo de uma página do site (os testes substituem-no)."""
    with urllib.request.urlopen(url, timeout=30) as resposta:
        return resposta.read()


# ---- sessão: o repositório de teste visto pelo gh ----------------------------------------------------

class Sessao:
    def __init__(self, gh: Gh, admin: str, versao: str, esperas: Esperas, outra: Gh | None = None,
                 ler_url: Callable[[str], bytes] = ler_url):
        self.gh, self.admin, self.versao, self.esperas, self.outra = gh, admin, versao, esperas, outra
        self.ler_url = ler_url
        self.repo = gh.repo
        self.partilhado: dict = {}  # o que uma verificação deixa para as seguintes

    def passo(self, texto: str) -> None:
        print(f"      · {texto}", flush=True)

    def esperar(self, descricao: str, condicao: Callable[[], T | None], limite: float | None = None) -> T:
        return self.esperas.ate(descricao, condicao, limite)

    # ---- dados, PRs, issues ----
    def dados(self, ref: str = "main") -> Dados:
        return dados_de_ficheiros(lambda caminho: (conteudo(self.gh, self.repo, caminho, ref) or (None,))[0])

    def pr(self, n: int) -> dict:
        return self.gh.api(f"repos/{self.repo}/pulls/{n}")

    def prs(self, estado: str = "all", ramo: str | None = None) -> list[dict]:
        """As PRs em `estado` (do ramo `ramo`, se indicado: filtrado aqui, como faz o bot)."""
        todas = self.gh.lista(f"repos/{self.repo}/pulls?{urlencode({'state': estado, 'per_page': 100})}")
        return [p for p in todas if ramo is None or (p.get("head") or {}).get("ref") == ramo]

    def pr_do_bot(self, ramo: str, estado: str = "all") -> dict | None:
        return next((p for p in self.prs(estado, ramo) if p["head"]["ref"] == ramo and pr_confiavel(p)), None)

    def lotes_abertos(self) -> dict[int, tuple[dict, Registo]]:
        """As PRs de lote abertas (número → PR, registo): do bot, com o ramo do lote do registo."""
        lotes = {}
        for pr in self.prs("open"):
            r = registo_confiavel(pr)
            if r is not None and r.tipo == "revisao" and r.lote is not None and pr["head"]["ref"] == ramo_lote(r.lote):
                lotes[pr["number"]] = (pr, r)
        return dict(sorted(lotes.items()))

    def comentarios_do_bot(self, n: int, desde: str = "") -> list[str]:
        return [c.get("body") or "" for c in self.gh.lista(f"repos/{self.repo}/issues/{n}/comments?per_page=100")
                if (c.get("user") or {}).get("login") == AUTOR_BOT and (c.get("created_at") or "") >= desde]

    def comentar(self, n: int, texto: str, gh: Gh | None = None) -> dict:
        return (gh or self.gh).api(f"repos/{self.repo}/issues/{n}/comments", "POST", {"body": texto})

    def reagiu(self, comentario_id: int) -> bool:
        """O bot pôs 👍 no comentário (o comando correu)."""
        return any(r.get("content") == "+1" and (r.get("user") or {}).get("login") == AUTOR_BOT
                   for r in self.gh.lista(f"repos/{self.repo}/issues/comments/{comentario_id}/reactions"))

    # ---- estado `validar` ----
    def validar(self, sha: str) -> dict | None:
        estado = self.gh.api(f"repos/{self.repo}/commits/{sha}/status") or {}
        return next((s for s in estado.get("statuses") or [] if s.get("context") == "validar"), None)

    def estados_do_workflow(self, sha: str) -> list[dict]:
        """Os estados `validar` de `sha` publicados pelo workflow de validação, do mais recente para o mais antigo."""
        return [s for s in self.gh.lista(f"repos/{self.repo}/commits/{sha}/statuses?per_page=100")
                if s.get("context") == "validar" and _DO_WORKFLOW in (s.get("target_url") or "")]

    def esperar_verde(self, n: int, cabeca_antiga: str | None = None, fundivel: bool = False) -> dict:
        """Espera pelo `validar` verde na cabeça atual da PR `n` (outra que não `cabeca_antiga`) e, com
        `fundivel`, por o GitHub a dar como fundível (sem conflitos); um `validar` vermelho falha logo."""
        def verde():
            pr = self.pr(n)
            sha = pr["head"]["sha"]
            if sha == cabeca_antiga:
                return None
            estado = self.validar(sha)
            if estado and estado.get("state") == "failure":
                raise Falha(f"o estado `validar` da PR #{n} está vermelho: {estado.get('description')}")
            if not estado or estado.get("state") != "success" or (fundivel and pr.get("mergeable") is not True):
                return None
            return pr
        return self.esperar(f"a PR #{n} não ficou com o `validar` verde{' e sem conflitos' if fundivel else ''}",
                            verde)

    def esperar_vermelho(self, n: int) -> tuple[dict, dict]:
        """Espera pelo `validar` vermelho na cabeça da PR `n`; devolve `(PR, estado)`. Um verde não decide:
        logo depois de um push do bot, a PR ainda pode dar a cabeça anterior."""
        def vermelho():
            pr = self.pr(n)
            estado = self.validar(pr["head"]["sha"])
            return (pr, estado) if estado and estado.get("state") == "failure" else None
        return self.esperar(f"a PR #{n} não ficou com o `validar` vermelho", vermelho)

    # ---- o bot ----
    def execucoes_bot(self) -> list[dict]:
        return self.gh.api(f"repos/{self.repo}/actions/workflows/bot.yml/runs?per_page=30")["workflow_runs"]

    def esperar_bot_parado(self) -> None:
        self.esperar("o bot (workflow «Bot SECClasS») continua a correr",
                     lambda: all(r.get("status") == "completed" for r in self.execucoes_bot()) or None)

    def com_bot(self, descricao: str, fazer: Callable[[], T]) -> tuple[T, list[dict]]:
        """Faz uma ação que dispara o bot e espera que o bot a trate; devolve o resultado e as execuções novas.

        Antes, espera que o bot pare: o GitHub só guarda uma execução pendente por grupo de concorrência e
        descarta as outras, por isso ações seguidas perderiam eventos. Depois, espera por uma execução nova
        e por todas terminadas.
        """
        self.esperar_bot_parado()
        antes = {r["id"] for r in self.execucoes_bot()}
        self.passo(descricao)
        resultado = fazer()

        def tratada():
            execucoes = self.execucoes_bot()
            novas = [r for r in execucoes if r["id"] not in antes]
            return novas if novas and all(r.get("status") == "completed" for r in execucoes) else None
        novas = self.esperar(f"o bot não tratou «{descricao}»", tratada)
        for r in novas:
            if r.get("conclusion") not in ("success", "skipped"):
                self.passo(f"atenção: a execução {r.get('html_url')} do bot terminou com «{r.get('conclusion')}»")
        return resultado, novas

    def despachar(self, entradas: dict[str, str]) -> dict:
        """«Run workflow» do bot com `entradas`; devolve a execução, que tem de terminar com êxito."""
        caminho = f"repos/{self.repo}/actions/workflows/bot.yml/dispatches"
        _, novas = self.com_bot(f"Run workflow «Bot SECClasS» com acao: {entradas['acao']}",
                                lambda: self.gh.api(caminho, "POST", {"ref": "main", "inputs": entradas}))
        execucao = next((r for r in novas if r.get("event") == "workflow_dispatch"), None)
        if execucao is None:
            raise Falha(f"não apareceu a execução do bot com acao: {entradas['acao']}")
        if execucao.get("conclusion") != "success":
            raise Falha(f"a execução do bot com acao: {entradas['acao']} terminou com "
                        f"«{execucao.get('conclusion')}» ({execucao.get('html_url')})")
        return execucao

    def criar_issue(self, titulo: str, campos: dict[str, str], rotulos: list[str]) -> int:
        """Uma issue como a de um formulário: o corpo dos formulários e as etiquetas que o modelo acrescenta."""
        dados = {"title": titulo, "body": corpo_formulario(campos), "labels": rotulos}
        issue, _ = self.com_bot(f"a criar a issue «{titulo}»",
                                lambda: self.gh.api(f"repos/{self.repo}/issues", "POST", dados))
        return issue["number"]

    def comando(self, n: int, texto: str) -> dict:
        """Um comando do administrador na PR `n`: espera pelo 👍 do bot (o comando correu) e devolve a PR."""
        comentario, _ = self.com_bot(f"comentário «{texto}» na PR #{n}", lambda: self.comentar(n, texto))
        self.esperar(f"o bot não reagiu com 👍 ao comando «{texto}» na PR #{n}",
                     lambda: self.reagiu(comentario["id"]))
        return self.pr(n)

    def fundir(self, n: int, cabeca_antiga: str | None = None) -> dict:
        """Merge (squash, como na proteção de `main`) da PR `n`, quando estiver verde e sem conflitos."""
        self.esperar_bot_parado()
        self.esperar_verde(n, cabeca_antiga, fundivel=True)
        self.com_bot(f"Merge (squash) da PR #{n}",
                     lambda: self.gh.correr("pr", "merge", str(n), "--repo", self.repo, "--squash"))
        pr = self.pr(n)
        if not pr.get("merged"):
            raise Falha(f"a PR #{n} não ficou fundida")
        return pr

    def segunda_conta(self) -> tuple[Gh, str]:
        """O `gh` e o login da segunda conta, que não pode ter permissões de administrador no repositório."""
        if self.outra is None:
            raise Ignorada("sem --outra-conta (a variável de ambiente com o token de uma segunda conta do GitHub)")
        login = self.outra.api("user")["login"]
        if login == self.admin:
            raise Falha(f"a segunda conta é a mesma do administrador ({login})")
        permissao = self.gh.api(f"repos/{self.repo}/collaborators/{quote(login)}/permission", ok404=True) or {}
        nivel = permissao.get("permission", "none")
        if nivel in _PERMISSOES_ADMIN:
            raise Falha(f"a segunda conta ({login}) tem a permissão «{nivel}» no repositório: o bot trata-a como "
                        "administradora")
        return self.outra, login

    def execucoes_validacao(self) -> list[dict]:
        return self.gh.api(f"repos/{self.repo}/actions/workflows/validar.yml/runs?event=pull_request_target&"
                           "per_page=50")["workflow_runs"]

    def validacao_ignorada(self, descricao: str, fazer: Callable[[], object]) -> int:
        """Faz `fazer()`, que dispara o workflow de validação numa PR do bot, e espera pelas execuções novas: em
        todas, o trabalho `verificar` tem de ter sido ignorado (o `if:` do `validar.yml`). Devolve quantas foram.

        Neste intervalo nada mais dispara a validação (as ações do bot usam o `GITHUB_TOKEN`), por isso as
        execuções novas são as desta ação.
        """
        antes = {r["id"] for r in self.execucoes_validacao()}
        self.passo(descricao)
        fazer()

        def terminadas():
            novas = [r for r in self.execucoes_validacao() if r["id"] not in antes]
            return novas if novas and all(r.get("status") == "completed" for r in novas) else None
        novas = self.esperar(f"o workflow de validação não correu depois de «{descricao}»", terminadas)
        for r in novas:
            trabalhos = [j for j in self.gh.api(f"repos/{self.repo}/actions/runs/{r['id']}/jobs")["jobs"]
                         if j.get("name") == "verificar"]
            if not trabalhos:
                raise Falha(f"a execução {r.get('html_url')} da validação não tem o trabalho `verificar`")
            for j in trabalhos:
                if j.get("conclusion") != "skipped":
                    raise Falha(f"o trabalho `verificar` correu ({r.get('html_url')}), com «{j.get('conclusion')}», "
                                f"em vez de ser ignorado, depois de «{descricao}»")
        return len(novas)

    def sem_validacao_do_workflow(self, pr: dict) -> str:
        """Ruling c: numa PR do bot, o trabalho `verificar` da validação é ignorado e o `validar` é só o do bot.

        As PRs que o bot cria com o `GITHUB_TOKEN` nem disparam o workflow, por isso uma etiqueta que não muda nada,
        posta e depois retirada pelo administrador, dispara-o (`labeled`, `unlabeled`; o `bot.yml` não reage a
        estes eventos). A etiqueta é retirada mesmo que a verificação falhe. Devolve uma nota para o resultado.
        """
        n, sha = pr["number"], pr["head"]["sha"]
        caminho = f"repos/{self.repo}/issues/{n}/labels"

        def retirar() -> str:
            self.gh.api(f"{caminho}/{quote(_ROTULO_INOFENSIVO, safe='')}", "DELETE", ok404=True)
            return f"etiqueta «{_ROTULO_INOFENSIVO}» retirada da PR #{n}"

        def por_e_retirar() -> int:
            k = self.validacao_ignorada(f"etiqueta «{_ROTULO_INOFENSIVO}» posta na PR do bot #{n}",
                                        lambda: self.gh.api(caminho, "POST", {"labels": [_ROTULO_INOFENSIVO]}))
            return k + self.validacao_ignorada(f"etiqueta «{_ROTULO_INOFENSIVO}» retirada da PR do bot #{n}",
                                               retirar)
        execucoes = com_limpeza(por_e_retirar, retirar)
        do_workflow = self.estados_do_workflow(sha)
        if do_workflow:
            raise Falha(f"o workflow de validação publicou o estado `validar` na PR do bot #{n} "
                        f"({do_workflow[0].get('target_url')})")
        estado = self.validar(sha) or {}
        if estado.get("state") != "success" or _DO_WORKFLOW in (estado.get("target_url") or ""):
            raise Falha(f"o `validar` da PR #{n} não é o do bot, a verde: «{estado.get('state')}» "
                        f"({estado.get('target_url')})")
        return f"`verificar` ignorado nas {execucoes} execuções da validação ao pôr e retirar uma etiqueta"

    def issue_concluida(self, n: int, m: int) -> None:
        """Depois do Merge da PR `m`, a issue `n` fica fechada como concluída, com o agradecimento do bot."""
        def fechada():
            issue = self.gh.api(f"repos/{self.repo}/issues/{n}")
            return issue if issue.get("state") == "closed" and _ACEITE in self.comentarios_do_bot(n) else None
        issue = self.esperar(f"depois do Merge da PR #{m}, a issue #{n} não foi fechada com o agradecimento do bot",
                             fechada)
        if issue.get("state_reason") != "completed":
            raise Falha(f"a issue #{n} foi fechada como «{issue.get('state_reason')}» em vez de «completed»")

    def fechar_sugestao(self, n: int, m: int | None) -> str:
        """Limpeza: fecha a issue `n` (não planeada) e a PR `m` do bot, se ainda estiverem abertas."""
        feito = []
        if self.gh.api(f"repos/{self.repo}/issues/{n}").get("state") == "open":
            self.gh.api(f"repos/{self.repo}/issues/{n}", "PATCH", {"state": "closed", "state_reason": "not_planned"})
            feito.append(f"issue #{n} fechada")
        if m is not None and self.pr(m).get("state") == "open":
            self.com_bot(f"a fechar a PR #{m}", lambda: self.gh.api(f"repos/{self.repo}/pulls/{m}", "PATCH",
                                                                     {"state": "closed"}))
            feito.append(f"PR #{m} fechada")
        return ", ".join(feito) or f"a issue #{n} já estava fechada"


# ---- as verificações ---------------------------------------------------------------------------------

def _pr_da_sugestao(s: Sessao, n: int, rotulo: str, item: dict, linhas: tuple[int, int]) -> dict:
    """A PR do bot para a issue válida `n`: verde, com o título, as etiquetas, o registo (um só `item`) e o diff
    esperados: `linhas` = (acrescentadas, retiradas) no CSV da tabela do código."""
    codigo = item["codigo"]
    ramo = ramo_issue(n)
    m = s.esperar(f"o bot não abriu a PR do ramo {ramo}", lambda: s.pr_do_bot(ramo, "open"))["number"]
    pr = s.esperar_verde(m)
    titulo = f"Sugestão #{n} · {codigo} · {_ROTULOS_FORMULARIO[rotulo]}"
    if pr["title"] != titulo:
        raise Falha(f"a PR #{m} tem o título «{pr['title']}» em vez de «{titulo}»")
    if not {ROTULO_SUGESTAO, rotulo} <= _rotulos(pr):
        raise Falha(f"a PR #{m} tem as etiquetas {sorted(_rotulos(pr))}")
    r = registo_confiavel(pr)
    if r is None or r.tipo != "comunidade" or r.issue != n or len(r.itens) != 1:
        raise Falha(f"o registo da PR #{m} não é o de uma sugestão da issue #{n}: {r}")
    diferente = _diferencas(r.itens[0], item)
    if diferente:
        raise Falha(f"o registo da PR #{m} tem {diferente}")
    ficheiro = f"tabelas/{prefixo_de(codigo)}.csv"
    ficheiros = [(f["filename"], f["additions"], f["deletions"])
                 for f in s.gh.lista(f"repos/{s.repo}/pulls/{m}/files?per_page=100")]
    if ficheiros != [(ficheiro, *linhas)]:
        raise Falha(f"a PR #{m} devia mudar {ficheiro} em (+{linhas[0]}, -{linhas[1]}) linhas; muda "
                    f"(ficheiro, +, -): {ficheiros}")
    return pr


def _desatualizada_pelo_merge(s: Sessao, n: int, m: int, n2: int, novo: str, segunda: dict) -> str:
    """§9.5: a issue `n2` propõe outro título para o mesmo código; o Merge da PR `m` (issue `n`) desatualiza-a.

    O bot liga as duas PRs; depois do Merge, a proposta da segunda fica `desatualizada` e, como era a única, o bot
    fecha a PR (`_TODAS_FORA`) e a issue como não planeada (`bot.sincronizar`, `_fechar_sugestao`).
    """
    ramo2 = ramo_issue(n2)
    m2 = s.esperar(f"o bot não abriu a PR do ramo {ramo2}", lambda: s.pr_do_bot(ramo2, "open"))["number"]
    segunda["pr"] = m2  # para a limpeza, se alguma coisa falhar a seguir
    for a, b in ((m, m2), (m2, m)):
        s.esperar(f"o bot não comentou na PR #{a} que a PR #{b} propõe alterações ao mesmo código",
                  lambda a=a, b=b: any(c.startswith(_MESMO_CODIGO.format(b)) for c in s.comentarios_do_bot(a)))
    s.fundir(m)
    s.partilhado.setdefault("aceites", []).append((CODIGO_TITULO, s.admin, novo))
    s.issue_concluida(n, m)

    def fechada() -> dict | None:
        pr2 = s.pr(m2)
        return pr2 if pr2.get("state") == "closed" else None
    pr2 = s.esperar(f"depois do Merge da PR #{m}, a PR #{m2} (outra sugestão para {CODIGO_TITULO}) não foi fechada",
                    fechada)
    if pr2.get("merged"):
        raise Falha(f"a PR #{m2}, desatualizada, foi fundida")
    problema = problema_desatualizada(pr2, CODIGO_TITULO, novo)
    if problema:
        raise Falha(problema)
    if _TODAS_FORA not in s.comentarios_do_bot(m2):
        raise Falha(f"o bot não comentou «{_TODAS_FORA}» na PR #{m2}")
    issue2 = s.gh.api(f"repos/{s.repo}/issues/{n2}")
    if issue2.get("state") != "closed" or issue2.get("state_reason") != "not_planned":
        raise Falha(f"a issue #{n2} ficou «{issue2.get('state')}» («{issue2.get('state_reason')}») em vez de fechada "
                    "como não planeada")
    return (f"a sugestão #{n2} (PR #{m2}) para o mesmo código ficou desatualizada («o título atual mudou para "
            f"«{novo}»») e o bot fechou a PR e a issue")


def v1_titulo_valido(s: Sessao) -> str:
    atual = s.dados().termo(CODIGO_TITULO)
    if atual is None:
        raise Falha(f"o código {CODIGO_TITULO} não existe em main")
    novo = outro_titulo(TITULOS_TITULO, atual.titulo_pt)
    n = s.criar_issue(f"Alterar o título de {CODIGO_TITULO} ({MOTIVO})",
                      {"Código": CODIGO_TITULO, "Novo título em português": novo, "Justificação": MOTIVO},
                      [ROTULO_SUGESTAO, _ROTULO_TITULO])
    pr = _pr_da_sugestao(s, n, _ROTULO_TITULO, {"tipo": "titulo", "codigo": CODIGO_TITULO, "de": atual.titulo_pt,
                                                "para": novo, "autor": s.admin, "estado": "proposta"}, (1, 1))
    m = pr["number"]
    sem_workflow = s.sem_validacao_do_workflow(pr)
    s.esperar(f"o bot não avisou na issue #{n} que abriu a PR #{m}",
              lambda: any(c.startswith(_AVISO_PR.format(m)) for c in s.comentarios_do_bot(n)))
    n2 = s.criar_issue(f"Alterar o título de {CODIGO_TITULO}, outra proposta ({MOTIVO})",
                       {"Código": CODIGO_TITULO, "Novo título em português": TITULO_DESATUALIZADO,
                        "Justificação": MOTIVO}, [ROTULO_SUGESTAO, _ROTULO_TITULO])
    segunda: dict = {}
    desatualizada = com_limpeza(lambda: _desatualizada_pelo_merge(s, n, m, n2, novo, segunda),
                                lambda: s.fechar_sugestao(n2, segunda.get("pr")))
    return (f"issue #{n} → PR #{m} (uma linha de tabelas/{prefixo_de(CODIGO_TITULO)}.csv, `validar` verde posto só "
            f"pelo bot; {sem_workflow}); Merge feito e issue fechada como concluída; {desatualizada}")


def _sugestao_recusada(s: Sessao, titulo: str, campos: dict[str, str], rotulo: str, problema: str) -> str:
    n = s.criar_issue(titulo, campos, [ROTULO_SUGESTAO, rotulo])

    def recusada():
        if ROTULO_INVALIDA not in _rotulos(s.gh.api(f"repos/{s.repo}/issues/{n}")):
            return None
        return next((c for c in s.comentarios_do_bot(n) if c.startswith(_CORRIGIR)), None)
    comentario = s.esperar(f"o bot não comentou nem pôs a etiqueta «{ROTULO_INVALIDA}» na issue #{n}", recusada)
    if problema not in comentario:
        raise Falha(f"o comentário do bot na issue #{n} não diz «{problema}»: «{_resumo(comentario)}»")
    prs = [p for p in s.prs("all", ramo_issue(n)) if pr_confiavel(p)]
    if prs:
        raise Falha(f"foi aberta a PR #{prs[0]['number']} para a issue inválida #{n}")
    return f"issue #{n}: comentário «{problema}», etiqueta «{ROTULO_INVALIDA}» e nenhuma PR"


def v2_codigo_inexistente(s: Sessao) -> str:
    return _sugestao_recusada(
        s, f"Alterar o título de {CODIGO_INEXISTENTE} ({MOTIVO})",
        {"Código": CODIGO_INEXISTENTE, "Novo título em português": "Produtos de ensaio", "Justificação": MOTIVO},
        _ROTULO_TITULO, f"O código {CODIGO_INEXISTENTE} não existe nas tabelas atuais.")


def v3_novo_codigo(s: Sessao) -> str:
    nota = _sugestao_recusada(
        s, f"Novo código {CODIGO_SEM_PAI} ({MOTIVO})",
        {"Código": CODIGO_SEM_PAI, "Título em português": "Painéis de ensaio", "Título em inglês": "Test panels",
         "Origem": ORIGEM_NACIONAL, "Justificação": MOTIVO},
        _ROTULO_NOVO, f"O código pai {pai(CODIGO_SEM_PAI)} não existe; proponha primeiro o código pai.")
    # um código novo válido (o pai existe), aceite: a verificação 8 confere o seu `adicionado` e o changelog
    ocupados = {i.codigo for p in s.prs("open") if (r := registo_confiavel(p)) is not None for i in r.itens}
    codigo = codigo_novo_livre(s.dados(), ocupados)
    if codigo is None:
        raise Falha(f"{nota}; mas não há nenhum código livre de {PAI_NOVO}_90 a {PAI_NOVO}_99 (ou falta "
                    f"{PAI_NOVO}) para o código novo válido")
    n = s.criar_issue(f"Novo código {codigo} ({MOTIVO})",
                      {"Código": codigo, "Título em português": TITULO_NOVO, "Título em inglês": TITULO_NOVO_EN,
                       "Origem": ORIGEM_NACIONAL, "Justificação": MOTIVO}, [ROTULO_SUGESTAO, _ROTULO_NOVO])
    m = _pr_da_sugestao(s, n, _ROTULO_NOVO, {"tipo": "novo", "codigo": codigo, "para": TITULO_NOVO,
                                             "titulo_en": TITULO_NOVO_EN, "origem": "secclass", "autor": s.admin,
                                             "estado": "proposta"}, (1, 0))["number"]
    s.fundir(m)
    s.partilhado.setdefault("aceites", []).append((codigo, s.admin, TITULO_NOVO))
    s.partilhado["novo"] = codigo
    s.issue_concluida(n, m)
    return (f"{nota}; com o código pai: issue #{n} → PR #{m} ({codigo}, uma linha nova), Merge feito e issue "
            "fechada como concluída")


def _lotes_das_tabelas_novas(lotes: dict[int, tuple[dict, Registo]]) -> list[int]:
    novas = {t.prefixo for t in tabelas_novas()}
    return [n for n, (_, r) in lotes.items() if any(prefixo_de(i.codigo) in novas for i in r.itens)]


def v4_importar(s: Sessao) -> str:
    s.despachar({"acao": "importar"})
    estruturais = [p for p in s.prs("all", RAMO_ESTRUTURAL) if pr_confiavel(p)]
    if len(estruturais) != 1:
        raise Falha(f"há {len(estruturais)} PRs estruturais do bot (ramo {RAMO_ESTRUTURAL}) em vez de uma")
    est = estruturais[0]
    r = registo_confiavel(est)
    if est["title"] != TITULO_ESTRUTURAL or r is None or r.tipo != "estrutural":
        raise Falha(f"a PR estrutural #{est['number']} tem o título «{est['title']}» e o registo {r}")
    if not {ROTULO_ESTRUTURAL, ROTULO_REVISAO} <= _rotulos(est):
        raise Falha(f"a PR estrutural #{est['number']} tem as etiquetas {sorted(_rotulos(est))}")
    issues = [i for i in s.gh.lista(f"repos/{s.repo}/issues?state=all&per_page=100&"
                                    f"labels={quote(ROTULO_ESTRUTURAL)}")
              if "pull_request" not in i and (i.get("user") or {}).get("login") == AUTOR_BOT
              and i.get("title", "").startswith(_TITULO_INGLESES)]
    if len(issues) != 1:
        raise Falha(f"há {len(issues)} issues «{_TITULO_INGLESES}(…)» do bot em vez de uma")
    lotes = s.lotes_abertos()
    if not lotes:
        raise Falha("não há nenhuma PR de lote aberta")
    if len(lotes) > MAX_LOTES_ABERTOS:
        raise Falha(f"há {len(lotes)} PRs de lote abertas, mais do que {MAX_LOTES_ABERTOS}")
    sem_rotulo = [n for n, (pr, _) in lotes.items() if ROTULO_REVISAO not in _rotulos(pr)]
    if sem_rotulo:
        raise Falha(f"PRs de lote sem a etiqueta «{ROTULO_REVISAO}»: {sem_rotulo}")
    nota = (f"PR estrutural #{est['number']}, issue #{issues[0]['number']} e {len(lotes)} PRs de lote abertas "
            f"({', '.join(f'#{n}' for n in lotes)})")
    if est["state"] == "open":
        cedo = _lotes_das_tabelas_novas(lotes)
        if cedo:
            raise Falha(f"os lotes das tabelas novas abriram antes do Merge da PR estrutural: {cedo}")
        s.fundir(est["number"])
        abertos = s.esperar("depois do Merge da PR estrutural, não abriu nenhum lote das tabelas novas (PC e RK)",
                            lambda: _lotes_das_tabelas_novas(s.lotes_abertos()))
        nota += f"; depois do Merge da PR estrutural abriu o lote das tabelas novas #{abertos[0]}"
    return nota


def recusa_merge_sem_admin(s: Sessao, n: int) -> str:
    """A PR `n`, a vermelho: a proteção de `main` bloqueia-a e o `gh pr merge --squash` sem `--admin` recusa-a.

    Primeiro espera que o GitHub a dê como bloqueada: o `gh` só recusa se vir o bloqueio, e com
    `enforce_admins: false` (proteger_main.sh) a API deixaria um administrador fundi-la. Devolve a recusa do `gh`.
    """
    s.esperar(f"a PR #{n}, a vermelho, não ficou bloqueada pela proteção de main (mergeable_state «blocked»)",
              lambda: s.pr(n).get("mergeable_state") == "blocked" or None)
    s.passo(f"gh pr merge --squash (sem --admin) da PR #{n}, a vermelho")
    r = s.gh.correr("pr", "merge", str(n), "--repo", s.repo, "--squash", falhar=False)
    pr = s.pr(n)
    if r.codigo == 0 or pr.get("merged") or pr.get("state") != "open":
        raise Falha(f"o `gh pr merge --squash` (sem --admin) fundiu ou fechou a PR #{n}, que estava a vermelho")
    return _resumo(r.erro or r.saida, 160)


def v5_comandos(s: Sessao) -> str:
    restos = restos_da_verificacao(s.lotes_abertos())
    for n, codigos in restos.items():  # o que uma execução interrompida deixou rejeitado (o lote estaria vermelho)
        s.comando(n, f"/repor {' '.join(codigos)}")
    escolha = lote_para_comandos(s.lotes_abertos())
    if escolha is None:
        raise Falha("nenhuma PR de lote aberta tem um código pai e os seus filhos (o lote das tabelas novas abre com "
                    "o Merge da PR estrutural, na verificação 4)")
    n, folha, pai_ = escolha
    s.partilhado["lote"] = (n, folha)

    def confere(texto: str, codigo: str, **esperado) -> dict:
        pr = s.comando(n, texto)
        if pr.get("state") != "open":
            raise Falha(f"a PR #{n} fechou depois de «{texto}»")
        r = registo_confiavel(pr)
        i = next((i for i in r.itens if i.codigo == codigo), None) if r else None
        if i is None:
            raise Falha(f"o registo da PR #{n} já não tem a proposta {codigo}")
        diferente = _diferencas(i, esperado)
        if diferente:
            raise Falha(f"depois de «{texto}», a proposta {codigo} da PR #{n} tem {diferente}")
        return pr

    confere(f"/rejeitar {folha} — {MOTIVO}", folha, estado="rejeitada", motivo=MOTIVO, decidido_por=s.admin)
    pr = confere(f"/repor {folha}", folha, estado="proposta", motivo="", decidido_por="")
    para = next(i.para for i in registo_confiavel(pr).itens if i.codigo == folha)
    novo = para[:-len(SUFIXO_ALTERAR)] if para.endswith(SUFIXO_ALTERAR) else para + SUFIXO_ALTERAR
    confere(f"/alterar {folha} = {novo}", folha, estado="alterada", para=novo, decidido_por=s.admin)
    confere("/atualizar", folha, estado="alterada", para=novo, decidido_por=s.admin)

    # sem o pai, os filhos ficam sem código-pai: o próprio comando reconstrói o ramo e põe o `validar` vermelho
    def vermelho_e_recusado() -> tuple[dict, dict, str]:
        confere(f"/rejeitar {pai_} — {MOTIVO}", pai_, estado="rejeitada", motivo=MOTIVO, decidido_por=s.admin)
        vermelha, estado = s.esperar_vermelho(n)
        if not (estado.get("description") or "").startswith("[pai-inexistente] "):
            raise Falha(f"o `validar` vermelho da PR #{n} não é o de um código sem pai: "
                        f"«{estado.get('description')}»")
        recusa = recusa_merge_sem_admin(s, n)
        confere(f"/repor {pai_}", pai_, estado="proposta", motivo="", decidido_por="")
        return vermelha, estado, recusa

    def repor_pai() -> str:  # sem isto, o lote ficaria vermelho e as execuções seguintes falhariam
        s.comando(n, f"/repor {pai_}")
        return f"/repor {pai_} na PR #{n}"
    vermelha, estado, recusa = com_limpeza(vermelho_e_recusado, repor_pai)
    s.esperar_verde(n, cabeca_antiga=vermelha["head"]["sha"])
    nota_restos = "".join(f"; repostas antes {', '.join(c)} na PR #{k}, deixadas por uma execução anterior"
                          for k, c in restos.items())
    return (f"PR de lote #{n}: {folha} rejeitada, reposta, alterada para «{novo}» e mantida por /atualizar "
            f"(👍 do bot a cada comando); /rejeitar {pai_} pôs o lote a vermelho («{estado.get('description')}») "
            f"e o gh pr merge --squash sem --admin foi recusado («{recusa}»); /repor {pai_} voltou a pô-lo verde"
            f"{nota_restos}")


def v6_outra_conta(s: Sessao) -> str:
    outra, login = s.segunda_conta()
    lotes = s.lotes_abertos()
    lote = s.partilhado.get("lote")
    if lote is None or lote[0] not in lotes:
        lote = next(((n, _folhas(r)[0]) for n, (_, r) in lotes.items() if _folhas(r)), None)
    if lote is None:
        raise Falha("não há nenhuma PR de lote aberta com propostas ativas")
    n, codigo = lote
    antes = registo_confiavel(s.pr(n))
    texto = f"/rejeitar {codigo} — {MOTIVO} (outra conta)"
    comentario, _ = s.com_bot(f"{login} comenta «{texto}» na PR #{n}", lambda: s.comentar(n, texto, outra))
    s.esperar(f"o bot não respondeu «{_SO_ADMINS}» ao comando de {login} na PR #{n}",
              lambda: _SO_ADMINS in s.comentarios_do_bot(n, desde=comentario["created_at"]))
    if registo_confiavel(s.pr(n)) != antes:
        raise Falha(f"o comando de {login} alterou o registo da PR #{n}")
    if s.reagiu(comentario["id"]):
        raise Falha(f"o bot reagiu com 👍 ao comando de {login} na PR #{n}")
    return f"comando de {login} na PR de lote #{n} recusado com «{_SO_ADMINS}»; o registo não mudou"


def _fundir_par(s: Sessao, primeiro: int, segundo: int, lotes: dict[int, Registo]) -> None:
    """Merge de `primeiro` e depois de `segundo`, que o bot tem de reconstruir sobre a `main` nova, sem conflitos."""
    s.esperar_bot_parado()
    cabeca = s.pr(segundo)["head"]["sha"]
    s.fundir(primeiro)
    s.partilhado.setdefault("aceites", []).extend(_aceites(lotes[primeiro]))
    s.fundir(segundo, cabeca_antiga=cabeca)
    s.partilhado["aceites"].extend(_aceites(lotes[segundo]))
    main = s.dados()
    for n in (primeiro, segundo):
        for i in _ativos(lotes[n]):
            t = main.termo(i.codigo)
            if t is None or t.titulo_pt != i.para:
                raise Falha(f"depois do Merge, main não tem a proposta da PR #{n}: {i.codigo} «{i.para}»")


def v7_lotes_adjacentes(s: Sessao) -> str:
    s.esperar_bot_parado()
    abertos = s.lotes_abertos()
    vermelhos = [n for n, (pr, _) in abertos.items() if (s.validar(pr["head"]["sha"]) or {}).get("state") == "failure"]
    reservado = (s.partilhado.get("lote") or (None,))[0]  # o lote dos comandos fica para as próximas execuções
    lotes = {n: r for n, (_, r) in abertos.items() if n != reservado and n not in vermelhos}
    pares = escolher_pares(pares_adjacentes(s.dados(), lotes))
    if not pares:
        raise Falha("não há duas PRs de lote abertas com propostas em linhas adjacentes do mesmo ficheiro")
    feitos = []
    for k, (a, b) in enumerate(pares):
        primeiro, segundo = (a, b) if k == 0 else (b, a)  # o 1.º par pela ordem das linhas, o 2.º ao contrário
        _fundir_par(s, primeiro, segundo, lotes)
        feitos.append(f"#{primeiro} e depois #{segundo} ({'linha de cima' if k == 0 else 'linha de baixo'} primeiro)")
    notas = [f"Merge sem conflitos de {' e de '.join(feitos)}"]
    if len(pares) == 1:
        notas.append("só havia um par de lotes adjacentes: verificada só uma ordem")
    return "; ".join(notas)


def _commit_da_tag(s: Sessao, tag: str) -> str:
    objeto = s.gh.api(f"repos/{s.repo}/git/ref/tags/{tag}")["object"]
    while objeto.get("type") == "tag":
        objeto = s.gh.api(f"repos/{s.repo}/git/tags/{objeto['sha']}")["object"]
    return objeto["sha"]


def _descarregar(s: Sessao, asset: dict) -> str:
    return s.gh.api(f"repos/{s.repo}/releases/assets/{asset['id']}", cabecalho="Accept: application/octet-stream",
                    bruto=True)


def _aceites_no_changelog(s: Sessao, asset: dict) -> str:
    """§9.6: o changelog lista cada alteração fundida nesta execução (verificações 1, 3 e 7) com quem a propôs."""
    aceites = s.partilhado.get("aceites") or []
    if not aceites:
        return f"changelog não verificado: nenhuma alteração foi fundida nesta execução antes da {s.versao}"
    em_falta = em_falta_no_changelog(_descarregar(s, asset), aceites)
    if em_falta:
        raise Falha(f"o {asset['name']} não lista as alterações aceites como devia: {'; '.join(em_falta)}")
    return (f"o {asset['name']} lista as {len(aceites)} alterações aceites nesta execução "
            f"({', '.join(c for c, _, _ in aceites)}) com quem as propôs")


def _adicionado_na_versao(s: Sessao, pr: dict) -> tuple[str, str] | None:
    """§9.6: a PR de versão preenche o `adicionado` do código novo aceite na verificação 3 com o mês da publicação.

    Devolve `(código, adicionado)`, ou `None` se nenhum código novo foi aceite nesta execução."""
    codigo = s.partilhado.get("novo")
    if codigo is None:
        return None
    termo = s.dados(pr["head"]["sha"]).termo(codigo)
    meses = meses_de_publicacao(pr["created_at"], datetime.now(timezone.utc).date())
    if termo is None or termo.adicionado not in meses:
        raise Falha(f"a PR #{pr['number']} não preenche o «adicionado» de {codigo} com o mês da publicação "
                    f"({' ou '.join(sorted(meses))}): {termo.adicionado if termo else 'o código não existe'!r}")
    return codigo, termo.adicionado


def _adicionado_publicado(s: Sessao, asset: dict, adicionado: tuple[str, str]) -> None:
    """O CSV da release dá ao código novo o «Titulo Uniclass» de um termo nacional, com o `adicionado`."""
    codigo, mes = adicionado
    linha = linha_publicada(_descarregar(s, asset), codigo)
    esperado = f"{MARCADOR}{mes}"
    if linha is None or not (linha.get("Titulo Uniclass") or "").startswith(esperado):
        raise Falha(f"o {asset['name']} não dá a {codigo} o «Titulo Uniclass» «{esperado} (…)»: {linha}")


def v8_publicar(s: Sessao) -> str:
    v, tag = s.versao, f"v{s.versao}"
    if s.gh.api(f"repos/{s.repo}/git/ref/tags/{tag}", ok404=True) is not None:
        raise Falha(f"a tag {tag} já existe: escolha uma versão nova com --versao")
    s.despachar({"acao": "publicar", "versao": v, "notas": NOTAS})
    ramo = ramo_versao(v)
    pr = s.esperar(f"o bot não abriu a PR do ramo {ramo}", lambda: s.pr_do_bot(ramo, "open"))
    n = pr["number"]
    r = registo_confiavel(pr)
    if pr["title"] != f"Versão {v}" or r is None or r.tipo != "versao" or r.versao != v:
        raise Falha(f"a PR #{n} tem o título «{pr['title']}» e o registo {r}")
    if not {ROTULO_VERSAO, ROTULO_ESTRUTURAL} <= _rotulos(pr):
        raise Falha(f"a PR #{n} tem as etiquetas {sorted(_rotulos(pr))}")
    corpo = pr.get("body") or ""
    if f"Versão {v} - " not in corpo or "(pré-visualização)" not in corpo:
        raise Falha(f"a PR #{n} não mostra a entrada do histórico da versão {v} e a pré-visualização das "
                    "alterações")
    ficheiros = {f["filename"] for f in s.gh.lista(f"repos/{s.repo}/pulls/{n}/files?per_page=100")}
    if not {"HISTORICO.md", "VERSAO"} <= ficheiros:
        raise Falha(f"a PR #{n} não altera o HISTORICO.md e o VERSAO: {sorted(ficheiros)}")
    adicionado = _adicionado_na_versao(s, pr)
    fundida = s.fundir(n)
    release = s.esperar(f"depois do Merge da PR #{n}, não apareceu a release publicada da tag {tag}",
                        lambda: s.gh.api(f"repos/{s.repo}/releases/tags/{tag}", ok404=True))
    commit = _commit_da_tag(s, tag)
    if commit != fundida.get("merge_commit_sha"):
        raise Falha(f"a tag {tag} aponta para {commit}, não para o commit da fusão da PR #{n} "
                    f"({fundida.get('merge_commit_sha')})")
    esperados = {f"Tabelas.SECClasS.V{v}.xlsx", f"Tabelas.SECClasS.V{v}.csv", f"Alteracoes.V{v}.md",
                 f"Alteracoes.V{v}.xlsx"}
    assets = release.get("assets") or []
    enviados = {a["name"] for a in assets if a.get("state") == "uploaded"}
    if release.get("draft") or len(assets) != 4 or enviados != esperados:
        raise Falha(f"a release {tag} tem os ficheiros {sorted(a['name'] for a in assets)} em vez de "
                    f"{sorted(esperados)}")
    por_nome = {a["name"]: a for a in assets}
    changelog = _aceites_no_changelog(s, por_nome[f"Alteracoes.V{v}.md"])
    if adicionado is None:
        nota_adicionado = "«adicionado» não verificado: nenhum código novo foi aceite nesta execução (verificação 3)"
    else:
        _adicionado_publicado(s, por_nome[f"Tabelas.SECClasS.V{v}.csv"], adicionado)
        nota_adicionado = (f"«adicionado» de {adicionado[0]} = «{adicionado[1]}» na PR e no "
                           f"Tabelas.SECClasS.V{v}.csv")
    return (f"PR #{n} «Versão {v}» fundida; tag {tag} no commit da fusão e release com os 4 ficheiros; "
            f"{nota_adicionado}; {changelog}")


def _ramo_no_fork(s: Sessao, outra: Gh, login: str, sufixo: str = "") -> tuple[str, str, str]:
    """Um fork da segunda conta, igual a `main`, com um ramo novo; devolve `(fork, ramo, sha de main)`."""
    fork = outra.api(f"repos/{s.repo}/forks", "POST", {"default_branch_only": True})["full_name"]

    def main_do_fork() -> str | None:
        ref = outra.api(f"repos/{fork}/git/ref/heads/main", ok404=True)  # o fork pode estar ainda a ser criado
        return ref["object"]["sha"] if ref else None
    s.esperar(f"o fork {fork} de {login} não ficou disponível", main_do_fork)
    outra.api(f"repos/{fork}/merge-upstream", "POST", {"branch": "main"})
    sha = s.gh.api(f"repos/{s.repo}/git/ref/heads/main")["object"]["sha"]
    s.esperar(f"o fork {fork} não ficou igual a main", lambda: main_do_fork() == sha or None)
    ramo = f"verificacao-{time.strftime('%Y%m%d-%H%M%S')}{sufixo}"
    outra.api(f"repos/{fork}/git/refs", "POST", {"ref": f"refs/heads/{ramo}", "sha": sha})
    return fork, ramo, sha


def _pr_de_fork(s: Sessao, outra: Gh, login: str, titulo: Callable[[str], str], sufixo: str = "") -> tuple[dict, str]:
    """A segunda conta muda o título PT de `CODIGO_FORK` para `titulo(atual)` num ramo novo do seu fork e abre uma
    PR para `main`; devolve `(PR, título atual)`, depois de o bot tratar a abertura."""
    fork, ramo, _ = _ramo_no_fork(s, outra, login, sufixo)
    caminho = f"tabelas/{prefixo_de(CODIGO_FORK)}.csv"
    ficheiro = conteudo(outra, fork, caminho, ramo)
    if ficheiro is None:
        raise Falha(f"o ramo {ramo} de {fork} não tem {caminho}")
    texto, blob = ficheiro
    termos = _termos_de_csv(texto)
    atual = next((t for t in termos if t.codigo == CODIGO_FORK), None)
    if atual is None:
        raise Falha(f"o código {CODIGO_FORK} não existe em {caminho}")
    novo = titulo(atual.titulo_pt)
    alterado = _csv_de_termos([replace(t, titulo_pt=novo) if t.codigo == CODIGO_FORK else t for t in termos])
    s.passo(f"{login} muda o título de {CODIGO_FORK} para «{novo}» no ramo {ramo} de {fork}")
    outra.api(f"repos/{fork}/contents/{caminho}", "PUT",
              {"message": f"Corrige o título de {CODIGO_FORK}", "branch": ramo, "sha": blob,
               "content": base64.b64encode(alterado.encode("utf-8")).decode("ascii")})
    dados = {"title": f"Corrige o título de {CODIGO_FORK}", "head": f"{login}:{ramo}", "base": "main",
             "body": f"PR feita à mão ({MOTIVO})."}
    pr, _ = s.com_bot(f"{login} abre uma PR a partir de {fork}",
                      lambda: outra.api(f"repos/{s.repo}/pulls", "POST", dados))
    return pr, atual.titulo_pt


def _pr_invalida_explicada(s: Sessao, outra: Gh, login: str) -> str:
    """§9.7: uma PR feita à mão inválida (um espaço no fim do título) recebe a explicação do bot em português, fica
    aberta para o autor corrigir e não é convertida; a verificação fecha-a no fim (também se falhar)."""
    pr, _ = _pr_de_fork(s, outra, login, lambda atual: atual + " ", "-invalida")
    n = pr["number"]

    def fechar() -> str:
        if s.pr(n).get("state") != "open":
            return f"a PR #{n} já estava fechada"
        s.com_bot(f"a fechar a PR inválida #{n}",
                  lambda: s.gh.api(f"repos/{s.repo}/pulls/{n}", "PATCH", {"state": "closed"}))
        return f"PR #{n} fechada"

    def explicada() -> str:
        comentario = s.esperar(f"o bot não explicou os problemas da PR inválida #{n}",
                               lambda: next((c for c in s.comentarios_do_bot(n) if c.startswith(_PROBLEMAS_PR)), None))
        problema = f"[espacos] {CODIGO_FORK}:"
        if problema not in comentario:
            raise Falha(f"a explicação do bot na PR #{n} não aponta «{problema}»: «{_resumo(comentario)}»")
        if any(_CONVERTIDA.search(c) for c in s.comentarios_do_bot(n)) or s.pr_do_bot(ramo_pr(n)) is not None:
            raise Falha(f"a PR inválida #{n} foi convertida numa sugestão do bot")
        if s.pr(n).get("state") != "open":
            raise Falha(f"a PR inválida #{n} foi fechada pelo bot em vez de ficar aberta para o autor a corrigir")
        return f"a PR inválida #{n} recebeu a explicação «{problema} …» em português e não foi convertida"
    nota = com_limpeza(explicada, fechar)
    return f"{nota}; {fechar()}"


def v9_pr_de_fork(s: Sessao) -> str:
    outra, login = s.segunda_conta()
    pr, de = _pr_de_fork(s, outra, login, lambda atual: outro_titulo(TITULOS_FORK, atual))
    novo = outro_titulo(TITULOS_FORK, de)
    n, sha = pr["number"], pr["head"]["sha"]

    def convertida():
        for c in s.comentarios_do_bot(n):
            if c.startswith(_PROBLEMAS_PR) or c.startswith(_OUTROS_FICHEIROS):
                raise Falha(f"o bot recusou a PR #{n}: «{_resumo(c)}»")
            achado = _CONVERTIDA.search(c)
            if achado and s.pr(n).get("state") == "closed":
                return int(achado.group(1))
        return None
    m = s.esperar(f"o bot não converteu nem fechou a PR #{n}", convertida)
    if s.pr(n).get("merged"):
        raise Falha(f"a PR feita à mão #{n} foi fundida")
    sugestao = s.esperar_verde(m)
    if sugestao["head"]["ref"] != ramo_pr(n) or not pr_confiavel(sugestao):
        raise Falha(f"a PR #{m} não é uma PR do bot no ramo {ramo_pr(n)}")
    titulo = f"Sugestão (PR #{n}) · 1 alteração"
    if sugestao["title"] != titulo or not {ROTULO_SUGESTAO, _ROTULO_TITULO} <= _rotulos(sugestao):
        raise Falha(f"a PR #{m} tem o título «{sugestao['title']}» e as etiquetas {sorted(_rotulos(sugestao))}")
    r = registo_confiavel(sugestao)
    if r is None or r.tipo != "manual" or r.pr_origem != n or len(r.itens) != 1:
        raise Falha(f"o registo da PR #{m} não é o de uma sugestão da PR #{n}: {r}")
    diferente = _diferencas(r.itens[0], {"tipo": "titulo", "codigo": CODIGO_FORK, "de": de,
                                         "para": novo, "autor": login, "estado": "proposta"})
    if diferente:
        raise Falha(f"o registo da PR #{m} tem {diferente}")

    def final():
        return next((e for e in s.estados_do_workflow(sha) if e.get("state") != "pending"), None)
    estado = s.esperar(f"o workflow de validação não publicou o estado `validar` na PR #{n}", final)
    if estado.get("state") != "success":
        raise Falha(f"o workflow de validação pôs o `validar` da PR #{n} a «{estado.get('state')}»: "
                    f"{estado.get('description')}")
    invalida = _pr_invalida_explicada(s, outra, login)
    return f"PR #{n} de {login} (com o `validar` verde do workflow) convertida na PR do bot #{m} e fechada; {invalida}"


LIMITE_SITE = 600.0  # o Pages demora a publicar: 10 minutos, não os 5 do costume


def _json_do_site(s: Sessao, url: str) -> dict | None:
    """O JSON de `url` com uma consulta que evita a cache; `None` se o site ainda não responde ou não é JSON."""
    try:
        valor = json.loads(s.ler_url(f"{url}?t={int(time.time())}"))
    # HTTPError é um URLError; o JSON estragado é um ValueError; uma resposta cortada a meio (o Pages a
    # publicar) é um HTTPException, como o IncompleteRead: em todos, volta a tentar-se
    except (OSError, URLError, ValueError, http.client.HTTPException):
        return None
    return valor if isinstance(valor, dict) else None


def v10_site(s: Sessao) -> str:
    v, tag = s.versao, f"v{s.versao}"
    if s.gh.api(f"repos/{s.repo}/git/ref/tags/{tag}", ok404=True) is None:
        raise Falha(f"a tag {tag} não existe: esta verificação precisa da 8")
    pages = s.gh.api(f"repos/{s.repo}/pages", ok404=True)
    if pages is None:
        raise Falha("o GitHub Pages não está ativo: corra o configurar_github.sh com «public»")
    release = s.gh.api(f"repos/{s.repo}/releases/tags/{tag}")

    def concluida() -> dict | None:
        execucoes = s.gh.api(f"repos/{s.repo}/actions/workflows/site.yml/runs"
                             "?event=workflow_dispatch&per_page=20")["workflow_runs"]
        desta = [r for r in execucoes if r["created_at"] >= release["created_at"]]  # ISO em UTC: a ordem é a do tempo
        if not desta:
            return None
        run = max(desta, key=lambda r: r["created_at"])
        if run["status"] != "completed":
            return None
        if run["conclusion"] != "success":
            raise Falha(f"a execução do site.yml terminou com «{run['conclusion']}»: {run['html_url']}")
        return run

    run = s.esperar(f"depois da publicação da {tag}, o bot não pediu (ou não concluiu) a reconstrução do site",
                    concluida, limite=LIMITE_SITE)
    base = pages["html_url"].rstrip("/") + "/"
    s.esperar(f"o site não serve a versão {v} no manifesto",
              lambda: (_json_do_site(s, base + "dados/manifesto.json") or {}).get("atual") == v, limite=LIMITE_SITE)
    termos = (_json_do_site(s, f"{base}dados/{v}.json") or {}).get("termos")
    if not termos:
        raise Falha(f"o ficheiro dados/{v}.json do site não tem termos")
    return f"execução {run['html_url']} concluída; o site serve a versão {v} com {len(termos)} termos"


def verificacoes(versao: str) -> list[tuple[str, Callable[[Sessao], str]]]:
    return [
        ("Sugestão «alterar título» válida: PR do bot com uma linha alterada e `validar` verde (o `verificar` do "
         "workflow ignorado); o Merge fecha a issue como concluída e desatualiza outra sugestão do mesmo código",
         v1_titulo_valido),
        (f"Sugestão inválida (código {CODIGO_INEXISTENTE}): comentário em português, etiqueta "
         f"«{ROTULO_INVALIDA}» e nenhuma PR", v2_codigo_inexistente),
        (f"«Novo código» sem código pai ({CODIGO_SEM_PAI}): rejeitado; com o código pai ({PAI_NOVO}_9x): PR do bot "
         "e Merge", v3_novo_codigo),
        ("Importação da revisão (acao: importar): PR estrutural, issue de acompanhamento e PRs de lote",
         v4_importar),
        ("Comandos /rejeitar, /repor, /alterar e /atualizar num lote: o registo muda em conformidade; com um código "
         "pai rejeitado, o lote fica a vermelho e o Merge sem --admin é recusado", v5_comandos),
        ("Comando de uma segunda conta (--outra-conta) num lote: recusado", v6_outra_conta),
        ("Merge de dois lotes com linhas adjacentes, por qualquer ordem: sem conflitos", v7_lotes_adjacentes),
        (f"Publicar a versão {versao}: PR «Versão {versao}» com o «adicionado» do código novo; o Merge cria a tag "
         f"v{versao} e a release com 4 ficheiros, e o changelog lista cada alteração aceite com quem a propôs",
         v8_publicar),
        ("PR feita à mão a partir de um fork (--outra-conta): a válida é convertida numa sugestão do bot; a inválida "
         "recebe a explicação em português", v9_pr_de_fork),
        (f"Site: depois da versão {versao}, o bot pede a reconstrução e o site serve os dados da nova versão",
         v10_site),
    ]


# ---- execução ---------------------------------------------------------------------------------------

def executar(s: Sessao | None, lista: list[tuple[str, Callable[[Sessao], str]]]) -> int:
    """Corre as verificações por ordem (uma falha não impede as seguintes); 1 se alguma falhar."""
    falhas = ignoradas = 0
    for k, (titulo, verificar) in enumerate(lista, start=1):
        print(f"\n[{k}/{len(lista)}] {titulo}", flush=True)
        try:
            nota = verificar(s)
        except Ignorada as e:
            ignoradas += 1
            print(f"      IGNORADA: {e} (não conta como falha)", flush=True)
        except (Falha, ErroGh) as e:
            falhas += 1
            print(f"      FALHOU: {e}", flush=True)
        except Exception as e:
            falhas += 1
            print(f"      FALHOU: erro inesperado: {e!r}", flush=True)
            traceback.print_exc(file=sys.stderr)
        else:
            print(f"      OK: {nota}" if nota else "      OK", flush=True)
    ok = len(lista) - falhas - ignoradas
    print(f"\nResultado: {ok} OK, {falhas} {'falhou' if falhas == 1 else 'falharam'}, "
          f"{ignoradas} {'ignorada' if ignoradas == 1 else 'ignoradas'}.")
    return 1 if falhas else 0


def main(argv: list[str] | None = None, correr: Correr = correr_gh, esperas: Esperas | None = None) -> int:
    ap = argparse.ArgumentParser(prog="secclass.e2e", description="Verificação ponta a ponta num repositório de "
                                 "teste do GitHub (com os dados fictícios), através do gh.")
    ap.add_argument("repo", metavar="dono/repositório")
    ap.add_argument("--dry-run", action="store_true",
                    help="só lista as verificações, sem executar nenhum comando gh")
    ap.add_argument("--outra-conta", metavar="VARIÁVEL",
                    help="variável de ambiente com o token (clássico, com o âmbito public_repo) de uma segunda "
                         "conta do GitHub sem permissões no repositório (verificações 6 e 9; sem ela, são ignoradas)")
    ap.add_argument("--versao", default="2.1", help="a versão a publicar na verificação 8 (por omissão, 2.1)")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo):
        ap.error(f"o repositório tem de ser dono/nome, não «{a.repo}»")
    try:
        numeros_versao(a.versao)
    except ValueError as e:
        ap.error(str(e))
    lista = verificacoes(a.versao)

    if a.dry_run:
        print(f"Verificação ponta a ponta de {a.repo}: simulação (--dry-run), sem executar nenhum comando gh.")
        print("Verificações, por ordem:")
        for k, (titulo, _) in enumerate(lista, start=1):
            print(f"  {k}. {titulo}")
        if not a.outra_conta:
            print("Sem --outra-conta, as verificações 6 e 9 são ignoradas (não contam como falhas).")
        return 0

    outra = None
    if a.outra_conta:
        token = os.environ.get(a.outra_conta, "").strip()
        if not token:
            print(f"A variável de ambiente {a.outra_conta} (--outra-conta) não existe ou está vazia.",
                  file=sys.stderr)
            return 2
        outra = Gh(a.repo, correr, token)
    gh = Gh(a.repo, correr)
    try:
        admin = gh.api("user")["login"]
        introducao = (conteudo(gh, a.repo, "tabelas/introducao.md", "main") or ("",))[0]
    except ErroGh as e:
        print(f"Não foi possível usar o gh com o repositório {a.repo} (tem sessão iniciada? `gh auth login`): {e}",
              file=sys.stderr)
        return 2
    if MARCA_FICTICIA not in introducao:
        print(f"O repositório {a.repo} não tem os dados fictícios (falta «{MARCA_FICTICIA}» em "
              "tabelas/introducao.md). A verificação ponta a ponta cria issues, faz Merge de PRs e publica uma "
              "versão: só corre num repositório de teste montado com "
              "`python -m secclass.montar <pasta> --ficticio`.",
              file=sys.stderr)
        return 2
    print(f"Verificação ponta a ponta de {a.repo}, como {admin}. Cria issues e PRs, faz Merge de PRs e publica "
          f"a versão {a.versao}; cada espera tem um limite de {(esperas or Esperas()).limite / 60:g} min.")
    return executar(Sessao(gh, admin, a.versao, esperas or Esperas(), outra), lista)


if __name__ == "__main__":
    sys.exit(main())
