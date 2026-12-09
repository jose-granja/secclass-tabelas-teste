"""GitHub falso em memória: mesmas assinaturas que `secclass.github_api.GitHub`."""
from __future__ import annotations

import copy
from pathlib import Path


class FalsoGitHub:
    def __init__(self):
        self.prs: dict[int, dict] = {}
        self.issues: dict[int, dict] = {}
        self.comentarios: list[dict] = []
        self.reacoes: list[tuple[int, str]] = []
        self.estados: dict[str, tuple[str, str]] = {}
        self.releases: list[dict] = []
        self.permissoes: dict[str, str] = {}
        self.chamadas: list[tuple[str, tuple, dict]] = []
        self.repo = "dono/secclass"
        self.falha_despacho: Exception | None = None  # se definida, o próximo despacho levanta-a (uma vez)
        self._proximo = 0
        self._ficheiros = 0

    def _regista(self, nome, args, kwargs):
        self.chamadas.append((nome, args, kwargs))

    def _novo_numero(self) -> int:
        self._proximo += 1
        return self._proximo

    def _item(self, n: int) -> dict:
        return self.prs[n] if n in self.prs else self.issues[n]

    # ---- PRs ----
    def criar_pr(self, titulo, ramo, corpo, base="main"):
        self._regista("criar_pr", (titulo, ramo, corpo), {"base": base})
        n = self._novo_numero()
        # como as PRs do bot: autor `github-actions[bot]`, ramo neste mesmo repositório
        self.prs[n] = {"number": n, "title": titulo, "body": corpo,
                       "head": {"ref": ramo, "sha": f"sha-{n}", "repo": {"full_name": self.repo}},
                       "base": {"ref": base, "repo": {"full_name": self.repo}},
                       "state": "open", "merged": False, "merged_at": None, "updated_at": None,
                       "labels": [], "user": {"login": "github-actions[bot]", "type": "Bot"},
                       "html_url": f"https://github.com/{self.repo}/pull/{n}"}
        return n

    def registar_pr(self, n, titulo, corpo, ramo, autor, autor_id, repo_cabeca=None, sha=None, base="main"):
        """Só no falso: uma PR aberta por uma pessoa (à mão ou de um fork), com a forma do payload `pull_request`."""
        self.prs[n] = {"number": n, "title": titulo, "body": corpo,
                       "head": {"ref": ramo, "sha": sha or f"sha-{n}",
                                "repo": {"full_name": repo_cabeca or self.repo}},
                       "base": {"ref": base, "repo": {"full_name": self.repo}},
                       "state": "open", "merged": False, "merged_at": None, "updated_at": None,
                       "labels": [], "user": {"login": autor, "id": autor_id, "type": "User"},
                       "html_url": f"https://github.com/{self.repo}/pull/{n}"}
        self._proximo = max(self._proximo, n)  # issues e PRs partilham a numeração
        return self.prs[n]

    def fundir_pr(self, n, por, em, sha=None):
        """Só no falso: um administrador fez *Merge* da PR `n` (como o GitHub: fechada, `merged_at`, `merged_by`,
        `merge_commit_sha`)."""
        self.prs[n].update(state="closed", merged=True, merged_at=em, updated_at=em, merged_by={"login": por},
                           merge_commit_sha=sha)

    def editar_pr(self, n, *, titulo=None, corpo=None):
        self._regista("editar_pr", (n,), {"titulo": titulo, "corpo": corpo})
        if titulo is not None:
            self.prs[n]["title"] = titulo
        if corpo is not None:
            self.prs[n]["body"] = corpo

    def fechar_pr(self, n):
        self._regista("fechar_pr", (n,), {})
        self.prs[n]["state"] = "closed"

    def obter_pr(self, n):
        self._regista("obter_pr", (n,), {})
        return self.prs[n]

    def listar_prs(self, estado="open"):
        self._regista("listar_prs", (), {"estado": estado})
        return [p for p in self.prs.values() if estado == "all" or p["state"] == estado]

    def listar_prs_fundidos_desde(self, data_iso):
        self._regista("listar_prs_fundidos_desde", (data_iso,), {})
        # como a listagem do GitHub: sem `merged_by` (só `obter_pr` o traz)
        return [{k: v for k, v in p.items() if k != "merged_by"}
                for p in self.prs.values() if p["merged_at"] and p["merged_at"] >= data_iso]

    # ---- comentários, reações, rótulos ----
    def comentar(self, n, texto):
        self._regista("comentar", (n, texto), {})
        self.comentarios.append({"id": len(self.comentarios) + 1, "numero": n, "texto": texto})

    def reagir(self, comentario_id, conteudo="+1"):
        self._regista("reagir", (comentario_id,), {"conteudo": conteudo})
        self.reacoes.append((comentario_id, conteudo))

    def rotular(self, n, rotulos):
        self._regista("rotular", (n, rotulos), {})
        item = self._item(n)
        for r in rotulos:
            if r not in [x["name"] for x in item["labels"]]:
                item["labels"].append({"name": r})

    def retirar_rotulo(self, n, rotulo):
        self._regista("retirar_rotulo", (n, rotulo), {})
        item = self._item(n)
        item["labels"] = [x for x in item["labels"] if x["name"] != rotulo]

    # ---- issues ----
    def criar_issue(self, titulo, corpo, rotulos):
        self._regista("criar_issue", (titulo, corpo, rotulos), {})
        n = self._novo_numero()
        self.issues[n] = {"number": n, "title": titulo, "body": corpo, "state": "open", "state_reason": None,
                          "labels": [{"name": r} for r in rotulos], "user": {"login": "github-actions[bot]"}}
        return n

    def registar_issue(self, n, titulo, corpo, rotulos, autor, autor_id):
        """Só no falso: uma issue aberta por alguém (formulário), com a forma do payload `issues`."""
        self.issues[n] = {"number": n, "title": titulo, "body": corpo, "state": "open", "state_reason": None,
                          "labels": [{"name": r} for r in rotulos], "user": {"login": autor, "id": autor_id},
                          "html_url": f"https://github.com/{self.repo}/issues/{n}"}
        self._proximo = max(self._proximo, n)  # issues e PRs partilham a numeração
        return self.issues[n]

    def listar_issues(self, rotulo, estado="all"):
        self._regista("listar_issues", (rotulo,), {"estado": estado})
        return [i for i in self.issues.values()
                if rotulo in [x["name"] for x in i["labels"]] and estado in ("all", i["state"])]

    def fechar_issue(self, n, razao):
        self._regista("fechar_issue", (n, razao), {})
        self.issues[n]["state"] = "closed"
        self.issues[n]["state_reason"] = razao

    # ---- permissões, estados, releases ----
    def permissao(self, utilizador):
        self._regista("permissao", (utilizador,), {})
        return self.permissoes.get(utilizador, "none")

    def estado(self, sha):
        self._regista("estado", (sha,), {})
        return self.estados.get(sha)

    def estado_commit(self, sha, estado, descricao, url=None):
        self._regista("estado_commit", (sha, estado, descricao), {})
        self.estados[sha] = (estado, descricao[:140])

    def _release(self, release_id):
        return next(r for r in self.releases if r["id"] == release_id)

    def listar_releases(self):
        self._regista("listar_releases", (), {})
        return copy.deepcopy(self.releases)

    def criar_rascunho_release(self, tag, nome, corpo):
        self._regista("criar_rascunho_release", (tag, nome, corpo), {})
        n = len(self.releases) + 1
        self.releases.append({"id": n, "tag_name": tag, "name": nome, "body": corpo, "draft": True, "assets": [],
                              "upload_url": f"https://uploads.github.com/repos/{self.repo}/releases/{n}/assets{{?name,label}}"})
        return copy.deepcopy(self.releases[-1])

    def enviar_ficheiro_release(self, release, ficheiro):
        nome = Path(ficheiro).name
        self._regista("enviar_ficheiro_release", (release["id"], nome), {})
        r = self._release(release["id"])
        if any(a["name"] == nome for a in r["assets"]):
            raise ValueError(f"422 already_exists: {nome}")  # como o GitHub
        self._ficheiros += 1
        r["assets"].append({"id": self._ficheiros, "name": nome, "state": "uploaded",
                            "size": Path(ficheiro).stat().st_size})

    def apagar_ficheiro_release(self, asset_id):
        self._regista("apagar_ficheiro_release", (asset_id,), {})
        for r in self.releases:
            r["assets"] = [a for a in r["assets"] if a["id"] != asset_id]

    def publicar_release(self, release_id):
        self._regista("publicar_release", (release_id,), {})
        self._release(release_id)["draft"] = False

    # ---- workflows ----
    def despachar_workflow(self, ficheiro, ref="main"):
        self._regista("despachar_workflow", (ficheiro, ref), {})
        if self.falha_despacho is not None:
            erro, self.falha_despacho = self.falha_despacho, None
            raise erro
