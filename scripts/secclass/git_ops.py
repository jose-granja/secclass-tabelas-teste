"""Operações git sem checkout da árvore de trabalho: leitura em refs, ramos de sugestão, etiquetas."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from secclass.dados import Dados, dados_de_ficheiros

IDENTIDADE_BOT = [
    "-c", "user.name=github-actions[bot]",
    "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
]

# os ramos das PRs do bot (o bot põe ele próprio o estado `validar` dos commits nas suas pontas)
RAMOS_DO_BOT = ("sugestao/", "revisao/", "versao/")


class ErroGit(Exception):
    pass


class RepoGit:
    def __init__(self, raiz: Path | str, remoto: str = "origin"):
        self.raiz = Path(raiz)
        self.remoto = remoto

    # ---- base ----
    def _git(self, *args: str, cwd: Path | None = None, bot: bool = False) -> str:
        cmd = ["git", *(IDENTIDADE_BOT if bot else []), *args]
        try:
            r = subprocess.run(cmd, cwd=cwd or self.raiz, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            raise ErroGit(f"git {' '.join(args)} falhou ({e.returncode}): {(e.stderr or '').strip()}") from e
        return r.stdout

    def buscar(self) -> None:
        self._git("fetch", "--prune", "--tags", "--force", self.remoto)

    def sha(self, ref: str) -> str:
        return self._git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()

    def merge_base(self, a: str, b: str) -> str:
        return self._git("merge-base", a, b).strip()

    def ramos_em(self, sha: str, prefixos: tuple[str, ...]) -> list[str]:
        """Os ramos da origem (`refs/remotes/<remoto>/<prefixo>…`) cuja ponta é o commit `sha`."""
        padroes = [f"refs/remotes/{self.remoto}/{p.rstrip('/')}" for p in prefixos]
        return self._git("for-each-ref", "--format=%(refname)", f"--points-at={sha}", *padroes).split()

    def buscar_pr(self, n: int) -> str:
        """Traz a cabeça da PR `n` (`refs/pull/<n>/head` na origem) para `refs/secclass/pr-<n>` e devolve o sha.

        Só objetos git: nada é extraído para a árvore de trabalho nem executado.
        """
        local = f"refs/secclass/pr-{n}"
        self._git("fetch", "--no-tags", "--force", self.remoto, f"+refs/pull/{n}/head:{local}")
        return self.sha(local)

    # ---- leitura ----
    def _bytes(self, ref: str, caminho: str) -> bytes | None:
        try:
            r = subprocess.run(["git", "show", f"{ref}:{caminho}"], cwd=self.raiz,
                               check=True, capture_output=True)
        except subprocess.CalledProcessError:
            return None
        return r.stdout

    def _mostrar(self, ref: str, caminho: str) -> str | None:
        dados = self._bytes(ref, caminho)
        return None if dados is None else dados.decode("utf-8")

    def ler_dados(self, ref: str) -> Dados:
        return dados_de_ficheiros(lambda caminho: self._mostrar(ref, caminho))

    def ler_ficheiros(self, ref: str, pasta: str = "tabelas/") -> dict[str, str | bytes]:
        """Caminho → texto de cada ficheiro de `pasta` em `ref`.

        Um ficheiro que não esteja em UTF-8 (p. ex. um CSV gravado pelo Excel em Windows-1252) vem
        em `bytes`, sem rebentar, para `validar_ficheiros` o apontar.
        """
        nomes = self._git("ls-tree", "-r", "--name-only", "-z", ref, "--", pasta).split("\0")
        resultado: dict[str, str | bytes] = {}
        for nome in filter(None, nomes):
            dados = self._bytes(ref, nome)
            if dados is None:
                continue
            try:
                resultado[nome] = dados.decode("utf-8")
            except UnicodeDecodeError:
                resultado[nome] = dados
        return resultado

    def ficheiros_alterados(self, base: str, ref: str) -> list[str]:
        saida = self._git("diff", "--name-only", "--no-renames", "-z", base, ref)
        return [n for n in saida.split("\0") if n]

    # ---- escrita ----
    def escrever_ramo(self, ramo: str, base: str, ficheiros: dict[str, str], mensagem: str) -> str | None:
        tmp = Path(tempfile.mkdtemp(prefix="secclass-wt-"))
        arvore = tmp / "wt"
        try:
            self._git("worktree", "add", "--detach", str(arvore), base)
            shutil.rmtree(arvore / "tabelas", ignore_errors=True)
            for rel, texto in ficheiros.items():
                destino = arvore / rel
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(texto.encode("utf-8"))
            self._git("add", "-A", cwd=arvore)
            nova = self._git("write-tree", cwd=arvore).strip()
            if nova == self._git("rev-parse", f"{base}^{{tree}}").strip():
                return None
            igual = self._commit_igual(ramo, self.sha(base), nova, mensagem)
            if igual is not None:
                return igual
            self._git("commit", "-m", mensagem, cwd=arvore, bot=True)
            sha = self._git("rev-parse", "HEAD", cwd=arvore).strip()
            self._git("push", "--force", self.remoto, f"HEAD:refs/heads/{ramo}", cwd=arvore)
            return sha
        finally:
            try:
                self._git("worktree", "remove", "--force", str(arvore))
            except ErroGit:
                pass
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                self._git("worktree", "prune")
            except ErroGit:
                pass

    def _commit_igual(self, ramo: str, pai: str, arvore: str, mensagem: str) -> str | None:
        """O commit atual de `ramo` na origem, se já for exatamente o que se ia escrever (um só commit sobre
        `pai`, com a mesma árvore e a mesma mensagem); assim, refazer um ramo sem mudanças não reescreve nada."""
        try:
            atual = self.sha(f"refs/remotes/{self.remoto}/{ramo}")
        except ErroGit:
            return None
        pais, arv = self._git("log", "-1", "--format=%P%n%T", atual).splitlines()[:2]
        if pais.strip() != pai or arv.strip() != arvore:
            return None
        if self._git("log", "-1", "--format=%B", atual).strip() != mensagem.strip():
            return None
        return atual

    def apagar_ramo(self, ramo: str) -> None:
        self._git("push", self.remoto, "--delete", f"refs/heads/{ramo}")

    # ---- etiquetas ----
    def tags_versao(self) -> list[str]:
        """As etiquetas `v*`, da versão mais recente para a mais antiga."""
        return self._git("tag", "-l", "v*", "--sort=-v:refname").split()

    def ultima_tag(self) -> str | None:
        tags = self.tags_versao()
        return tags[0] if tags else None

    def data_tag(self, tag: str) -> str:
        return self._git("log", "-1", "--format=%cI", f"{tag}^{{commit}}").strip()

    def etiquetar(self, tag: str, ref: str, mensagem: str) -> None:
        self._git("tag", "-a", tag, "-m", mensagem, ref, bot=True)
        self._git("push", self.remoto, f"refs/tags/{tag}")
