import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import * as L from "../../scripts/secclass/pagina/logica.js";

const aqui = dirname(fileURLToPath(import.meta.url));
const casos = JSON.parse(readFileSync(join(aqui, "../fixtures/diferencas.json"), "utf8"));

const termo = (c, pt = "", en = "", o = "secclass") => [c, pt, en, o];
const corpoDe = (obj) => `texto\n<!-- secclass-registo\n${JSON.stringify(obj).replaceAll("-->", "--\\u003e")}\n-->\n`;

test("escapar", () => {
  assert.equal(L.escapar('<img src=x onerror="a">&\''), "&lt;img src=x onerror=&quot;a&quot;&gt;&amp;&#39;");
  assert.equal(L.escapar(null), "");
  assert.equal(L.escapar(undefined), "");
  assert.equal(L.escapar(5), "5");
});

test("dobrar, pai e nivel", () => {
  assert.equal(L.dobrar("Açúcar"), "acucar");
  assert.equal(L.pai("Ac_05"), null);
  assert.equal(L.pai("Ac_05_10"), "Ac_05");
  assert.equal(L.nivel("Ac_05"), 2);
  assert.equal(L.nivel("Ac_05_10_20"), 4);
});

test("pesquisar por codigo com varias grafias", () => {
  const termos = [termo("Ss_25_10_05", "Outro"), termo("Ss_25_10", "Sistemas"), termo("Ss_25", "Pai")];
  for (const q of ["ss 25 10", "SS-25.10", "Ss_25_10"]) {
    const { resultados } = L.pesquisar(termos, q);
    assert.equal(resultados[0][0], "Ss_25_10", q);
  }
});

test("normalizarCodigo", () => {
  assert.equal(L.normalizarCodigo("SS - 25.10_ 05"), "ss_25_10_05");
});

test("pesquisar sem acentos, vazio e limite", () => {
  assert.equal(L.pesquisar([termo("Ac_10", "Açúcar")], "acucar").total, 1);
  assert.deepEqual(L.pesquisar([termo("Ac_10", "Açúcar")], "  "), { resultados: [], total: 0 });
  const muitos = Array.from({ length: 1000 }, (_, i) => termo(`Pr_${i}`, "alfa", "alpha"));
  const r = L.pesquisar(muitos, "a");
  assert.equal(r.resultados.length, 200);
  assert.equal(r.total, 1000);
});

test("pesquisar ordena codigo exato, codigo, titulo", () => {
  const termos = [termo("Zz_01", "tem Ss_25 no titulo"), termo("Ss_25_10"), termo("Ss_25")];
  const r = L.pesquisar(termos, "ss_25").resultados.map((t) => t[0]);
  assert.deepEqual(r, ["Ss_25", "Ss_25_10", "Zz_01"]);
});

for (const c of casos) {
  test(`diferencas: ${c.nome}`, () => {
    assert.deepEqual(L.diferencas(c.a, c.b), c.esperado);
  });
}

test("primeiraVersao", () => {
  const ids = ["1.0", "2.0", "2.1"];
  const par = (de, para, alteracoes) => ({ de, para, alteracoes });
  const vazios = [par("1.0", "2.0", []), par("2.0", "2.1", [])];
  assert.equal(L.primeiraVersao("X_01", ids, vazios, "2.1", true), "1.0");
  const novo = [par("1.0", "2.0", []), par("2.0", "2.1", [["X_01", "novo", "", "x"]])];
  assert.equal(L.primeiraVersao("X_01", ids, novo, "2.1", true), "2.1");
  const volta = [par("1.0", "2.0", [["X_01", "removido", "x", ""]]), par("2.0", "2.1", [["X_01", "novo", "", "x"]])];
  assert.equal(L.primeiraVersao("X_01", ids, volta, "2.1", true), "1.0");
  assert.equal(L.primeiraVersao("X_01", ids, vazios, "2.1", false), null);
});

test("registoDoCorpo", () => {
  const reg = { tipo: "comunidade", itens: [{ codigo: "A_01" }] };
  assert.deepEqual(L.registoDoCorpo(corpoDe(reg)), reg);
  assert.deepEqual(L.registoDoCorpo(corpoDe(reg).replaceAll("\n", "\r\n")), reg);
  const outro = { tipo: "manual", itens: [] };
  assert.deepEqual(L.registoDoCorpo(corpoDe(reg) + corpoDe(outro)), outro);
  const hostil = { itens: [{ para: "a --> b" }] };
  assert.equal(L.registoDoCorpo(corpoDe(hostil)).itens[0].para, "a --> b");
  assert.equal(L.registoDoCorpo("<!-- secclass-registo\n{broken\n-->"), null);
  assert.equal(L.registoDoCorpo(null), null);
  assert.equal(L.registoDoCorpo("<!-- secclass-registo\n[1]\n-->"), null);
  assert.equal(L.registoDoCorpo("<!-- secclass-registo\n{\"x\":1}\n-->"), null);
});

const pr = (extra = {}) => ({
  number: 1, html_url: "u", created_at: "t", body: null,
  user: { login: L.AUTOR_BOT },
  head: { repo: { full_name: "d/r" } }, base: { repo: { full_name: "d/r" } },
  ...extra,
});

test("prConfiavel", () => {
  assert.equal(L.AUTOR_BOT, "github-actions[bot]");
  assert.equal(L.prConfiavel(pr()), true);
  assert.equal(L.prConfiavel(pr({ user: { login: "alguem" } })), false);
  assert.equal(L.prConfiavel(pr({ head: { repo: { full_name: "fork/r" } } })), false);
  assert.equal(L.prConfiavel(pr({ head: { repo: null } })), false);
  assert.equal(L.prConfiavel(pr({ head: null })), false);
  assert.equal(L.prConfiavel(pr({ user: null })), false);
  assert.equal(L.prConfiavel(null), false);
  const vazio = { repo: { full_name: "" } };
  assert.equal(L.prConfiavel(pr({ head: vazio, base: vazio })), false);
});

test("sugestoesEmEspera", () => {
  const item = (codigo, estado, extra = {}) => ({ tipo: "titulo", codigo, para: "P " + codigo, de: "d", origem: "o", autor: "ana", estado, ...extra });
  const prs = [
    pr({ number: 9, body: corpoDe({ tipo: "comunidade", lote: 2, total_lotes: 3, itens: [item("B_02", "proposta", { titulo_en: "Bee" }), item("A_01", "alterada"), item("C_03", "rejeitada"), item("D_04", "desatualizada")] }) }),
    pr({ number: 3, body: corpoDe({ tipo: "versao", itens: [item("Z_01", "proposta")] }) }),
    pr({ number: 4, body: null }),
    pr({ number: 5, body: corpoDe({ tipo: "manual", itens: [item("A_01", "proposta")] }) }),
    pr({ number: 6, user: { login: "x" }, body: corpoDe({ tipo: "manual", itens: [item("Q_01", "proposta")] }) }),
  ];
  const r = L.sugestoesEmEspera(prs);
  assert.deepEqual(r.map((s) => [s.codigo, s.numero]), [["A_01", 5], ["A_01", 9], ["B_02", 9]]);
  const b = r[2];
  assert.deepEqual(b, { tipo: "titulo", codigo: "B_02", para: "P B_02", titulo_en: "Bee", autor: "ana", numero: 9, url: "u", lote: 2, total_lotes: 3, criada: "t" });
  assert.equal(r[0].lote, null);
  assert.equal(r[0].total_lotes, null);
  assert.equal(r[0].titulo_en, null);
});

test("URLs", () => {
  const t = "Tubos & «acessórios» #1 100%";
  const e = encodeURIComponent;
  const url = L.urlSugerirTitulo("dono/r", "Pr_20", t);
  assert.equal(url, `https://github.com/dono/r/issues/new?template=alterar-titulo.yml&title=${e("Alterar título: Pr_20")}&codigo=${e("Pr_20")}&titulo=${e(t)}`);
  assert.equal(new URL(url).searchParams.get("titulo"), t);
  assert.equal(L.urlProporSubcodigo("d/r", "Pr_20"), `https://github.com/d/r/issues/new?template=novo-codigo.yml&title=${e("Novo código: Pr_20_")}&codigo=${e("Pr_20_")}`);
  assert.equal(L.urlProporCodigo("d/r"), "https://github.com/d/r/issues/new?template=novo-codigo.yml");
});

test("ancestralExistente", () => {
  assert.equal(L.ancestralExistente("Pr_20_85_13_10", (c) => c === "Pr_20"), "Pr_20");
  assert.equal(L.ancestralExistente("Pr_20_85", () => false), null);
  assert.equal(L.ancestralExistente("Pr_20", () => true), null);
});

test("csv", () => {
  assert.equal(L.csv([["a,b", 'x"y', "z"]]), '"a,b","x""y",z');
  assert.equal(L.csv([["a", "b"], ["c\nd", "e"]]), 'a,b\n"c\nd",e');
});

test("lerLigacao e fazerLigacao", () => {
  assert.deepEqual(L.lerLigacao("#2.0/Ss_25_10"), { versao: "2.0", codigo: "Ss_25_10" });
  assert.deepEqual(L.lerLigacao("#proxima"), { versao: "proxima", codigo: null });
  assert.deepEqual(L.lerLigacao("#2.0"), { versao: "2.0", codigo: null });
  assert.deepEqual(L.lerLigacao("#Ss_25_10"), { versao: null, codigo: "Ss_25_10" });
  const nada = { versao: null, codigo: null };
  for (const h of ["#%E0%A4%A", "#", "", "#<script>"]) assert.deepEqual(L.lerLigacao(h), nada, h);
  // Depois de uma versão, o código tem a mesma forma que sem versão; se não tiver, fica só a versão.
  for (const h of ["#2.0/<script>", "#2.0/Pr_1", "#2.0/Pr_10_", "#2.0/Pr_10_20_30_40_50_60", "#proxima/x"]) {
    assert.deepEqual(L.lerLigacao(h), { versao: h.slice(1).split("/")[0], codigo: null }, h);
  }
  const longa = "#2.0/Pr" + "_1".repeat(20000);
  const t0 = performance.now();
  assert.deepEqual(L.lerLigacao(longa), { versao: "2.0", codigo: null });
  assert.ok(performance.now() - t0 < 50, "uma ligação longa lê-se depressa");
  for (const [v, c] of [["2.0", "Ss_25_10"], [null, "Ss_25_10"], ["proxima", "Pr_20"]]) {
    assert.deepEqual(L.lerLigacao(L.fazerLigacao(v, c)), { versao: v, codigo: c });
  }
  assert.equal(L.fazerLigacao(null, "Ss_25"), "#Ss_25");
  assert.equal(L.fazerLigacao("2.0", "Ss_25"), "#2.0/Ss_25");
});

test("destinoDaLigacao guarda a versão que a ligação nomeia", () => {
  const ids = ["1.0", "2.0", "proxima"];
  // #2.0/Pr_20 com a 2.0 atual: a versão fica na ligação, para não passar a seguir as versões novas
  assert.deepEqual(L.destinoDaLigacao("#2.0/Pr_20", ids, "2.0"), { id: "2.0", versao: "2.0", codigo: "Pr_20" });
  assert.deepEqual(L.destinoDaLigacao("#1.0/Pr_20", ids, "2.0"), { id: "1.0", versao: "1.0", codigo: "Pr_20" });
  assert.deepEqual(L.destinoDaLigacao("#proxima", ids, "2.0"), { id: "proxima", versao: "proxima", codigo: null });
  // sem versão, ou com uma que o site não tem: a versão padrão, e a ligação segue a atual
  assert.deepEqual(L.destinoDaLigacao("#Pr_20", ids, "2.0"), { id: "2.0", versao: null, codigo: "Pr_20" });
  assert.deepEqual(L.destinoDaLigacao("#9.9/Pr_20", ids, "2.0"), { id: "2.0", versao: null, codigo: "Pr_20" });
  assert.deepEqual(L.destinoDaLigacao("", ids, "2.0"), { id: "2.0", versao: null, codigo: null });
  assert.deepEqual(L.destinoDaLigacao("#Pr_20", [], null), { id: null, versao: null, codigo: "Pr_20" });
});

test("comCarimbo junta a data da construção aos ficheiros de dados", () => {
  assert.equal(L.comCarimbo("dados/2.0.json", "2026-12-08T10:00:00Z"), "dados/2.0.json?b=2026-12-08T10%3A00%3A00Z");
  assert.equal(L.comCarimbo("descarregar/SECClasS-2.0.csv", "a&b=c"), "descarregar/SECClasS-2.0.csv?b=a%26b%3Dc");
  // um manifesto sem data (ou estragado) não estraga o caminho
  for (const construido of [null, undefined, "", 5, {}]) {
    assert.equal(L.comCarimbo("dados/diferencas.json", construido), "dados/diferencas.json", String(construido));
  }
});
