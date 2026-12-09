// Página do SECClasS: carrega `dados/`, guarda o estado num só objeto e desenha-o com `render()`.
// As funções `html…` (e `realcar`, `chipVersao`, `numero`) devolvem HTML já escapado; são as únicas
// que se interpolam em `innerHTML` (tests/test_site_js.py verifica-o). O texto dos dados passa sempre
// por `escapar`. Não há manipuladores embutidos: os cliques são tratados por delegação em `aoClicar`.
// As secções por baixo do cartão (sugestões em aberto, versões, contribuir, descarregar) estão em secoes.js.
import {
  escapar, dobrar, normalizarCodigo, pai, nivel, pesquisar, primeiraVersao, lerLigacao, fazerLigacao,
  sugestoesEmEspera, ancestralExistente, urlSugerirTitulo, urlProporSubcodigo, destinoDaLigacao, comCarimbo,
} from "./logica.js";
import { iniciarSecoes, renderSecoes } from "./secoes.js";

const PASSO = 200; // resultados da pesquisa por página («Mostrar mais» junta outros tantos)
const PROXIMA = "proxima";
const TIPOS = {
  titulo_pt: "Título PT alterado",
  titulo_en: "Título EN alterado",
  en_acrescentado: "Título EN acrescentado",
  novo: "Código criado",
  removido: "Código removido",
};
const TIPOS_SUGESTAO = { titulo: "novo título", novo: "novo código" };
const FORMATO_DATA = new Intl.DateTimeFormat("pt-PT", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
// As horas (da lista guardada, das sugestões) mostram-se em Lisboa, venham de onde vierem.
const FORMATO_DIA_LISBOA = new Intl.DateTimeFormat("pt-PT", { day: "numeric", month: "long", year: "numeric", timeZone: "Europe/Lisbon" });
const FORMATO_HORA_LISBOA = new Intl.DateTimeFormat("pt-PT", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Lisbon" });
const CHAVE_SUGESTOES = "secclass-sugestoes:"; // + repo, em sessionStorage: {t, prs}
const VALIDADE_SUGESTOES = 5 * 60 * 1000;
const PAGINAS_PRS = 5; // até 500 PRs abertos (a API sem autenticação dá 60 pedidos por hora)

const $ = (id) => document.getElementById(id);

// O estado da página. Quem o muda chama `render()` (ou uma das suas partes) a seguir.
const estado = {
  manifesto: null, // dados/manifesto.json
  versao: null, // id da versão mostrada ("2.0", "proxima")
  indice: null, // a versão mostrada, indexada por `indexar`
  aCarregar: null, // id da versão pedida que ainda não chegou
  erro: null, // texto do último erro de carregamento
  diferencas: null, // dados/diferencas.json, ou null enquanto não chega
  diferencasFalharam: false,
  tabela: null, // prefixo da aba aberta
  selecionado: null, // código mostrado no cartão
  consulta: "", // texto da pesquisa
  limite: PASSO, // quantos resultados mostrar
  abertos: new Set(), // códigos abertos na árvore (os de nível 2 estão sempre à vista)
  sugestoes: null, // {itens, fonte: "github" | "guardada" | "indisponivel", obtido}, ou null enquanto não chegam
  revisao: 0, // sobe sempre que chegam dados depois do primeiro desenho (as secções redesenham-se)
};

// ---------------------------------------------------------------- dados

const ficheiros = new Map(); // url (já com o carimbo) -> promessa do JSON: cada ficheiro descarrega-se uma vez
const indices = new Map(); // id da versão -> índice

// O Pages serve tudo com `max-age=600`. O manifesto pede-se sempre de novo (`no-cache`) e os outros
// ficheiros de dados/ (e o CSV) levam a data da construção que ele indica: quem volta ao site nunca
// junta ficheiros de construções diferentes.
const carimbado = (caminho) => comCarimbo(caminho, estado.manifesto?.construido);

function obterJson(url, opcoes) {
  if (!ficheiros.has(url)) {
    const pedido = fetch(url, opcoes).then((r) => {
      if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
      return r.json();
    });
    pedido.catch(() => ficheiros.delete(url)); // um pedido falhado pode repetir-se
    ficheiros.set(url, pedido);
  }
  return ficheiros.get(url);
}

// Cada versão indexada pode tornar conhecidos os dados de `main` (por isso sobe `revisao`).
async function carregarVersao(id) {
  if (!indices.has(id)) {
    indices.set(id, indexar(await obterJson(carimbado(`dados/${encodeURIComponent(id)}.json`))));
    estado.revisao++;
  }
  return indices.get(id);
}

// O termo de cada código, os filhos de cada código e as raízes de cada tabela, pela ordem do CSV.
// Raiz é um código de nível 2, ou um código cujo pai falta nesta versão (para não ficar escondido).
function indexar(dados) {
  if (!Array.isArray(dados?.termos) || !Array.isArray(dados?.tabelas)) throw new Error("ficheiro de versão inválido");
  const porCodigo = new Map(dados.termos.map((t) => [t[0], t]));
  const filhos = new Map();
  const raizes = new Map();
  const contagem = new Map();
  for (const t of dados.termos) {
    const tabela = prefixo(t[0]);
    const p = pai(t[0]);
    contagem.set(tabela, (contagem.get(tabela) ?? 0) + 1);
    const [mapa, chave] = p !== null && porCodigo.has(p) ? [filhos, p] : [raizes, tabela];
    if (!mapa.has(chave)) mapa.set(chave, []);
    mapa.get(chave).push(t);
  }
  const tabelas = [...dados.tabelas].sort((a, b) => a.ordem - b.ordem);
  return { dados, tabelas, porCodigo, filhos, raizes, contagem };
}

// Pedido depois de a página estar desenhada: a pesquisa e a árvore não esperam por ele.
// Se falhar, volta a tentar-se na próxima mudança de versão.
async function carregarDiferencas() {
  if (estado.diferencas) return;
  try {
    estado.diferencas = await obterJson(carimbado("dados/diferencas.json"));
    estado.diferencasFalharam = false;
  } catch {
    estado.diferencasFalharam = true;
  }
  estado.revisao++;
  render();
  carregarMain();
}

// ---------------------------------------------------------------- `main` (as tabelas mais recentes)

// Os botões do cartão e a lista de sugestões partem de `main`: a Próxima, se existir, senão a última versão.
const idMain = () => versoes().at(-1)?.id ?? null;

// As alterações <atual> -> Próxima de diferencas.json, por código; null sem esse par.
let ateProxima = { de: null, mapa: null };
function alteracoesAteProxima() {
  if (ateProxima.de !== estado.diferencas) {
    const par = estado.diferencas?.find((p) => p.de === estado.manifesto.atual && p.para === PROXIMA);
    const mapa = par ? new Map() : null;
    for (const a of par?.alteracoes ?? []) {
      if (!mapa.has(a[0])) mapa.set(a[0], []);
      mapa.get(a[0]).push(a);
    }
    ateProxima = { de: estado.diferencas, mapa };
  }
  return ateProxima.mapa;
}

// O código em `main`: {existe, titulo}, ou null enquanto não se sabe. A mostrar a última versão
// publicada com uma Próxima, deduz-se da versão mostrada e de diferencas.json (sem outro ficheiro).
function termoMain(codigo) {
  const indice = indices.get(idMain());
  if (indice) {
    const t = indice.porCodigo.get(codigo);
    return { existe: Boolean(t), titulo: t?.[1] ?? null };
  }
  const atual = estado.manifesto.atual;
  const mapa = estado.indice && atual && estado.versao === atual ? alteracoesAteProxima() : null;
  if (!mapa) return null;
  const t = estado.indice.porCodigo.get(codigo);
  const main = { existe: Boolean(t), titulo: t?.[1] ?? null };
  for (const [, tipo, , depois] of mapa.get(codigo) ?? []) {
    if (tipo === "removido") Object.assign(main, { existe: false, titulo: null });
    else if (tipo === "novo" || tipo === "titulo_pt") Object.assign(main, { existe: true, titulo: depois });
  }
  return main;
}

// O ficheiro de `main` carrega-se depois do primeiro desenho, e só quando não dá para o deduzir:
// com uma versão antiga à vista, ou se diferencas.json falhar.
let mainPedida = false;
async function carregarMain() {
  const id = idMain();
  if (!id || indices.has(id) || mainPedida || !estado.indice) return;
  const atual = estado.manifesto.atual;
  if (estado.versao === atual && !estado.diferencasFalharam && (!estado.diferencas || alteracoesAteProxima())) return;
  mainPedida = true;
  try {
    await carregarVersao(id);
  } catch {
    mainPedida = false; // volta a tentar-se na próxima mudança de versão
    return;
  }
  render();
}

// O nome e a ordem de uma tabela, na versão mostrada ou, se lá faltar, em `main`.
function infoTabela(p) {
  for (const indice of [estado.indice, indices.get(idMain())]) {
    const t = indice?.tabelas.find((x) => x.prefixo === p);
    if (t) return t;
  }
  return null;
}

// ---------------------------------------------------------------- sugestões em espera

// Os PRs abertos, lidos do GitHub (guardados 5 minutos na sessão). Em qualquer falha, a lista
// guardada na construção do site; sem ela, a lista fica indisponível. Nunca bloqueia o primeiro desenho.
async function carregarSugestoes() {
  const repo = estado.manifesto.repo;
  let itens = null;
  let fonte = "github";
  let obtido = null;
  if (repo) {
    try {
      let prs = lerPrsGuardados(repo);
      const vivos = !prs;
      if (vivos) prs = await prsAbertos(repo);
      itens = sugestoesValidas(prs);
      if (vivos) guardarPrs(repo, prs);
    } catch {
      itens = null;
    }
  }
  if (!itens) {
    try {
      const copia = await obterJson(carimbado("dados/sugestoes.json"));
      if (copia?.obtido && !Number.isNaN(Date.parse(copia.obtido))) {
        itens = sugestoesValidas(copia.prs);
        obtido = copia.obtido;
      }
    } catch {
      itens = null;
    }
    fonte = itens ? "guardada" : "indisponivel";
  }
  estado.sugestoes = { itens: itens ?? [], fonte, obtido };
  estado.revisao++;
  render();
}

// A confiança e a leitura dos registos são de `sugestoesEmEspera`; aqui só se afastam itens mal formados.
function sugestoesValidas(prs) {
  if (!Array.isArray(prs)) throw new Error("lista de PRs inválida");
  return sugestoesEmEspera(prs).filter((s) => typeof s.codigo === "string" && typeof s.para === "string");
}

async function prsAbertos(repo) {
  const prs = [];
  for (let pagina = 1; pagina <= PAGINAS_PRS; pagina++) {
    const url = `https://api.github.com/repos/${repo}/pulls?state=open&per_page=100&page=${pagina}`;
    const r = await fetch(url, { headers: { Accept: "application/vnd.github+json" } });
    if (r.status !== 200) throw new Error(`${url}: HTTP ${r.status}`);
    const lote = await r.json();
    if (!Array.isArray(lote)) throw new Error(`${url}: resposta inesperada`);
    prs.push(...lote.map(reduzirPr));
    if (lote.length < 100) break;
  }
  return prs;
}

// Só os campos que `sugestoesEmEspera` lê (os mesmos de dados/sugestoes.json), para caber na sessão.
function reduzirPr(pr) {
  return {
    number: pr?.number, html_url: pr?.html_url, created_at: pr?.created_at, body: pr?.body,
    user: { login: pr?.user?.login },
    head: { repo: { full_name: pr?.head?.repo?.full_name } },
    base: { repo: { full_name: pr?.base?.repo?.full_name } },
  };
}

// sessionStorage pode faltar ou falhar (modo privado, quota): nesse caso, não se guarda nada.
function lerPrsGuardados(repo) {
  try {
    const guardado = JSON.parse(sessionStorage.getItem(CHAVE_SUGESTOES + repo) ?? "null");
    const idade = Date.now() - guardado?.t;
    return idade >= 0 && idade < VALIDADE_SUGESTOES && Array.isArray(guardado.prs) ? guardado.prs : null;
  } catch {
    return null;
  }
}

function guardarPrs(repo, prs) {
  try {
    sessionStorage.setItem(CHAVE_SUGESTOES + repo, JSON.stringify({ t: Date.now(), prs }));
  } catch {
    // sem sessão: a próxima visita volta a perguntar ao GitHub
  }
}

// Os pontos e o cartão só mostram sugestões na versão atual e na Próxima.
const mostraSugestoes = () => Boolean(estado.indice) && (estado.versao === PROXIMA || estado.versao === estado.manifesto.atual);

// As sugestões em espera de cada código da versão mostrada. Um código novo proposto conta
// no seu ascendente mais próximo que existe nessa versão (o pai pode ser também só proposto).
let porCodigo = { sugestoes: null, indice: null, mapa: null };
function sugestoesPorCodigo() {
  if (!mostraSugestoes() || !estado.sugestoes) return null;
  if (porCodigo.sugestoes !== estado.sugestoes || porCodigo.indice !== estado.indice) {
    const existe = (c) => estado.indice.porCodigo.has(c);
    const mapa = new Map();
    for (const s of estado.sugestoes.itens) {
      const onde = s.tipo === "novo" ? ancestralExistente(s.codigo, existe) : s.codigo;
      if (onde === null || !existe(onde)) continue;
      if (!mapa.has(onde)) mapa.set(onde, []);
      mapa.get(onde).push(s);
    }
    porCodigo = { sugestoes: estado.sugestoes, indice: estado.indice, mapa };
  }
  return porCodigo.mapa;
}

// ---------------------------------------------------------------- ajudas

const prefixo = (codigo) => codigo.split("_")[0];
const versoes = () => estado.manifesto.versoes;
const idsVersoes = () => versoes().map((v) => v.id);
const publicadas = () => versoes().filter((v) => v.id !== PROXIMA);
const infoVersao = (id) => versoes().find((v) => v.id === id) ?? null;
const versaoPadrao = () => estado.manifesto.atual ?? versoes().at(-1)?.id ?? null;
const versaoLigacao = () => (estado.versao === versaoPadrao() ? null : estado.versao);
const nomeVersao = (id) => (id === PROXIMA ? "Próxima" : id);
const tabelaDe = (codigo) => estado.indice.tabelas.find((t) => t.prefixo === prefixo(codigo)) ?? null;
const estreito = () => matchMedia("(max-width: 860px)").matches;
const suave = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

// Datas "AAAA-MM-DD" (ou ISO com hora) em pt-PT, sem mudar de dia com o fuso horário.
function formatarData(texto) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(texto ?? "");
  return m ? FORMATO_DATA.format(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]))) : "";
}

// Data e hora ISO (UTC) em Lisboa: «8 de dezembro de 2026, 10:00».
function formatarDataHora(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : `${FORMATO_DIA_LISBOA.format(d)}, ${FORMATO_HORA_LISBOA.format(d)}`;
}

function formatarDia(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : FORMATO_DIA_LISBOA.format(d);
}

function numero(n) {
  return Number(n).toLocaleString("pt-PT");
}

const plural = (n, um, varios) => `${numero(n)} ${n === 1 ? um : varios}`;

function chipVersao(id) {
  return `<span class="vchip${id === PROXIMA ? " nx" : ""}">${escapar(nomeVersao(id))}</span>`;
}

function ligacaoCodigo(codigo, conteudo, classe = "") {
  const href = escapar(fazerLigacao(versaoLigacao(), codigo));
  return `<a href="${href}" data-codigo="${escapar(codigo)}"${classe}>${conteudo}</a>`;
}

function botaoVersao(id, texto, classe = "btn sm") {
  return `<button class="${classe}" type="button" data-versao="${escapar(id)}">${escapar(texto)}</button>`;
}

// O que se realça nos resultados: a consulta dobrada (títulos) e na forma de código
// («pr 20.85» -> «pr_20_85»), como `pesquisar` a compara.
function agulhas(consulta) {
  const q = consulta.trim();
  return { titulo: dobrar(q), codigo: normalizarCodigo(q) };
}

// Um resultado que só corresponde pelo título EN (nem pelo código nem pelo PT) mostra também o EN.
function soPeloIngles([codigo, pt, en], marcas) {
  return !dobrar(codigo).includes(marcas.codigo) && !dobrar(pt).includes(marcas.titulo) && dobrar(en).includes(marcas.titulo);
}

// O texto escapado com a primeira ocorrência de `agulha` (já dobrada) dentro de <mark>.
// Compara sem acentos nem maiúsculas («acucar» realça «Açúcar») e escapa cada pedaço à parte.
function realcar(texto, agulha) {
  const s = String(texto ?? "");
  if (!agulha) return escapar(s);
  let dobrado = "";
  const inicio = [];
  const fim = [];
  for (let i = 0; i < s.length; ) {
    const letra = String.fromCodePoint(s.codePointAt(i));
    const d = dobrar(letra);
    for (let k = 0; k < d.length; k++) {
      inicio.push(i);
      fim.push(i + letra.length);
    }
    dobrado += d;
    i += letra.length;
  }
  const k = dobrado.indexOf(agulha);
  if (k < 0) return escapar(s);
  const a = inicio[k];
  let b = fim[k + agulha.length - 1];
  while (b < s.length && dobrar(s[b]) === "") b++; // acentos soltos ficam com a letra
  return `${escapar(s.slice(0, a))}<mark>${escapar(s.slice(a, b))}</mark>${escapar(s.slice(b))}`;
}

// ---------------------------------------------------------------- banda, aviso e rodapé

function htmlOpcoesVersao() {
  const opcoes = publicadas()
    .map((v) => [v.id, v.id === estado.manifesto.atual ? `${v.id} (atual)` : v.id])
    .reverse();
  const proxima = infoVersao(PROXIMA);
  if (proxima) opcoes.unshift([PROXIMA, `Próxima (${numero(proxima.n)})`]);
  return opcoes.map(([id, rotulo]) => `<option value="${escapar(id)}">${escapar(rotulo)}</option>`).join("");
}

function htmlFiguras() {
  if (!estado.indice) return "";
  const { tabelas, dados } = estado.indice;
  return [
    [tabelas.length, "tabela", "tabelas"],
    [dados.termos.length, "termo", "termos"],
    [publicadas().length, "versão publicada", "versões publicadas"],
  ]
    .map(([n, um, varios]) => `<div><b>${numero(n)}</b><span>${n === 1 ? um : varios}</span></div>`)
    .join("");
}

function renderBanda() {
  $("ficticio").hidden = !estado.manifesto.ficticio;
  $("versao").value = estado.aCarregar ?? estado.versao ?? "";
  $("figuras").innerHTML = htmlFiguras();
}

function htmlAviso() {
  if (estado.erro) return `<span>${escapar(estado.erro)}</span>`;
  if (estado.aCarregar || !estado.versao) return "<span>A carregar…</span>";
  const atual = estado.manifesto.atual;
  const proxima = infoVersao(PROXIMA);
  if (estado.versao === PROXIMA) {
    const desde = atual ? ` desde a ${escapar(atual)}` : "";
    const voltar = atual ? botaoVersao(atual, "Ver versão atual") : "";
    return `<span><b>Próxima versão, ainda não publicada:</b> ${plural(proxima.n, "código alterado", "códigos alterados")}${desde}.</span>${voltar}`;
  }
  const data = escapar(formatarData(infoVersao(estado.versao).data));
  if (estado.versao === atual) {
    const ver = proxima ? botaoVersao(PROXIMA, `Ver próxima versão (${numero(proxima.n)})`) : "";
    return `<span><b>Versão atual: ${escapar(atual)}</b>, publicada a ${data}.</span>${ver}`;
  }
  const voltar = atual ? botaoVersao(atual, "Ver versão atual") : "";
  return `<span><b>Está a ver a versão ${escapar(estado.versao)}</b> (${data}).</span>${voltar}`;
}

// O aviso é uma região `status`: só se reescreve quando muda, para não se repetir no leitor de ecrã.
function renderAviso() {
  const aviso = $("aviso");
  const chave = [estado.erro, estado.aCarregar, estado.versao].join("|");
  if (aviso.dataset.chave === chave) return;
  aviso.dataset.chave = chave;
  const atual = !estado.erro && !estado.aCarregar && estado.versao && estado.versao === estado.manifesto?.atual;
  aviso.className = `notice${estado.erro ? " err" : atual ? " cur" : ""}`;
  aviso.innerHTML = htmlAviso();
}

function renderRodape() {
  const repo = estado.manifesto.repo;
  $("fonte").hidden = !repo;
  if (repo) $("ligacao-repo").href = `https://github.com/${repo}`;
  const gerado = formatarData(estado.manifesto.construido);
  $("rodape-versao").textContent = estado.versao ? `Versão ${nomeVersao(estado.versao)} · site gerado a ${gerado}` : "";
}

// ---------------------------------------------------------------- abas, árvore e resultados

function htmlAbas() {
  const pesquisa = Boolean(estado.consulta.trim());
  return estado.indice.tabelas
    .map((t) => {
      const premida = !pesquisa && t.prefixo === estado.tabela;
      const n = numero(estado.indice.contagem.get(t.prefixo) ?? 0);
      return `<button class="tab" type="button" data-tabela="${escapar(t.prefixo)}" aria-pressed="${premida}" title="${escapar(t.nome)}">${escapar(t.prefixo)}<small>${n}</small></button>`;
    })
    .join("");
}

// As linhas à vista da árvore: as raízes e, debaixo de cada código aberto, os seus filhos.
function linhasVisiveis() {
  const { raizes, filhos } = estado.indice;
  const saida = [];
  const visitar = (t) => {
    saida.push(t);
    if (estado.abertos.has(t[0])) for (const f of filhos.get(t[0]) ?? []) visitar(f);
  };
  for (const t of raizes.get(estado.tabela) ?? []) visitar(t);
  return saida;
}

function htmlLinha(termo, arvore, marcas) {
  const [codigo, titulo, en] = termo;
  const on = codigo === estado.selecionado;
  let alternar = "";
  if (arvore && estado.indice.filhos.has(codigo)) {
    const aberto = estado.abertos.has(codigo);
    const rotulo = `${aberto ? "Recolher" : "Expandir"} ${escapar(codigo)}`;
    alternar = `<button class="tog" type="button" data-alternar="${escapar(codigo)}" aria-expanded="${aberto}" aria-label="${rotulo}">${aberto ? "▾" : "▸"}</button>`;
  } else if (arvore) {
    alternar = '<span class="tog" aria-hidden="true"></span>';
  }
  const codigoHtml = marcas ? realcar(codigo, marcas.codigo) : escapar(codigo);
  let tituloHtml = marcas ? realcar(titulo, marcas.titulo) : escapar(titulo);
  if (marcas && soPeloIngles(termo, marcas)) tituloHtml += `<span class="ten" lang="en">${realcar(en, marcas.titulo)}</span>`;
  const ponto = sugestoesPorCodigo()?.has(codigo)
    ? '<span class="dot" title="Com sugestões em espera"><span class="vh">, com sugestões em espera</span></span>'
    : "";
  const tabela = arvore ? "" : `<span class="tw">${escapar(prefixo(codigo))}</span>`;
  const lado = ponto || tabela ? `<span class="lado">${ponto}${tabela}</span>` : "";
  const classes = `row${arvore ? "" : " res"}${on ? " on" : ""}`;
  const atributos = arvore ? ` data-nivel="${nivel(codigo)}"` : "";
  return `<div class="${classes}"${atributos}>${alternar}<button class="sel" type="button" data-codigo="${escapar(codigo)}"${on ? ' aria-current="true"' : ""}><span class="code">${codigoHtml}</span><span class="tt">${tituloHtml}</span>${lado}</button></div>`;
}

function htmlLista(busca) {
  if (!busca) {
    const linhas = linhasVisiveis();
    if (!linhas.length) return '<p class="empty">Esta tabela não tem códigos nesta versão.</p>';
    return linhas.map((t) => htmlLinha(t, true, null)).join("");
  }
  if (!busca.total) {
    const q = escapar(estado.consulta.trim());
    return `<p class="empty">Nenhum código corresponde a «${q}» na versão ${escapar(nomeVersao(estado.versao))}.</p>`;
  }
  const marcas = agulhas(estado.consulta);
  const mais = busca.total > busca.resultados.length
    ? '<div class="more"><button class="btn sm" type="button" data-mais>Mostrar mais</button></div>'
    : "";
  return busca.resultados.map((t) => htmlLinha(t, false, marcas)).join("") + mais;
}

function textoSobreLista(busca) {
  if (!busca) {
    const t = estado.indice.tabelas.find((x) => x.prefixo === estado.tabela);
    return t ? t.descricao || t.nome : "";
  }
  if (busca.total > busca.resultados.length) {
    return `A mostrar ${numero(busca.resultados.length)} de ${numero(busca.total)} resultados em todas as tabelas.`;
  }
  return `${plural(busca.total, "resultado", "resultados")} em todas as tabelas.`;
}

function renderAbas() {
  $("abas").innerHTML = htmlAbas();
}

function renderLista() {
  const consulta = estado.consulta.trim();
  const busca = consulta ? pesquisar(estado.indice.dados.termos, consulta, estado.limite) : null;
  $("nome-tabela").textContent = textoSobreLista(busca);
  $("lista").innerHTML = htmlLista(busca);
}

// Põe a linha do código à vista dentro da lista, sem mexer no resto da página.
function rolarAteLinha(codigo) {
  const lista = $("lista");
  const botao = codigo ? lista.querySelector(`.sel[data-codigo="${CSS.escape(codigo)}"]`) : null;
  if (!botao) return;
  const linha = botao.parentElement;
  const topo = linha.offsetTop;
  const altura = linha.offsetHeight;
  if (topo < lista.scrollTop || topo + altura > lista.scrollTop + lista.clientHeight) {
    lista.scrollTop = topo - (lista.clientHeight - altura) / 2;
  }
}

// ---------------------------------------------------------------- cartão do código

function htmlMigalhas(codigo) {
  const tabela = tabelaDe(codigo);
  const passos = [];
  for (let p = pai(codigo); p !== null; p = pai(p)) {
    const t = estado.indice.porCodigo.get(p);
    const passo = t ? ligacaoCodigo(p, `${escapar(p)} ${escapar(t[1])}`) : `<span>${escapar(p)}</span>`;
    passos.unshift(`<span aria-hidden="true">›</span>${passo}`);
  }
  const nome = escapar(tabela ? tabela.nome : prefixo(codigo));
  return `<nav class="crumb" aria-label="Hierarquia"><span>${nome}</span>${passos.join("")}</nav>`;
}

// Onde existe um código que falta na versão mostrada (a primeira versão em que aparece).
function htmlOndeExiste(codigo) {
  if (!estado.diferencas) {
    return estado.diferencasFalharam ? "" : '<p class="cen">A procurar noutras versões…</p>';
  }
  const id = primeiraVersao(codigo, idsVersoes(), estado.diferencas, estado.versao, false);
  if (!id) return '<p class="cen">Este código não existe em nenhuma versão.</p>';
  const nome = nomeVersao(id);
  return `<p class="cen">Existe na versão ${escapar(nome)}.</p><div class="acts">${botaoVersao(id, `Ver versão ${nome}`, "btn pri")}</div>`;
}

function htmlCabecaCartao(codigo, termo) {
  if (!codigo) return '<p class="muted">Selecione um código na lista.</p>';
  if (!termo) {
    const versao = escapar(nomeVersao(estado.versao));
    return `${htmlMigalhas(codigo)}<div class="bigcode">${escapar(codigo)}</div><h2 class="ctitle" id="cartao-titulo" tabindex="-1">Não existe na versão ${versao}</h2>${htmlOndeExiste(codigo)}`;
  }
  const [, pt, en, origem] = termo;
  const nacional = origem === "secclass" ? '<span class="nchip">Termo nacional</span>' : "";
  return `${htmlMigalhas(codigo)}<div class="bigcode">${escapar(codigo)}${nacional}</div><h2 class="ctitle" id="cartao-titulo" tabindex="-1">${escapar(pt)}</h2><p class="cen" lang="en">${escapar(en || "—")}</p>`;
}

function htmlLigacoesCartao(codigo, termo) {
  if (!codigo) return "";
  const copiar = '<button class="btn" type="button" data-copiar-ligacao>Copiar ligação</button>';
  if (!termo || termo[3] !== "uniclass") return copiar;
  const taxon = escapar(encodeURIComponent(codigo.toLowerCase()));
  return `${copiar}<a class="btn" href="https://uniclass.thenbs.com/taxon/${taxon}">Ver na Uniclass</a>`;
}

const LOCAL = '<p class="nota">Pré-visualização local: sem repositório no GitHub, os formulários estão desligados.</p>';

// «Sugerir novo título» e «Propor subcódigo» partem sempre de `main`. Ficam de fora enquanto não se
// sabe se o código lá existe, e se não existir: nunca apontam para um código ou título antigo.
function htmlAcoesCartao(codigo, termo) {
  if (!codigo) return "";
  const main = termoMain(codigo);
  if (!main) return "";
  if (!main.existe) {
    return termo ? '<p class="nota">Este código já não existe nas tabelas mais recentes, por isso não recebe sugestões.</p>' : "";
  }
  const nota = estado.versao === idMain()
    ? ""
    : `<p class="nota">As sugestões partem das tabelas mais recentes (${escapar(nomeVersao(idMain()))}), não da versão ${escapar(nomeVersao(estado.versao))}.</p>`;
  const repo = estado.manifesto.repo;
  if (!repo) {
    return `<button class="btn pri" type="button" disabled>Sugerir novo título</button><button class="btn" type="button" disabled>Propor subcódigo</button>${LOCAL}${nota}`;
  }
  const titulo = escapar(urlSugerirTitulo(repo, codigo, main.titulo));
  const subcodigo = escapar(urlProporSubcodigo(repo, codigo));
  return `<a class="btn pri" href="${titulo}">Sugerir novo título</a><a class="btn" href="${subcodigo}">Propor subcódigo</a>${nota}`;
}

// A ligação para a discussão (o PR): só endereços https://github.com/ da API viram `href`.
function htmlLigacaoPr(s, texto = "ver discussão") {
  if (typeof s.url === "string" && /^https:\/\/github\.com\//.test(s.url)) return `<a href="${escapar(s.url)}">${escapar(texto)}</a>`;
  return escapar(`#${s.numero}`);
}

// De onde vem a lista: «Lista de <data>» (a cópia da construção) ou que não está disponível.
function htmlFonteSugestoes() {
  const s = estado.sugestoes;
  if (!s || s.fonte === "github") return "";
  if (s.fonte === "guardada") return `<p class="muted">Lista de ${escapar(formatarDataHora(s.obtido))}.</p>`;
  const repo = estado.manifesto.repo;
  const ver = repo ? ` <a href="${escapar(`https://github.com/${repo}/pulls`)}">Ver as pull requests no GitHub</a>.` : "";
  return `<p class="muted">A lista de sugestões não está disponível agora.${ver}</p>`;
}

function htmlItemEspera(s) {
  const novo = s.tipo === "novo";
  const jaExiste = novo && termoMain(s.codigo)?.existe ? ' <span class="chip">já existe</span>' : "";
  const codigo = novo ? `<span class="mono">${escapar(s.codigo)}</span> ` : "";
  const en = novo && s.titulo_en ? `<br><span class="d" lang="en">${escapar(s.titulo_en)}</span>` : "";
  const quem = [formatarDia(s.criada), s.autor ? `@${s.autor}` : ""].filter(Boolean).map(escapar).join(" · ");
  const tipo = escapar(TIPOS_SUGESTAO[s.tipo] ?? s.tipo);
  return `<div class="pend"><b>${tipo}</b>${jaExiste}<br>${codigo}«${escapar(s.para)}»${en}<span class="hint">${quem ? `${quem} · ` : ""}${htmlLigacaoPr(s)}</span></div>`;
}

function htmlSugestoesCartao(codigo) {
  let corpo;
  if (!mostraSugestoes()) corpo = '<p class="muted">Veja a versão atual para ver as sugestões em espera.</p>';
  else if (!estado.sugestoes) corpo = '<p class="muted">A carregar…</p>';
  else if (estado.sugestoes.fonte === "indisponivel") corpo = htmlFonteSugestoes();
  else {
    const itens = sugestoesPorCodigo().get(codigo) ?? [];
    const lista = itens.length ? itens.map(htmlItemEspera).join("") : '<p class="muted">Nenhuma sugestão em espera para este código.</p>';
    corpo = lista + htmlFonteSugestoes(); // «Lista de <data>» também sem sugestões
  }
  return `<h3>Sugestões em espera</h3>${corpo}`;
}

function htmlPrimeiraVersao(codigo) {
  if (!estado.diferencas) return estado.diferencasFalharam ? "—" : "A carregar…";
  const id = primeiraVersao(codigo, idsVersoes(), estado.diferencas, estado.versao, true);
  return id ? chipVersao(id) : "—";
}

function htmlDetalhes(termo) {
  if (!termo) return "";
  const codigo = termo[0];
  const tabela = tabelaDe(codigo);
  const p = pai(codigo);
  let paiHtml = "—";
  if (p !== null) {
    paiHtml = estado.indice.porCodigo.has(p) ? ligacaoCodigo(p, escapar(p), ' class="mono"') : `<span class="mono">${escapar(p)}</span>`;
  }
  return `<h3>Detalhes</h3><dl class="meta">
    <dt>Tabela</dt><dd>${escapar(prefixo(codigo))} · ${escapar(tabela ? tabela.nome : "")}</dd>
    <dt>Nível</dt><dd>${numero(nivel(codigo))}</dd>
    <dt>Código-pai</dt><dd>${paiHtml}</dd>
    <dt>Aparece pela primeira vez na</dt><dd>${htmlPrimeiraVersao(codigo)}</dd>
  </dl>`;
}

function htmlSubcodigos(termo) {
  if (!termo) return "";
  const filhos = estado.indice.filhos.get(termo[0]) ?? [];
  const itens = filhos.map(([c, pt]) => `<li>${ligacaoCodigo(c, `<span class="kc">${escapar(c)}</span><span>${escapar(pt)}</span>`)}</li>`);
  const lista = filhos.length ? `<ul class="kids">${itens.join("")}</ul>` : '<p class="muted">Este é o nível mais detalhado.</p>';
  return `<h3>Subcódigos (${numero(filhos.length)})</h3>${lista}`;
}

function htmlMudanca([, tipo, antes, depois]) {
  if (tipo === "titulo_pt") return `<span class="old">${escapar(antes)}</span> → ${escapar(depois)}`;
  if (tipo === "titulo_en") return `<span class="old" lang="en">${escapar(antes)}</span> → <span lang="en">${escapar(depois)}</span>`;
  if (tipo === "en_acrescentado") return `<span lang="en">${escapar(depois)}</span>`;
  if (tipo === "removido") return `<span class="old">${escapar(antes)}</span>`;
  return escapar(depois); // novo
}

// Todas as alterações do código, da mais recente para a mais antiga, e a versão em que aparece.
// As que vêm depois da versão mostrada ficam esbatidas.
function htmlEntradasHistorico(codigo) {
  const ids = idsVersoes();
  const mostrada = ids.indexOf(estado.versao);
  const classe = (id) => (ids.indexOf(id) > mostrada ? ' class="later"' : "");
  const data = (id) => escapar(formatarData(infoVersao(id)?.data));
  const itens = [];
  for (const par of [...estado.diferencas].reverse()) {
    for (const a of par.alteracoes) {
      if (a[0] !== codigo) continue;
      const tipo = escapar(TIPOS[a[1]] ?? a[1]);
      const quando = data(par.para) ? ` ${data(par.para)}` : "";
      itens.push(`<li${classe(par.para)}><span class="d">${chipVersao(par.para)}${quando} · ${tipo}</span><br>${htmlMudanca(a)}</li>`);
    }
  }
  const existe = estado.indice.porCodigo.has(codigo);
  const primeira = primeiraVersao(codigo, ids, estado.diferencas, estado.versao, existe);
  if (primeira) {
    const quando = data(primeira) ? ` <span class="d">(${data(primeira)})</span>` : "";
    itens.push(`<li${classe(primeira)}>Na versão ${chipVersao(primeira)}${quando}</li>`);
  }
  return itens.length ? `<ul class="hist">${itens.join("")}</ul>` : '<p class="muted">Sem histórico.</p>';
}

function htmlHistorico(codigo) {
  if (!codigo) return "";
  let corpo;
  if (estado.diferencas) corpo = htmlEntradasHistorico(codigo);
  else if (estado.diferencasFalharam) corpo = '<p class="muted">Histórico indisponível.</p>';
  else corpo = '<p class="muted">A carregar o histórico…</p>';
  return `<h3>Histórico entre versões</h3>${corpo}`;
}

function renderCartao() {
  const codigo = estado.selecionado;
  const termo = codigo ? estado.indice.porCodigo.get(codigo) ?? null : null;
  $("cartao-cabeca").innerHTML = htmlCabecaCartao(codigo, termo);
  $("cartao-acoes").innerHTML = htmlAcoesCartao(codigo, termo);
  $("cartao-ligacoes").innerHTML = htmlLigacoesCartao(codigo, termo);
  $("cartao-detalhes").innerHTML = htmlDetalhes(termo);
  $("cartao-subcodigos").innerHTML = htmlSubcodigos(termo);
  $("cartao-sugestoes").innerHTML = htmlSugestoesCartao(codigo);
  $("cartao-historico").innerHTML = htmlHistorico(codigo);
  $("cartao-detalhes").hidden = !termo;
  $("cartao-subcodigos").hidden = !termo;
  $("cartao-sugestoes").hidden = !termo;
  $("cartao-historico").hidden = !codigo;
}

// ---------------------------------------------------------------- desenho

// Redesenhar com innerHTML tira o foco ao botão premido; devolve-o ao botão equivalente
// (o da mesma zona com o mesmo `data-…`): na lista, nas abas e nas secções por baixo do cartão.
function manterFoco(desenhar) {
  const ativo = document.activeElement;
  const zona = ativo?.closest?.("#lista, #abas, .band");
  const chave = zona ? Object.keys(ativo.dataset ?? {})[0] : undefined;
  desenhar();
  if (!chave || document.contains(ativo)) return;
  const atributo = chave.replace(/[A-Z]/g, (l) => `-${l.toLowerCase()}`);
  zona.querySelector(`[data-${atributo}="${CSS.escape(ativo.dataset[chave])}"]`)?.focus({ preventScroll: true });
}

function limparConteudo() {
  $("lista").innerHTML = "";
  $("cartao-cabeca").innerHTML = "";
}

function render() {
  manterFoco(() => {
    renderAviso();
    if (estado.erro && !estado.indice) limparConteudo();
    if (!estado.manifesto) return;
    renderBanda();
    renderRodape();
    renderSecoes();
    if (!estado.indice) return;
    renderAbas();
    renderLista();
    renderCartao();
  });
}

// ---------------------------------------------------------------- ações

function escreverLigacao(versao) {
  if (estado.selecionado) history.replaceState(null, "", fazerLigacao(versao, estado.selecionado));
}

// Mostra o código no cartão, abre os seus ascendentes na árvore e põe a linha à vista.
// `versao` é a que se escreve na ligação (por omissão, null na versão atual: a ligação segue-a).
function selecionar(codigo, { escrever = true, versao = versaoLigacao() } = {}) {
  estado.selecionado = codigo;
  if (estado.indice.contagem.has(prefixo(codigo))) estado.tabela = prefixo(codigo);
  if (estado.indice.porCodigo.has(codigo)) {
    for (let p = pai(codigo); p !== null; p = pai(p)) estado.abertos.add(p);
  }
  if (escrever) escreverLigacao(versao);
  render();
  rolarAteLinha(codigo);
}

function primeiroCodigo() {
  const { raizes, dados } = estado.indice;
  return raizes.get(estado.tabela)?.[0]?.[0] ?? dados.termos[0]?.[0] ?? null;
}

// Mostra a versão `id` com o código `codigo` (ou o primeiro da tabela, sem escrever a ligação).
// Sem `codigo` (undefined), fica o código selecionado quando a versão chegar: um clique feito
// enquanto ela carrega não se perde. `versaoNaLigacao`: a versão que o endereço nomeava, quando é
// dele que se vem (#2.0/Pr_20); fica escrita, mesmo sendo a atual.
async function irPara(id, codigo, { versaoNaLigacao = null } = {}) {
  estado.aCarregar = id;
  if (!indices.has(id)) {
    estado.erro = null;
    render();
  }
  let indice;
  try {
    indice = await carregarVersao(id);
  } catch {
    if (estado.aCarregar !== id) return;
    estado.aCarregar = null;
    estado.erro = `Não foi possível carregar a versão ${nomeVersao(id)}. Verifique a ligação e tente de novo.`;
    render();
    return;
  }
  if (estado.aCarregar !== id) return; // entretanto pediu-se outra versão
  const pedido = codigo === undefined ? estado.selecionado : codigo;
  Object.assign(estado, { aCarregar: null, erro: null, versao: id, indice });
  if (!indice.contagem.has(estado.tabela)) estado.tabela = indice.tabelas[0]?.prefixo ?? null;
  const alvo = pedido ?? primeiroCodigo();
  if (alvo) selecionar(alvo, { escrever: pedido != null, versao: versaoNaLigacao ?? versaoLigacao() });
  else render();
  carregarDiferencas();
  carregarMain();
}

function aplicarLigacao(hash) {
  const { id, versao, codigo } = destinoDaLigacao(hash, idsVersoes(), versaoPadrao());
  const destino = estado.aCarregar ?? estado.versao; // a versão a caminho conta como a mostrada
  if (id === destino && (codigo === null || codigo === estado.selecionado)) return;
  return irPara(id, codigo ?? undefined, { versaoNaLigacao: versao });
}

// Num ecrã estreito, o cartão fica uns 1000 px abaixo do topo: uma ligação para um código (ao abrir
// a página ou ao mudar o endereço) trá-lo à vista, sem animação se o sistema pedir menos movimento.
function mostrarCartaoDaLigacao(codigo) {
  if (codigo && estado.indice && estreito()) $("cartao").scrollIntoView({ behavior: suave(), block: "start" });
}

function alternar(codigo) {
  if (estado.abertos.has(codigo)) estado.abertos.delete(codigo);
  else estado.abertos.add(codigo);
  manterFoco(renderLista);
}

function abrirTabela(tabela) {
  estado.consulta = "";
  estado.limite = PASSO;
  $("pesquisa").value = "";
  estado.tabela = tabela;
  const primeiro = estado.indice.raizes.get(tabela)?.[0];
  if (primeiro) selecionar(primeiro[0]);
  else render();
}

function mostrarMais() {
  const antes = estado.limite;
  estado.limite += PASSO;
  renderLista();
  $("lista").querySelectorAll(".sel")[antes]?.focus();
}

let temporizador;
function mostrarToast(texto) {
  const toast = $("toast");
  toast.textContent = texto;
  toast.classList.add("on");
  clearTimeout(temporizador);
  temporizador = setTimeout(() => toast.classList.remove("on"), 1800);
}

async function copiar(texto, mensagem) {
  try {
    await navigator.clipboard.writeText(texto);
    mostrarToast(mensagem);
  } catch {
    mostrarToast("Não foi possível copiar.");
  }
}

function ligacaoCompleta() {
  return location.href.split("#")[0] + fazerLigacao(versaoLigacao(), estado.selecionado);
}

// Depois de mudar de versão por um botão que desapareceu, o foco vai para o sítio equivalente.
function focarDepoisDeMudar(zona, id) {
  if (zona === "aviso") ($("aviso").querySelector("button") ?? $("aviso")).focus();
  else if (zona === "cartao") $("cartao-titulo")?.focus();
  else if (zona === "versoes") $(`entrada-${id}`)?.focus();
}

// Um código escolhido nas secções por baixo: o cartão vem à vista, com o foco no título.
function irAoCartao() {
  $("cartao").scrollIntoView({ behavior: suave(), block: "start" });
  $("cartao-titulo")?.focus({ preventScroll: true });
}

function aoClicar(e) {
  const alvo = e.target.closest("[data-alternar], [data-codigo], [data-tabela], [data-versao], [data-mais], [data-copiar-ligacao]");
  if (!alvo || !estado.manifesto) return;
  const d = alvo.dataset;
  if ("versao" in d) {
    // também sem versão à vista: um botão de versão (na linha do tempo) volta a tentar
    const zona = alvo.closest("#aviso, #cartao, #versoes")?.id;
    return irPara(d.versao).then(() => focarDepoisDeMudar(zona, d.versao));
  }
  if (!estado.indice) return;
  if ("alternar" in d) return alternar(d.alternar);
  if ("codigo" in d) {
    if (alvo.tagName === "A" && (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey)) return;
    e.preventDefault();
    selecionar(d.codigo);
    if (alvo.closest("#cartao")) $("cartao-titulo")?.focus({ preventScroll: true });
    else if (alvo.closest(".band")) irAoCartao();
    else if (alvo.closest("#lista") && estreito()) $("cartao").scrollIntoView({ behavior: suave(), block: "start" });
    return;
  }
  if ("tabela" in d) return abrirTabela(d.tabela);
  if ("mais" in d) return mostrarMais();
  if ("copiarLigacao" in d) return copiar(ligacaoCompleta(), "Ligação copiada");
}

function aoPesquisar() {
  estado.consulta = $("pesquisa").value;
  estado.limite = PASSO;
  if (!estado.indice) return;
  renderAbas();
  renderLista();
  $("lista").scrollTop = 0;
  if (!estado.consulta.trim()) rolarAteLinha(estado.selecionado);
}

function aoTeclarNaPesquisa(e) {
  if (e.isComposing || !estado.indice) return;
  if (e.key === "Enter") {
    const primeiro = pesquisar(estado.indice.dados.termos, estado.consulta, 1).resultados[0];
    if (!primeiro) return;
    e.preventDefault();
    selecionar(primeiro[0]);
  } else if (e.key === "Escape" && $("pesquisa").value) {
    e.preventDefault();
    $("pesquisa").value = "";
    aoPesquisar();
  }
}

function ligarEventos() {
  document.addEventListener("click", aoClicar);
  $("versao").addEventListener("change", (e) => irPara(e.target.value));
  $("pesquisa").addEventListener("input", aoPesquisar);
  $("pesquisa").addEventListener("keydown", aoTeclarNaPesquisa);
  window.addEventListener("hashchange", async () => {
    if (!estado.manifesto) return;
    const { codigo } = lerLigacao(location.hash);
    await aplicarLigacao(location.hash);
    mostrarCartaoDaLigacao(codigo);
  });
}

// ---------------------------------------------------------------- arranque

async function iniciar() {
  ligarEventos();
  try {
    const manifesto = await obterJson("dados/manifesto.json", { cache: "no-cache" });
    if (!Array.isArray(manifesto?.versoes)) throw new Error("manifesto inválido");
    estado.manifesto = manifesto;
  } catch {
    estado.erro = "Não foi possível carregar os dados do site. Verifique a ligação e recarregue a página.";
    render();
    return;
  }
  $("versao").innerHTML = htmlOpcoesVersao();
  iniciarSecoes({
    estado, carregarVersao, termoMain, infoTabela, copiar, ligacaoCodigo, htmlFonteSugestoes, htmlLigacaoPr,
    carimbado, numero, plural, formatarData, nomeVersao, TIPOS, TIPOS_SUGESTAO,
  });
  const { id, versao, codigo } = destinoDaLigacao(location.hash, idsVersoes(), versaoPadrao());
  if (!id) {
    estado.erro = "Ainda não há versões para mostrar.";
    render();
    return;
  }
  await irPara(id, codigo, { versaoNaLigacao: versao });
  mostrarCartaoDaLigacao(codigo); // depois do primeiro desenho
  if (!estado.indice) carregarDiferencas(); // a linha do tempo precisa delas mesmo sem versão à vista
  carregarSugestoes(); // depois do primeiro desenho, sem o atrasar
}

iniciar();
