// Funções puras da página SECClasS: sem DOM, sem fetch, sem window.
// Testadas com `node --test` (tests/js/logica.test.mjs).

export const AUTOR_BOT = "github-actions[bot]";

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

export function escapar(texto) {
  if (texto === null || texto === undefined) return "";
  return String(texto).replace(/[&<>"']/g, (c) => ESCAPES[c]);
}

export function dobrar(texto) {
  return String(texto ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

// A forma de código de um texto: sem acentos nem maiúsculas, com espaços, pontos, hífenes e «_»
// seguidos trocados por um só «_» («SS-25.10» -> «ss_25_10»).
export function normalizarCodigo(texto) {
  return dobrar(texto).replace(/[\s.\-_]+/g, "_");
}

export function pai(codigo) {
  const partes = codigo.split("_");
  return partes.length >= 3 ? partes.slice(0, -1).join("_") : null;
}

export function nivel(codigo) {
  return codigo.split("_").length;
}

export function pesquisar(termos, consulta, limite = 200) {
  const q = String(consulta ?? "").trim();
  if (!q) return { resultados: [], total: 0 };
  const qf = dobrar(q);
  const qc = normalizarCodigo(q);
  const exatos = [], porCodigo = [], porTitulo = [];
  for (const t of termos) {
    const c = dobrar(t[0]);
    if (c === qc) exatos.push(t);
    else if (c.includes(qc)) porCodigo.push(t);
    else if (dobrar(t[1]).includes(qf) || dobrar(t[2]).includes(qf)) porTitulo.push(t);
  }
  const todos = exatos.concat(porCodigo, porTitulo);
  return { resultados: todos.slice(0, limite), total: todos.length };
}

export function diferencas(termosA, termosB) {
  const antes = new Map(termosA.map((t) => [t[0], t]));
  const depois = new Map(termosB.map((t) => [t[0], t]));
  const saida = [];
  for (const c of [...new Set([...antes.keys(), ...depois.keys()])].sort()) {
    const x = antes.get(c), y = depois.get(c);
    if (!x) saida.push([c, "novo", "", y[1]]);
    else if (!y) saida.push([c, "removido", x[1], ""]);
    else {
      if (x[1] !== y[1]) saida.push([c, "titulo_pt", x[1], y[1]]);
      if (x[2] !== y[2]) saida.push([c, x[2] ? "titulo_en" : "en_acrescentado", x[2], y[2]]);
    }
  }
  return saida;
}

// Presença do código à esquerda (a) de um par, sabendo-a à direita (b).
function presencaAntes(tipos, presenteDepois) {
  if (tipos.includes("novo")) return false;
  if (tipos.includes("removido")) return true;
  return presenteDepois;
}

// Presença do código à direita (b) de um par, sabendo-a à esquerda (a).
function presencaDepois(tipos, presenteAntes) {
  if (tipos.includes("novo")) return true;
  if (tipos.includes("removido")) return false;
  return presenteAntes;
}

export function primeiraVersao(codigo, ids, pares, idConhecido, existeNoConhecido) {
  const i0 = ids.indexOf(idConhecido);
  if (i0 < 0) return null;
  const tiposDe = (de, para) => {
    const par = pares.find((p) => p.de === de && p.para === para);
    return (par ? par.alteracoes : []).filter((a) => a[0] === codigo).map((a) => a[1]);
  };
  const presente = new Array(ids.length).fill(false);
  presente[i0] = existeNoConhecido;
  for (let i = i0; i > 0; i--) presente[i - 1] = presencaAntes(tiposDe(ids[i - 1], ids[i]), presente[i]);
  for (let i = i0; i < ids.length - 1; i++) presente[i + 1] = presencaDepois(tiposDe(ids[i], ids[i + 1]), presente[i]);
  const k = presente.indexOf(true);
  return k < 0 ? null : ids[k];
}

export function registoDoCorpo(corpo) {
  const texto = (corpo ?? "").replace(/\r\n/g, "\n");
  const blocos = [...texto.matchAll(/<!-- secclass-registo\n([\s\S]*?)\n-->/g)];
  if (!blocos.length) return null;
  try {
    const obj = JSON.parse(blocos[blocos.length - 1][1]);
    const simples = obj !== null && typeof obj === "object" && !Array.isArray(obj);
    return simples && Array.isArray(obj.itens) ? obj : null;
  } catch {
    return null;
  }
}

export function prConfiavel(pr) {
  const cabeca = pr?.head?.repo?.full_name;
  const base = pr?.base?.repo?.full_name;
  return pr?.user?.login === AUTOR_BOT && Boolean(cabeca) && Boolean(base) && cabeca === base;
}

export function sugestoesEmEspera(prs) {
  const saida = [];
  for (const pr of prs ?? []) {
    if (!prConfiavel(pr)) continue;
    const registo = registoDoCorpo(pr.body);
    if (!registo || registo.tipo === "versao") continue;
    for (const item of registo.itens) {
      if (item?.estado !== "proposta" && item?.estado !== "alterada") continue;
      saida.push({
        tipo: item.tipo, codigo: item.codigo, para: item.para,
        titulo_en: item.titulo_en ?? null, autor: item.autor,
        numero: pr.number, url: pr.html_url,
        lote: registo.lote ?? null, total_lotes: registo.total_lotes ?? null,
        criada: pr.created_at,
      });
    }
  }
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  return saida.sort((a, b) => cmp(a.codigo, b.codigo) || a.numero - b.numero);
}

function urlNovaIssue(repo, pares) {
  const query = pares.map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  return `https://github.com/${repo}/issues/new?${query}`;
}

export function urlSugerirTitulo(repo, codigo, tituloPt) {
  return urlNovaIssue(repo, [
    ["template", "alterar-titulo.yml"], ["title", `Alterar título: ${codigo}`],
    ["codigo", codigo], ["titulo", tituloPt],
  ]);
}

export function urlProporSubcodigo(repo, codigo) {
  return urlNovaIssue(repo, [
    ["template", "novo-codigo.yml"], ["title", `Novo código: ${codigo}_`], ["codigo", `${codigo}_`],
  ]);
}

export function urlProporCodigo(repo) {
  return urlNovaIssue(repo, [["template", "novo-codigo.yml"]]);
}

export function ancestralExistente(codigo, existe) {
  for (let c = pai(codigo); c !== null; c = pai(c)) {
    if (existe(c)) return c;
  }
  return null;
}

export function csv(linhas) {
  const celula = (v) => (/["\n\r,]/.test(v) ? `"${v.replaceAll('"', '""')}"` : v);
  return linhas.map((l) => l.map(celula).join(",")).join("\n");
}

const FORMA_CODIGO = /^[A-Za-z]{2}(_\d{2}){1,5}$/;

export function lerLigacao(hash) {
  const nada = { versao: null, codigo: null };
  let texto;
  try {
    texto = decodeURIComponent(String(hash ?? "").replace(/^#/, ""));
  } catch {
    return nada;
  }
  let m = texto.match(/^(\d+\.\d+|proxima)\/(.+)$/);
  if (m) return { versao: m[1], codigo: FORMA_CODIGO.test(m[2]) ? m[2] : null };
  m = texto.match(/^(\d+\.\d+|proxima)$/);
  if (m) return { versao: m[1], codigo: null };
  if (FORMA_CODIGO.test(texto)) return { versao: null, codigo: texto };
  return nada;
}

export function fazerLigacao(versao, codigo) {
  return versao === null ? `#${codigo}` : `#${versao}/${codigo}`;
}

// O destino de uma ligação que chega pelo endereço: `id` é a versão a mostrar (a que a ligação nomeia,
// se o site a tiver, senão `padrao`) e `versao` a que fica escrita na ligação (essa mesma, ainda que
// seja a atual, para que o endereço copiado não passe a seguir as versões novas; null sem versão).
export function destinoDaLigacao(hash, ids, padrao) {
  const { versao, codigo } = lerLigacao(hash);
  const existe = versao !== null && ids.includes(versao);
  return { id: existe ? versao : padrao, versao: existe ? versao : null, codigo };
}

// Um ficheiro de dados com a data da construção (`?b=`): a cache do navegador nunca junta ficheiros
// de construções diferentes. Sem data, o caminho fica como está.
export function comCarimbo(caminho, construido) {
  return typeof construido === "string" && construido ? `${caminho}?b=${encodeURIComponent(construido)}` : caminho;
}
