// Secções da página por baixo do cartão: «Sugestões em aberto», «Versões» (a linha do tempo e
// «Comparar versões»), «Da sugestão à versão» e «Descarregar».
// O estado da página e as ajudas que o cartão também usa chegam de app.js em `iniciarSecoes`
// (este módulo não importa app.js, para não haver ciclos); `render()` chama `renderSecoes`, e cada
// secção só se redesenha quando muda o que mostra. Como em app.js, as funções `html…` devolvem HTML
// já escapado e são as únicas interpoladas em `innerHTML` (tests/test_site_js.py verifica-o).
import { escapar, diferencas, csv, nivel, urlProporCodigo } from "./logica.js";

const PROXIMA = "proxima";
const PASSO_SUGESTOES = 100; // linhas de «Sugestões em aberto» por página
const PASSO_COMPARACAO = 500; // linhas da comparação por página (1.0 -> 2.0 tem dezenas de milhares)
const ORDEM_TIPOS = ["titulo_pt", "titulo_en", "en_acrescentado", "novo", "removido"];
// Os rótulos das contagens (linha do tempo) e das figuras (comparação), no singular e no plural.
const CONTAGENS = {
  titulo_pt: ["título PT", "títulos PT"],
  titulo_en: ["título EN", "títulos EN"],
  en_acrescentado: ["EN acrescentado", "EN acrescentados"],
  novo: ["novo", "novos"],
  removido: ["removido", "removidos"],
};
const FIGURAS = {
  titulo_pt: ["título PT alterado", "títulos PT alterados"],
  titulo_en: ["título EN alterado", "títulos EN alterados"],
  en_acrescentado: ["título EN acrescentado", "títulos EN acrescentados"],
  novo: ["código novo", "códigos novos"],
  removido: ["código removido", "códigos removidos"],
};
const rotulo = (n, [um, varios]) => (n === 1 ? um : varios);
const LOCAL = '<p class="nota">Pré-visualização local: sem repositório no GitHub, os formulários estão desligados.</p>';

const $ = (id) => document.getElementById(id);
const prefixo = (codigo) => codigo.split("_")[0];

// Vindos de app.js em `iniciarSecoes`.
let estado, carregarVersao, termoMain, infoTabela, copiar, ligacaoCodigo, htmlFonteSugestoes, htmlLigacaoPr, carimbado;
let numero, plural, formatarData, nomeVersao, TIPOS, TIPOS_SUGESTAO;

// O estado próprio das secções.
const sec = {
  tabela: "", // filtro de «Sugestões em aberto» ("" = todas as tabelas)
  limiteSugestoes: PASSO_SUGESTOES,
  de: null, // as versões escolhidas para comparar
  para: null,
  pedido: null, // "de/para" a carregar; o último pedido ganha
  erro: null,
  comparacao: null, // {de, para, alteracoes, contagem, n}
  tipo: "", // filtro da comparação ("" = todos os tipos)
  limiteComparacao: PASSO_COMPARACAO,
};
let comparacoes = 0;
let opcoesTipoDe = null; // a comparação para que se escreveram as opções do filtro por tipo
let opcoesTabela = null; // as opções escritas no filtro por tabela (só se reescrevem quando mudam)
const chaves = new Map(); // secção -> chave do último desenho

export function iniciarSecoes(ctx) {
  ({ estado, carregarVersao, termoMain, infoTabela, copiar, ligacaoCodigo, htmlFonteSugestoes, htmlLigacaoPr, carimbado } = ctx);
  ({ numero, plural, formatarData, nomeVersao, TIPOS, TIPOS_SUGESTAO } = ctx);
  const ids = estado.manifesto.versoes.map((v) => v.id);
  sec.de = ids.at(-2) ?? ids.at(-1) ?? null;
  sec.para = ids.at(-1) ?? null;
  $("cmp-de").innerHTML = htmlOpcoesComparar();
  $("cmp-para").innerHTML = htmlOpcoesComparar();
  $("cmp-de").value = sec.de ?? "";
  $("cmp-para").value = sec.para ?? "";
  $("sugestoes").hidden = false;
  $("versoes").hidden = false;
  $("sug-tabela").addEventListener("change", (e) => filtrarSugestoes(e.target.value));
  $("cmp-de").addEventListener("change", () => comparar($("cmp-de").value, $("cmp-para").value));
  $("cmp-para").addEventListener("change", () => comparar($("cmp-de").value, $("cmp-para").value));
  $("cmp-tipo").addEventListener("change", (e) => filtrarComparacao(e.target.value));
  document.addEventListener("click", aoClicarSecoes);
}

export function renderSecoes() {
  quandoMuda("sugestoes", [estado.revisao, estado.versao, sec.tabela, sec.limiteSugestoes], renderSugestoes);
  quandoMuda("versoes", [estado.revisao, estado.versao], renderLinhaVersoes);
  const c = sec.comparacao;
  quandoMuda("comparar", [sec.de, sec.para, sec.pedido, sec.erro, c?.n, sec.tipo, sec.limiteComparacao, estado.versao], renderComparacao);
  quandoMuda("contribuir", [estado.manifesto.repo], renderContribuir);
  quandoMuda("descarregar", [estado.versao, estado.tabela, Boolean(estado.indice)], renderDescarregar);
}

function quandoMuda(secao, partes, desenhar) {
  const chave = JSON.stringify(partes);
  if (chaves.get(secao) === chave) return;
  chaves.set(secao, chave);
  desenhar();
}

// ---------------------------------------------------------------- sugestões em aberto

// As sugestões agrupadas por tabela (pela ordem das tabelas) e, em cada uma, pelo código.
function porTabela(itens) {
  const ordem = (p) => infoTabela(p)?.ordem ?? Number.MAX_SAFE_INTEGER;
  const tabelas = [...new Set(itens.map((x) => prefixo(x.codigo)))];
  tabelas.sort((a, b) => ordem(a) - ordem(b) || (a < b ? -1 : a > b ? 1 : 0));
  const grupos = new Map(tabelas.map((p) => [p, []]));
  for (const x of itens) grupos.get(prefixo(x.codigo)).push(x); // já vêm por código
  return grupos;
}

const nomeDeTabela = (p) => {
  const nome = infoTabela(p)?.nome;
  return nome ? `${p} · ${nome}` : p;
};

function htmlOpcoesTabelaSugestoes(grupos, total) {
  const opcoes = [["", `Todas as tabelas (${numero(total)})`]];
  for (const [p, itens] of grupos) opcoes.push([p, `${nomeDeTabela(p)} (${numero(itens.length)})`]);
  return opcoes.map(([v, texto]) => `<option value="${escapar(v)}">${escapar(texto)}</option>`).join("");
}

function htmlLinhaSugestao(x) {
  const existe = Boolean(estado.indice?.porCodigo.has(x.codigo));
  const codigo = existe ? ligacaoCodigo(x.codigo, escapar(x.codigo), ' class="mono"') : `<span class="mono">${escapar(x.codigo)}</span>`;
  const main = termoMain(x.codigo);
  const atual = main === null ? "…" : main.existe ? escapar(main.titulo) : "—";
  const novo = x.tipo === "novo";
  const en = novo && x.titulo_en ? `<br><span class="d" lang="en">${escapar(x.titulo_en)}</span>` : "";
  const jaExiste = novo && main?.existe ? ' <span class="chip">já existe</span>' : "";
  const total = x.total_lotes != null ? `/${escapar(x.total_lotes)}` : "";
  const lote = x.lote != null ? `<span class="chip">lote ${escapar(x.lote)}${total}</span>` : "";
  const autor = x.autor ? `@${escapar(x.autor)}` : "—";
  return `<tr tabindex="-1"><td data-l="Código">${codigo}</td><td data-l="Título atual">${atual}</td><td data-l="Proposta"><span>«${escapar(x.para)}»${en}</span></td><td data-l="Tipo"><span>${escapar(TIPOS_SUGESTAO[x.tipo] ?? x.tipo)}${jaExiste}</span></td><td data-l="Autor">${autor}</td><td data-l="Lote">${lote}</td><td data-l="Discussão">${htmlLigacaoPr(x, `#${x.numero}`)}</td></tr>`;
}

function htmlSugestoesAbertas(grupos) {
  const s = estado.sugestoes;
  if (!s) return '<p class="muted">A carregar as sugestões…</p>';
  if (s.fonte === "indisponivel") return htmlFonteSugestoes();
  if (!s.itens.length) return `${htmlFonteSugestoes()}<p class="muted">Não há sugestões em espera.</p>`;
  let resta = sec.limiteSugestoes;
  const corpos = [];
  for (const [p, itens] of grupos) {
    if (resta <= 0) break;
    const linhas = itens.slice(0, resta).map(htmlLinhaSugestao).join("");
    resta -= itens.length;
    const cabeca = `<tr class="grupo"><th colspan="7" scope="rowgroup">${escapar(nomeDeTabela(p))} <small>(${numero(itens.length)})</small></th></tr>`;
    corpos.push(`<tbody>${cabeca}${linhas}</tbody>`);
  }
  const titulos = ["Código", "Título atual", "Proposta", "Tipo", "Autor", "Lote", "Discussão"].map((t) => `<th scope="col">${t}</th>`).join("");
  return `${htmlFonteSugestoes()}<div class="scroll"><table class="stack sug"><thead><tr>${titulos}</tr></thead>${corpos.join("")}</table></div>`;
}

function renderSugestoes() {
  const s = estado.sugestoes;
  const todos = s?.fonte === "indisponivel" ? [] : s?.itens ?? [];
  if (sec.tabela && !todos.some((x) => prefixo(x.codigo) === sec.tabela)) sec.tabela = "";
  const grupos = porTabela(todos);
  const itens = sec.tabela ? grupos.get(sec.tabela) : todos;
  $("sug-barra").hidden = !todos.length;
  const opcoes = htmlOpcoesTabelaSugestoes(grupos, todos.length);
  if (opcoes !== opcoesTabela) {
    opcoesTabela = opcoes;
    $("sug-tabela").innerHTML = htmlOpcoesTabelaSugestoes(grupos, todos.length);
  }
  $("sug-tabela").value = sec.tabela;
  const total = plural(itens.length, "sugestão em espera", "sugestões em espera");
  const onde = sec.tabela ? ` na tabela ${sec.tabela}` : "";
  const mostrados = Math.min(itens.length, sec.limiteSugestoes);
  $("sug-resumo").textContent = mostrados < itens.length ? `A mostrar ${numero(mostrados)} de ${total}${onde}.` : `${total}${onde}.`;
  $("sug-lista").innerHTML = htmlSugestoesAbertas(sec.tabela ? new Map([[sec.tabela, itens]]) : grupos);
  $("sug-mais").hidden = mostrados >= itens.length;
}

function filtrarSugestoes(tabela) {
  sec.tabela = tabela;
  sec.limiteSugestoes = PASSO_SUGESTOES;
  renderSecoes();
}

function mostrarMaisSugestoes() {
  const antes = sec.limiteSugestoes;
  sec.limiteSugestoes += PASSO_SUGESTOES;
  renderSecoes();
  $("sug-lista").querySelectorAll("tr[tabindex]")[antes]?.focus();
}

// ---------------------------------------------------------------- versões

function contarTipos(alteracoes) {
  const n = Object.fromEntries(ORDEM_TIPOS.map((t) => [t, 0]));
  for (const a of alteracoes) if (a[1] in n) n[a[1]]++;
  return n;
}

function htmlContagens(de, para) {
  if (!estado.diferencas) return `<p class="counts">${estado.diferencasFalharam ? "Contagens indisponíveis." : "A carregar…"}</p>`;
  const par = estado.diferencas.find((p) => p.de === de && p.para === para);
  if (!par) return '<p class="counts">Contagens indisponíveis.</p>';
  const n = contarTipos(par.alteracoes);
  return `<p class="counts">${ORDEM_TIPOS.map((t) => `<span><b>${numero(n[t])}</b> ${rotulo(n[t], CONTAGENS[t])}</span>`).join("")}</p>`;
}

// A linha do tempo, da mais recente para a mais antiga.
function htmlLinhaVersoes() {
  const lista = estado.manifesto.versoes;
  return lista
    .map((v, i) => {
      const proxima = v.id === PROXIMA;
      const vendo = v.id === estado.versao;
      const quando = proxima ? "em preparação" : `${formatarData(v.data)}${v.id === estado.manifesto.atual ? " · atual" : ""}`;
      const nota = proxima ? "<p>Alterações aceites que ainda não estão numa versão publicada.</p>" : "";
      const contagens = i === 0 ? '<p class="counts">Edição de partida</p>' : htmlContagens(lista[i - 1].id, v.id);
      const ver = vendo
        ? '<button class="btn sm" type="button" disabled>A ver</button>'
        : `<button class="btn sm" type="button" data-versao="${escapar(v.id)}">Ver esta versão</button>`;
      const alteracoes = i > 0 ? `<button class="btn sm" type="button" data-alteracoes="${escapar(v.id)}">Alterações</button>` : "";
      const classe = [proxima ? "nx" : "", vendo ? "on" : ""].filter(Boolean).join(" ");
      return `<li${classe ? ` class="${classe}"` : ""}><i></i><h3 id="entrada-${escapar(v.id)}" tabindex="-1">${escapar(nomeVersao(v.id))}<small>${escapar(quando)}</small></h3>${nota}${contagens}<div class="acts">${ver}${alteracoes}</div></li>`;
    })
    .reverse()
    .join("");
}

function renderLinhaVersoes() {
  $("linha-versoes").innerHTML = htmlLinhaVersoes();
}

// ---------------------------------------------------------------- comparar versões

function htmlOpcoesComparar() {
  return [...estado.manifesto.versoes]
    .reverse()
    .map((v) => {
      const texto = v.id === PROXIMA ? "Próxima" : v.id === estado.manifesto.atual ? `${v.id} (atual)` : v.id;
      return `<option value="${escapar(v.id)}">${escapar(texto)}</option>`;
    })
    .join("");
}

// Carrega as duas versões (só agora, a pedido) e compara-as com `diferencas`.
async function comparar(de, para) {
  Object.assign(sec, { de, para, erro: null, comparacao: null, tipo: "", limiteComparacao: PASSO_COMPARACAO });
  $("cmp-de").value = de;
  $("cmp-para").value = para;
  if (!de || !para || de === para) {
    sec.pedido = null;
    renderSecoes();
    return;
  }
  const pedido = `${de}/${para}`;
  sec.pedido = pedido;
  renderSecoes();
  let a, b;
  try {
    [a, b] = await Promise.all([carregarVersao(de), carregarVersao(para)]);
  } catch {
    if (sec.pedido !== pedido) return;
    sec.pedido = null;
    sec.erro = `Não foi possível carregar as versões ${nomeVersao(de)} e ${nomeVersao(para)}. Verifique a ligação e tente de novo.`;
    renderSecoes();
    return;
  }
  if (sec.pedido !== pedido) return; // entretanto pediu-se outra comparação
  const alteracoes = diferencas(a.dados.termos, b.dados.termos);
  sec.pedido = null;
  sec.comparacao = { de, para, alteracoes, contagem: contarTipos(alteracoes), n: ++comparacoes };
  renderSecoes();
}

const filtradas = () => {
  const todas = sec.comparacao.alteracoes;
  return sec.tipo ? todas.filter((a) => a[1] === sec.tipo) : todas;
};

function htmlEstadoComparacao() {
  const c = sec.comparacao;
  if (sec.pedido) return `<p class="muted">A carregar as versões ${escapar(nomeVersao(sec.de))} e ${escapar(nomeVersao(sec.para))}…</p>`;
  if (sec.erro) return `<p class="notice err">${escapar(sec.erro)}</p>`;
  if (c) {
    const n = plural(c.alteracoes.length, "alteração", "alterações");
    return `<p class="muted">Da versão ${escapar(nomeVersao(c.de))} para a ${escapar(nomeVersao(c.para))}: ${escapar(n)}.</p>`;
  }
  if (estado.manifesto.versoes.length < 2) return '<p class="muted">Só há uma versão: ainda não há nada para comparar.</p>';
  if (sec.de && sec.de === sec.para) return '<p class="muted">Escolha duas versões diferentes.</p>';
  return '<p class="muted">Escolha duas versões e carregue em «Comparar».</p>';
}

function htmlFigurasComparacao(c) {
  const figuras = [[c.alteracoes.length, rotulo(c.alteracoes.length, ["alteração", "alterações"])]];
  for (const t of ORDEM_TIPOS) figuras.push([c.contagem[t], rotulo(c.contagem[t], FIGURAS[t])]);
  return figuras.map(([n, texto]) => `<div><b>${numero(n)}</b><span>${escapar(texto)}</span></div>`).join("");
}

function htmlOpcoesTipo(c) {
  const opcoes = [["", `Todas (${numero(c.alteracoes.length)})`]];
  for (const t of ORDEM_TIPOS) if (c.contagem[t]) opcoes.push([t, `${TIPOS[t]} (${numero(c.contagem[t])})`]);
  return opcoes.map(([v, texto]) => `<option value="${escapar(v)}">${escapar(texto)}</option>`).join("");
}

function htmlLinhasComparacao(linhas) {
  if (!linhas.length) return '<tr><td colspan="4" class="muted">As duas versões não têm diferenças.</td></tr>';
  return linhas
    .map(([codigo, tipo, antes, depois]) => {
      const en = tipo === "titulo_en" || tipo === "en_acrescentado" ? ' lang="en"' : "";
      const a = antes ? `<span class="old"${en}>${escapar(antes)}</span>` : "—";
      const d = depois ? `<span${en}>${escapar(depois)}</span>` : "—";
      const ligacao = ligacaoCodigo(codigo, escapar(codigo), ' class="mono"');
      return `<tr tabindex="-1"><td data-l="Código">${ligacao}</td><td data-l="Alteração">${escapar(TIPOS[tipo] ?? tipo)}</td><td data-l="Antes">${a}</td><td data-l="Depois">${d}</td></tr>`;
    })
    .join("");
}

function renderComparacao() {
  $("cmp-estado").innerHTML = htmlEstadoComparacao();
  const c = sec.comparacao;
  $("cmp-resultado").hidden = !c;
  if (!c) return;
  if (opcoesTipoDe !== c.n) {
    opcoesTipoDe = c.n;
    $("cmp-figuras").innerHTML = htmlFigurasComparacao(c);
    $("cmp-tipo").innerHTML = htmlOpcoesTipo(c);
  }
  $("cmp-tipo").value = sec.tipo;
  const linhas = filtradas();
  const mostradas = Math.min(linhas.length, sec.limiteComparacao);
  const total = plural(linhas.length, "alteração", "alterações");
  $("cmp-resumo").textContent = mostradas < linhas.length ? `A mostrar ${numero(mostradas)} de ${total}.` : `${total}.`;
  $("cmp-linhas").innerHTML = htmlLinhasComparacao(linhas.slice(0, mostradas));
  $("cmp-mais").hidden = mostradas >= linhas.length;
}

function filtrarComparacao(tipo) {
  sec.tipo = tipo;
  sec.limiteComparacao = PASSO_COMPARACAO;
  renderSecoes();
}

function mostrarMaisComparacao() {
  const antes = sec.limiteComparacao;
  sec.limiteComparacao += PASSO_COMPARACAO;
  renderSecoes();
  $("cmp-linhas").querySelectorAll("tr[tabindex]")[antes]?.focus();
}

// «Alterações» na linha do tempo: compara com a versão anterior e leva o foco à comparação.
function verAlteracoes(id) {
  const ids = estado.manifesto.versoes.map((v) => v.id);
  const i = ids.indexOf(id);
  if (i < 1) return;
  $("h-comparar").focus();
  comparar(ids[i - 1], id);
}

function copiarComparacao() {
  if (!sec.comparacao) return;
  const linhas = filtradas();
  const n = plural(linhas.length, "linha copiada", "linhas copiadas");
  copiar(csv([["codigo", "alteracao", "antes", "depois"], ...linhas]), `Comparação copiada (${n})`);
}

// ---------------------------------------------------------------- da sugestão à versão

function htmlAcoesContribuir() {
  const repo = estado.manifesto.repo;
  if (!repo) return `<button class="btn pri" type="button" disabled>Propor novo código</button>${LOCAL}`;
  const formulario = (modelo) => escapar(`https://github.com/${repo}/issues/new?template=${modelo}`);
  return `<a class="btn pri" href="${escapar(urlProporCodigo(repo))}">Propor novo código</a><p class="nota">Também pode abrir os formulários vazios: <a href="${formulario("alterar-titulo.yml")}">Alterar título</a> ou <a href="${formulario("novo-codigo.yml")}">Novo código</a>.</p>`;
}

function renderContribuir() {
  $("contribuir-acoes").innerHTML = htmlAcoesContribuir();
}

// ---------------------------------------------------------------- descarregar

// As linhas da tabela aberta na versão mostrada, pela ordem do CSV.
function termosDaTabela() {
  return estado.indice.dados.termos.filter((t) => prefixo(t[0]) === estado.tabela);
}

function htmlDescarregar() {
  const id = estado.versao;
  const nome = escapar(nomeVersao(id));
  const repo = estado.manifesto.repo;
  const cartoes = [];
  if (id !== PROXIMA && repo) {
    const tag = `v${id}`;
    const release = escapar(`https://github.com/${repo}/releases/tag/${tag}`);
    cartoes.push(`<div class="dlc"><h3>Ficheiros oficiais</h3><p>Os ficheiros publicados com a versão ${nome}, na página da release ${escapar(tag)} no GitHub.</p><div class="acts"><a class="btn" href="${release}">Release ${escapar(tag)}</a></div></div>`);
  }
  const ficheiro = `SECClasS-${id}.csv`;
  // com o carimbo da construção (como os ficheiros de dados/); o nome guardado continua a ser `ficheiro`
  const caminho = escapar(carimbado(`descarregar/${encodeURIComponent(ficheiro)}`));
  const tabelas = plural(estado.indice.tabelas.length, "tabela", "tabelas");
  const proxima = id === PROXIMA ? " Ainda não é uma versão citável." : "";
  cartoes.push(`<div class="dlc"><h3>CSV de todas as tabelas</h3><p>As ${escapar(tabelas)} da versão ${nome} num só ficheiro (UTF-8): código, títulos PT e EN, nível e origem.${proxima}</p><div class="acts"><a class="btn" href="${caminho}" download="${escapar(ficheiro)}">${escapar(ficheiro)}</a></div></div>`);
  const t = estado.tabela;
  if (t) {
    const info = infoTabela(t);
    const codigos = plural(termosDaTabela().length, "código", "códigos");
    cartoes.push(`<div class="dlc"><h3>CSV da tabela ${escapar(t)}</h3><p>${escapar(info?.nome ?? t)} na versão ${nome}: ${escapar(codigos)}, para colar numa folha de cálculo.</p><div class="acts"><button class="btn" type="button" data-copiar-tabela>Copiar CSV da tabela ${escapar(t)}</button></div></div>`);
  }
  return cartoes.join("");
}

function renderDescarregar() {
  $("descarregar").hidden = !estado.indice;
  if (!estado.indice) return;
  $("descarregar-lead").textContent = estado.versao === PROXIMA
    ? "Ficheiros da Próxima, gerados a partir das tabelas atuais. Ainda não são uma versão citável: para citar, use uma versão publicada."
    : `Ficheiros da versão ${nomeVersao(estado.versao)}. Para outra versão, mude-a no topo da página.`;
  $("descarregar-cartoes").innerHTML = htmlDescarregar();
}

function copiarTabela() {
  const linhas = termosDaTabela().map(([c, pt, en, origem]) => [c, pt ?? "", en ?? "", String(nivel(c)), origem ?? ""]);
  copiar(csv([["codigo", "titulo_pt", "titulo_en", "nivel", "origem"], ...linhas]), `CSV da tabela ${estado.tabela} copiado`);
}

// ---------------------------------------------------------------- cliques

// Os códigos (`data-codigo`) e as versões (`data-versao`) das secções são tratados por `aoClicar` em app.js.
function aoClicarSecoes(e) {
  const alvo = e.target.closest("[data-sug-mais], [data-comparar], [data-alteracoes], [data-cmp-mais], [data-copiar-comparacao], [data-copiar-tabela]");
  if (!alvo) return;
  const d = alvo.dataset;
  if ("sugMais" in d) return mostrarMaisSugestoes();
  if ("comparar" in d) return comparar($("cmp-de").value, $("cmp-para").value);
  if ("alteracoes" in d) return verAlteracoes(d.alteracoes);
  if ("cmpMais" in d) return mostrarMaisComparacao();
  if ("copiarComparacao" in d) return copiarComparacao();
  if ("copiarTabela" in d && estado.indice && estado.tabela) return copiarTabela();
}
