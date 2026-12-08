"""Testes da página do site: `node --test` da lógica (logica.js) e verificações estáticas
de index.html, site.css, app.js e secoes.js (scripts/secclass/pagina/)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
PAGINA = RAIZ / "scripts" / "secclass" / "pagina"

# Funções de cada módulo da página que devolvem HTML já escapado; podem ser interpoladas em `innerHTML`.
AJUDANTES_HTML = {
    "app.js": (
        "htmlOpcoesVersao",
        "htmlFiguras",
        "htmlAviso",
        "htmlAbas",
        "htmlLista",
        "htmlLinha",
        "realcar",
        "htmlCabecaCartao",
        "htmlLigacoesCartao",
        "htmlAcoesCartao",
        "htmlDetalhes",
        "htmlSubcodigos",
        "htmlSugestoesCartao",
        "htmlHistorico",
        "chipVersao",
        "numero",
    ),
    # As secções por baixo do cartão (sugestões em aberto, versões, comparar, contribuir, descarregar).
    "secoes.js": (
        "htmlOpcoesTabelaSugestoes",
        "htmlSugestoesAbertas",
        "htmlLinhaVersoes",
        "htmlOpcoesComparar",
        "htmlOpcoesTipo",
        "htmlEstadoComparacao",
        "htmlFigurasComparacao",
        "htmlLinhasComparacao",
        "htmlAcoesContribuir",
        "htmlDescarregar",
    ),
}
MODULOS = tuple(AJUDANTES_HTML)
GENERICAS = ("sans-serif", "monospace", "system-ui")
MANIPULADOR = re.compile(r"\bon(?:click|input|change|key\w+|load|error|submit|hashchange|focus|blur|mouse\w+|pointer\w+)\s*=", re.I)


def _versao_node() -> int | None:
    node = shutil.which("node")
    if node is None:
        return None
    saida = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    m = re.match(r"v(\d+)", saida.strip())
    return int(m.group(1)) if m else None


def _precisa_node():
    versao = _versao_node()
    if versao is None or versao < 22:
        pytest.skip("node 22 ou superior não está disponível")


def test_logica_js_com_node():
    _precisa_node()
    r = subprocess.run(["node", "--test", "tests/js/*.test.mjs"], cwd=RAIZ, capture_output=True, text=True)
    assert r.returncode == 0, f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"


def _verificar_modulo(codigo: str) -> subprocess.CompletedProcess:
    # `node --check ficheiro.js` aceita erros de sintaxe num módulo ES quando não há
    # package.json com "type": "module"; pela entrada padrão, com --input-type, não.
    return subprocess.run(
        ["node", "--input-type=module", "--check"], input=codigo, capture_output=True, text=True
    )


def _exportados(codigo: str) -> set[str]:
    return set(re.findall(r"^export (?:async )?(?:function|const|let) (\w+)", codigo, re.M))


def _importados(codigo: str, modulo: str) -> set[str]:
    blocos = re.findall(rf'import\s*\{{([^}}]*)\}}\s*from\s*"\./{re.escape(modulo)}"', codigo)
    return {n.strip() for bloco in blocos for n in bloco.split(",") if n.strip()}


def test_app_js_sintaxe():
    _precisa_node()
    assert _verificar_modulo("const x = ;\n").returncode != 0, "a verificação não deteta erros"
    fontes = {m: (PAGINA / m).read_text(encoding="utf-8") for m in MODULOS}
    for modulo, codigo in fontes.items():
        r = _verificar_modulo(codigo)
        assert r.returncode == 0, f"{modulo}: {r.stderr}"
        # Só importa o que logica.js exporta.
        nomes = _importados(codigo, "logica.js")
        assert nomes, f"{modulo} não importa logica.js"
        assert nomes <= _exportados((PAGINA / "logica.js").read_text(encoding="utf-8")), modulo
    # app.js usa as secções de secoes.js, que não importa app.js (sem ciclos).
    nomes = _importados(fontes["app.js"], "secoes.js")
    assert nomes, "app.js não importa secoes.js"
    assert nomes <= _exportados(fontes["secoes.js"]), nomes - _exportados(fontes["secoes.js"])
    assert "./app.js" not in fontes["secoes.js"]
    # A página só tem estes módulos (mais logica.js): nada de bibliotecas.
    assert {p.name for p in PAGINA.glob("*.js")} == {*MODULOS, "logica.js"}


def test_app_js_usa_a_lista_guardada_e_a_cache():
    js = (PAGINA / "app.js").read_text(encoding="utf-8")
    for texto in ("dados/sugestoes.json", "sessionStorage", "api.github.com/repos/", "sugestoesEmEspera("):
        assert texto in js, texto
    # A confiança nos PRs decide-se só em logica.js (`sugestoesEmEspera`), nunca aqui.
    for modulo in MODULOS:
        assert "github-actions[bot]" not in (PAGINA / modulo).read_text(encoding="utf-8"), modulo


def test_ficheiros_de_dados_com_o_carimbo_da_construcao():
    # O Pages serve tudo com max-age=600: sem o carimbo, a cache de quem volta mistura construções.
    # O manifesto pede-se sempre de novo (no-cache); os outros ficheiros levam ?b=<construido>.
    for modulo in MODULOS:
        js = re.sub(r"(?m)^\s*//.*$", "", (PAGINA / modulo).read_text(encoding="utf-8"))
        literais = list(re.finditer(r"""["'`](?:dados|descarregar)/""", js))
        if modulo == "app.js":
            assert len(literais) >= 4, "app.js pede o manifesto, as versões, as diferenças e a lista guardada"
        for m in literais:
            if js.startswith("dados/manifesto.json", m.start() + 1):
                assert js.startswith('"dados/manifesto.json", { cache: "no-cache" })', m.start()), modulo
            else:
                assert js[: m.start()].endswith("carimbado("), f"{modulo}: {js[m.start():m.start() + 40]}"
    secoes = (PAGINA / "secoes.js").read_text(encoding="utf-8")
    assert "carimbado(`descarregar/" in secoes


def _etiquetas(html: str, nome: str) -> list[str]:
    return re.findall(rf"<{nome}\b[^>]*>", html, re.I)


def test_index_html_sem_dados_e_com_modulos():
    html = (PAGINA / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<html\b[^>]*\blang="pt"', html)
    assert any(re.search(r'\brel="stylesheet"', t) and re.search(r'\bhref="site\.css"', t) for t in _etiquetas(html, "link"))
    scripts = _etiquetas(html, "script")
    assert any(re.search(r'\btype="module"', t) and re.search(r'\bsrc="app\.js"', t) for t in scripts)
    # Sem dados nem código embutidos: todo o <script> vem de um ficheiro.
    assert all("src=" in t for t in scripts), scripts
    assert "__DATA__" not in html
    for ident in ("sugestoes", "versoes", "contribuir", "descarregar"):
        assert re.search(rf'<section\b[^>]*\bid="{ident}"', html), ident
    for ident in ("cartao", "cartao-acoes", "cartao-sugestoes"):
        assert f'id="{ident}"' in html, ident
    assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
    for url in re.findall(r'\b(?:src|href)\s*=\s*"(https?://[^"]*)"', html):
        assert re.match(r"https://(github\.com|uniclass\.thenbs\.com)/", url), url
    assert not MANIPULADOR.search(html), "manipulador de evento embutido"


def _sem_font_face(css: str) -> str:
    return re.sub(r"@font-face\s*\{[^}]*\}", "", css)


def test_site_css_fontes_locais():
    css = re.sub(r"/\*.*?\*/", "", (PAGINA / "site.css").read_text(encoding="utf-8"), flags=re.S)
    assert "@import" not in css
    urls = [u.strip().strip("'\"") for u in re.findall(r"url\(([^)]*)\)", css)]
    assert urls
    for u in urls:
        assert u.startswith("fontes/") and ".." not in u, u
    for f in ("RedHatDisplay.woff2", "RedHatText.woff2", "RedHatMono.woff2"):
        assert f"fontes/{f}" in urls, f
        assert (PAGINA / "fontes" / f).exists(), f
    faces = re.findall(r"@font-face\s*\{([^}]*)\}", css)
    assert len(faces) == 3 and all("font-display:swap" in re.sub(r"\s", "", f) for f in faces)
    corpo = _sem_font_face(css)
    familias = re.findall(r"font-family\s*:\s*([^;}]*)", corpo)
    assert familias
    for valor in familias:
        assert valor.split(",")[-1].strip() in GENERICAS, valor
    for valor in re.findall(r"(?<![-\w])font\s*:\s*([^;}]*)", corpo):
        if valor.strip() in ("inherit", "initial", "unset"):
            continue
        assert valor.split(",")[-1].strip() in GENERICAS, valor


def _fim_de_texto(js: str, i: int) -> int:
    """Índice a seguir ao fecho da cadeia que abre em `js[i]` ('…', "…" ou `…`)."""
    aspa = js[i]
    i += 1
    while i < len(js):
        c = js[i]
        if c == "\\":
            i += 2
            continue
        if c == aspa:
            return i + 1
        if aspa == "`" and js.startswith("${", i):
            i = _fim_de_bloco(js, i + 2, "}")
            continue
        i += 1
    raise AssertionError("cadeia por fechar no módulo")


def _fim_de_bloco(js: str, i: int, fecho: str) -> int:
    """Índice a seguir a `fecho` ao mesmo nível, começando dentro do bloco."""
    pares = {"(": ")", "[": "]", "{": "}"}
    pilha = [fecho]
    while i < len(js):
        c = js[i]
        if c in "'\"`":
            i = _fim_de_texto(js, i)
            continue
        if c in pares:
            pilha.append(pares[c])
        elif pilha and c == pilha[-1]:
            pilha.pop()
            if not pilha:
                return i + 1
        i += 1
    raise AssertionError("bloco por fechar no módulo")


def _fim_de_expressao(js: str, i: int) -> int:
    """Fim da expressão que começa em `i`: o primeiro `;` ao nível de topo."""
    while i < len(js):
        c = js[i]
        if c in "'\"`":
            i = _fim_de_texto(js, i)
            continue
        if c in "([{":
            i = _fim_de_bloco(js, i + 1, {"(": ")", "[": "]", "{": "}"}[c])
            continue
        if c == ";":
            return i
        i += 1
    return i


def _interpolacoes(modelo: str) -> list[str]:
    """As expressões `${…}` de topo de um modelo `…`."""
    saida, i = [], 1
    while i < len(modelo) - 1:
        if modelo[i] == "\\":
            i += 2
            continue
        if modelo.startswith("${", i):
            fim = _fim_de_bloco(modelo, i + 2, "}")
            saida.append(modelo[i + 2 : fim - 1].strip())
            i = fim
            continue
        i += 1
    return saida


def _chamada_permitida(expr: str, ajudantes: tuple[str, ...]) -> bool:
    m = re.match(r"([A-Za-z_]\w*)\(", expr)
    if not m or m.group(1) not in ("escapar", *ajudantes):
        return False
    return _fim_de_bloco(expr, m.end(), ")") == len(expr)


def _expressao_permitida(expr: str, ajudantes: tuple[str, ...]) -> bool:
    return bool(re.fullmatch(r"\d+", expr)) or _chamada_permitida(expr, ajudantes)


@pytest.mark.parametrize("modulo", MODULOS)
def test_app_js_nao_usa_innerHTML_sem_escapar(modulo):
    js = (PAGINA / modulo).read_text(encoding="utf-8")
    ajudantes = AJUDANTES_HTML[modulo]
    for proibido in ("outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert proibido not in js, proibido
    assert not MANIPULADOR.search(js), "manipulador de evento embutido ou atribuído"
    for nome in ajudantes:
        assert re.search(rf"\bfunction {nome}\(", js), f"{nome} não está definida em {modulo}"
    atribuicoes = list(re.finditer(r"\.innerHTML\s*(\+?=)", js))
    assert atribuicoes, f"{modulo} não escreve innerHTML"
    for m in atribuicoes:
        assert m.group(1) == "=", "innerHTML += não é permitido"
        inicio = m.end()
        while js[inicio].isspace():
            inicio += 1
        expr = js[inicio : _fim_de_expressao(js, inicio)].strip()
        if expr[0] in "'\"":
            assert _fim_de_texto(expr, 0) == len(expr), expr
        elif expr[0] == "`":
            assert _fim_de_texto(expr, 0) == len(expr), expr
            for parte in _interpolacoes(expr):
                assert _expressao_permitida(parte, ajudantes), f"interpolação não escapada: ${{{parte}}} em {expr[:80]}"
        else:
            assert _chamada_permitida(expr, ajudantes), f"innerHTML = {expr[:80]}"
