// O contrato Python -> JS sobre um site já construído por `secclass.site.construir`: o logica.js lê o que
// o Python escreveu e chega ao mesmo resultado. Corre-o tests/test_site.py, que constrói o site antes.
// Não é um *.test.mjs, para que `node --test tests/js/*.test.mjs` (sem site construído) não o apanhe.
//
//   node tests/js/contrato_site.mjs <pasta do site> <esperado.json>
//
// - para cada par de dados/diferencas.json, `diferencas(<de>.termos, <para>.termos)` dá as `alteracoes`;
// - `sugestoesEmEspera(<dados/sugestoes.json>.prs)` dá a lista de <esperado.json>.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { diferencas, sugestoesEmEspera } from "../../scripts/secclass/pagina/logica.js";

const [site, esperado] = process.argv.slice(2);
if (!site || !esperado) {
  console.error("uso: node tests/js/contrato_site.mjs <pasta do site> <esperado.json>");
  process.exit(2);
}
const ler = (caminho) => JSON.parse(readFileSync(caminho, "utf8"));
const dados = (nome) => ler(join(site, "dados", nome));

const pares = dados("diferencas.json");
assert.ok(Array.isArray(pares) && pares.length > 0, "dados/diferencas.json não tem pares");
for (const par of pares) {
  const de = dados(`${par.de}.json`);
  const para = dados(`${par.para}.json`);
  assert.deepEqual(diferencas(de.termos, para.termos), par.alteracoes, `${par.de} -> ${par.para}`);
}

const sugestoes = dados("sugestoes.json");
assert.deepEqual(sugestoesEmEspera(sugestoes.prs), ler(esperado));

console.log(`contrato ok: ${pares.length} pares, ${sugestoes.prs.length} PRs`);
