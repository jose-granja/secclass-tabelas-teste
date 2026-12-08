"""Cliente fino da API REST do GitHub."""
from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Callable, Literal

import requests

API = "https://api.github.com"
_TENTATIVAS = 3


class ErroGitHub(Exception):
    def __init__(self, status: int, metodo: str, caminho: str, mensagem: str = "", erros=None):
        self.status = status
        texto = f"GitHub {status} em {metodo} {caminho}: {mensagem}"
        if erros:
            texto += f" ({erros})"
        super().__init__(texto)


def _proximo(resposta) -> str | None:
    for parte in (resposta.headers.get("Link") or "").split(","):
        if 'rel="next"' in parte and "<" in parte:
            return parte.split("<", 1)[1].split(">", 1)[0]
    return None


class GitHub:
    def __init__(self, token: str, repo: str, *, dormir: Callable[[float], None] = time.sleep):
        self.repo = repo
        self._dormir = dormir
        self._sessao = requests.Session()
        self._cabecalhos = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    # ---- núcleo ----
    def _pedir(self, metodo: str, caminho: str, *, ok404: bool = False, **kw):
        url = caminho if caminho.startswith("http") else f"{API}{caminho}"
        cabecalhos = {**self._cabecalhos, **kw.pop("headers", {})}
        for tentativa in range(1, _TENTATIVAS + 1):
            r = self._sessao.request(metodo, url, headers=cabecalhos, timeout=30, **kw)
            espera = r.headers.get("Retry-After")
            repetir = r.status_code in (502, 503, 504) or (r.status_code in (403, 429) and espera)
            if repetir and tentativa < _TENTATIVAS:
                try:
                    segundos = min(float(espera), 60) if espera else 1 * tentativa
                except ValueError:
                    segundos = 1
                self._dormir(segundos)
                continue
            break
        if r.status_code == 404 and ok404:
            return r
        if r.status_code >= 400:
            try:
                corpo = r.json() or {}
            except Exception:
                corpo = {}
            raise ErroGitHub(r.status_code, metodo, caminho, corpo.get("message", ""), corpo.get("errors"))
        return r

    def _json(self, metodo: str, caminho: str, **kw):
        r = self._pedir(metodo, caminho, **kw)
        return r.json() if r.content else None

    def _lista(self, caminho: str, **params) -> list[dict]:
        itens: list[dict] = []
        url, p = caminho, {**params, "per_page": 100}
        while url:
            r = self._pedir("GET", url, params=p)
            itens.extend(r.json())
            url, p = _proximo(r), None
        return itens

    # ---- PRs ----
    def criar_pr(self, titulo: str, ramo: str, corpo: str, base: str = "main") -> int:
        r = self._json("POST", f"/repos/{self.repo}/pulls",
                       json={"title": titulo, "head": ramo, "base": base, "body": corpo})
        return r["number"]

    def editar_pr(self, n: int, *, titulo: str | None = None, corpo: str | None = None) -> None:
        dados = {}
        if titulo is not None:
            dados["title"] = titulo
        if corpo is not None:
            dados["body"] = corpo
        self._json("PATCH", f"/repos/{self.repo}/pulls/{n}", json=dados)

    def fechar_pr(self, n: int) -> None:
        self._json("PATCH", f"/repos/{self.repo}/pulls/{n}", json={"state": "closed"})

    def obter_pr(self, n: int) -> dict:
        return self._json("GET", f"/repos/{self.repo}/pulls/{n}")

    def listar_prs(self, estado: str = "open") -> list[dict]:
        return self._lista(f"/repos/{self.repo}/pulls", state=estado)

    def listar_prs_fundidos_desde(self, data_iso: str) -> list[dict]:
        resultado = []
        url, p = f"/repos/{self.repo}/pulls", {"state": "closed", "sort": "updated",
                                               "direction": "desc", "per_page": 100}
        while url:
            r = self._pedir("GET", url, params=p)
            parar = False
            for pr in r.json():
                if pr["updated_at"] < data_iso:
                    parar = True
                    break
                if pr.get("merged_at") and pr["merged_at"] >= data_iso:
                    resultado.append(pr)
            url, p = (None, None) if parar else (_proximo(r), None)
        return resultado

    # ---- comentários, reações, rótulos ----
    def comentar(self, n: int, texto: str) -> None:
        self._json("POST", f"/repos/{self.repo}/issues/{n}/comments", json={"body": texto})

    def reagir(self, comentario_id: int, conteudo: str = "+1") -> None:
        self._json("POST", f"/repos/{self.repo}/issues/comments/{comentario_id}/reactions",
                   json={"content": conteudo})

    def rotular(self, n: int, rotulos: list[str]) -> None:
        self._json("POST", f"/repos/{self.repo}/issues/{n}/labels", json={"labels": rotulos})

    def retirar_rotulo(self, n: int, rotulo: str) -> None:
        self._pedir("DELETE", f"/repos/{self.repo}/issues/{n}/labels/{urllib.parse.quote(rotulo, safe='')}",
                    ok404=True)

    # ---- issues ----
    def criar_issue(self, titulo: str, corpo: str, rotulos: list[str]) -> int:
        r = self._json("POST", f"/repos/{self.repo}/issues",
                       json={"title": titulo, "body": corpo, "labels": rotulos})
        return r["number"]

    def listar_issues(self, rotulo: str, estado: str = "all") -> list[dict]:
        itens = self._lista(f"/repos/{self.repo}/issues", labels=rotulo, state=estado)
        return [i for i in itens if "pull_request" not in i]

    def fechar_issue(self, n: int, razao: Literal["completed", "not_planned"]) -> None:
        self._json("PATCH", f"/repos/{self.repo}/issues/{n}",
                   json={"state": "closed", "state_reason": razao})

    # ---- permissões, estados, releases ----
    def permissao(self, utilizador: str) -> str:
        r = self._pedir("GET", f"/repos/{self.repo}/collaborators/{urllib.parse.quote(utilizador, safe='')}/permission",
                        ok404=True)
        if r.status_code == 404:
            return "none"
        return r.json()["permission"]

    def estado(self, sha: str) -> tuple[str, str] | None:
        """O último estado `validar` do commit, como `(estado, descrição)`, ou `None` se não houver."""
        r = self._json("GET", f"/repos/{self.repo}/commits/{sha}/status") or {}
        for s in r.get("statuses") or []:
            if s.get("context") == "validar":
                return s.get("state"), s.get("description") or ""
        return None

    def estado_commit(self, sha: str, estado: Literal["success", "failure", "pending"], descricao: str,
                      url: str | None = None) -> None:
        """Põe o estado `validar` do commit; `url` (opcional) é a ligação «Details» do estado."""
        corpo = {"state": estado, "description": descricao[:140], "context": "validar"}
        if url:
            corpo["target_url"] = url
        self._json("POST", f"/repos/{self.repo}/statuses/{sha}", json=corpo)

    def listar_releases(self) -> list[dict]:
        """Todas as releases, rascunhos incluídos (o endpoint por etiqueta não devolve rascunhos)."""
        return self._lista(f"/repos/{self.repo}/releases")

    def criar_rascunho_release(self, tag: str, nome: str, corpo: str) -> dict:
        """Cria a release como rascunho; só é publicada (`publicar_release`) quando tiver todos os ficheiros."""
        return self._json("POST", f"/repos/{self.repo}/releases",
                          json={"tag_name": tag, "name": nome, "body": corpo, "draft": True})

    def enviar_ficheiro_release(self, release: dict, ficheiro: Path) -> None:
        f = Path(ficheiro)
        self._json("POST", release["upload_url"].split("{", 1)[0], params={"name": f.name}, data=f.read_bytes(),
                   headers={"Content-Type": "application/octet-stream"})

    def apagar_ficheiro_release(self, asset_id: int) -> None:
        self._pedir("DELETE", f"/repos/{self.repo}/releases/assets/{asset_id}", ok404=True)

    def publicar_release(self, release_id: int) -> None:
        self._json("PATCH", f"/repos/{self.repo}/releases/{release_id}", json={"draft": False})

    # ---- workflows ----
    def despachar_workflow(self, ficheiro: str, ref: str = "main") -> None:
        """Pede a execução de um workflow com `workflow_dispatch` (a resposta é `204 No Content`)."""
        self._json("POST", f"/repos/{self.repo}/actions/workflows/{ficheiro}/dispatches", json={"ref": ref})
