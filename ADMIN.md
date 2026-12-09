# Guia do administrador

Este guia explica como tratar as sugestões, publicar versões e configurar o repositório. Todas as ações são feitas no site do GitHub.

## Como funciona

- Uma pessoa preenche um dos formulários de sugestão (issue). O robô (workflow «Bot SECClasS») abre uma pull request (PR) com a alteração.
- **Aceitar** = botão **Merge** da PR (fusão por squash, um commit por PR). **Rejeitar tudo** = fechar a PR.
- A PR só pode ser fundida com o estado **`validar`** verde.
- Se o robô não reagir com 👍 a um comando dentro de poucos minutos, repita o comando. Além disso, uma reconciliação de hora a hora recupera as sugestões que tenham ficado por tratar, incluindo as edições de issues cujo evento se perdeu.

## Comandos (comentários na PR)

Só os administradores os podem usar; o robô confirma com 👍 e atualiza a descrição e o ramo da PR. Uma linha de comando numa citação (`> /rejeitar …`) ou num bloco de código é ignorada. Os códigos separam-se por espaços ou por vírgulas.

| Comando | Efeito |
|---|---|
| `/rejeitar Pr_15_31_04_13 Pr_15_57_04 — motivo opcional` | retira estes itens da PR; ficam registados como rejeitados |
| `/repor Pr_15_31_04_13` | repõe um item rejeitado ou desatualizado |
| `/alterar Pr_15_31_04_13 = Produtos de limpeza gerais` | troca o título proposto pelo do administrador (fica como «alterada») |
| `/atualizar` | reconstrói o ramo a partir da `main` atual |

Se outra sugestão para o mesmo código for aceite primeiro, o item fica «desatualizado», sai do ramo e o robô comenta; use `/repor` se ainda o quiser.

Se o autor editar a issue (ou reabrir a sua PR feita à mão) sem mudar a proposta — por exemplo, só a justificação ou o título da issue —, as suas decisões (`/rejeitar`, `/alterar`) mantêm-se. Se mudar a proposta (o código, o título proposto, o título em inglês ou a origem), a nova proposta substitui a decisão anterior e o robô avisa na PR; repita o comando se ainda se aplicar.

**Não edite a descrição das PRs do robô nem faça push para os ramos dele** (`sugestao/…`, `revisao/…`, `versao/…`). A descrição guarda, escondido, o registo da sugestão, e o robô reconstrói o ramo e a descrição a partir desse registo e da `main`: o que for mudado à mão desaparece na sincronização seguinte, e um registo estragado deixa a PR sem efeito para o robô (os comandos deixam de funcionar). Para mudar uma proposta, use os comandos.

### Pull requests feitas à mão

Nunca funda diretamente uma PR feita à mão por um colaborador: o robô converte-a numa PR dele e é essa que se avalia. Qualquer alteração fora de `tabelas/` é recusada.

## Alterações estruturais

Criar tabelas, harmonizar com o Uniclass (incluindo títulos em inglês alterados), editar `tabelas/introducao.md` ou corrigir erros nos dados não seguem as regras das sugestões. Faça uma PR normal e ponha-lhe a etiqueta **`estrutural`** (só os administradores podem pôr etiquetas). As regras das sugestões deixam de se aplicar, mas a integridade dos ficheiros continua a ser verificada.

## Publicar uma versão (dois passos)

Regra prática: alterações de títulos e códigos novos aumentam o número menor (2.0 → 2.1); uma nova harmonização com o Uniclass aumenta o maior (2.x → 3.0).

1. **Actions → Bot SECClasS → Run workflow**, com `acao: publicar` (as outras opções são `importar` e `reconciliar`). Preencha `versao` (vazio = a versão seguinte) e `notas` (texto livre em português). O robô abre a PR **«Versão X.Y»**: preenche o mês de publicação nos termos nacionais novos, acrescenta a entrada no `HISTORICO.md` e mostra uma pré-visualização das alterações.
2. **Faça Merge dessa PR.** O robô gera o Excel, o CSV e a lista de alterações, cria a etiqueta de versão (tag `vX.Y`) e a Release.

Uma versão é o estado da `main` nesse momento; as sugestões abertas não a bloqueiam.

## Importar a revisão linguística da v2.0

Há 7527 propostas de título e 1813 códigos novos (incluindo as tabelas PC e RK), divididos em lotes de até 50 propostas, guardados em `importacao/lotes/` (**mantenha esta pasta no repositório**).

1. **Actions → Bot SECClasS → Run workflow**, com `acao: importar`.
2. Faça Merge **primeiro** da PR estrutural (`revisao/estrutural-pc-rk`, «Criar tabelas PC – Propriedades e características e RK – Risco»). Até lá, os lotes de PC e RK esperam.
3. Os lotes abrem como PRs, no máximo **10 abertas de cada vez**; a fila volta a encher depois de cada Merge ou fecho. Trate-os como as outras sugestões (comandos incluídos).
4. Os lotes de códigos novos cujos pais estão em lotes anteriores abrem **a vermelho** (`pai-inexistente`, com a indicação do lote onde está o código-pai, por exemplo «(o código-pai está no lote 007)») e passam a verde quando esse lote é fundido. Faça Merge dos lotes de códigos novos **por ordem de número** (ordene as PRs por **Oldest**).

**Ordem dos lotes.** Os lotes seguem o tipo de problema (pela sequência de trabalho recomendada na própria revisão), depois a tabela e depois o código — e não a prioridade, ao contrário do que previa o desenho inicial —, para que o código-pai de cada código novo fique no mesmo lote ou num lote anterior. A prioridade continua visível na etiqueta `prioridade:…` de cada lote (a mais alta do lote).

## Convenção dos códigos nacionais

Os termos introduzidos pelo SECClasS usam, por convenção, um último grupo `_99` (por exemplo `Co_20_60_99`). A convenção é observada, mas **não é imposta** pela validação.

Os códigos têm de um a cinco grupos de dois dígitos depois do prefixo.

## Configuração inicial

1. Instale o `gh` e inicie sessão: `gh auth login`.
2. Monte o repositório (se ainda não estiver montado), na pasta de desenvolvimento e com o Python dela (o `.venv`, que tem as dependências): `PYTHONPATH=scripts .venv/bin/python -m secclass.montar ../secclass-tabelas`. Com `--ficticio`, monta um repositório de teste com dados inventados (por exemplo, em `../secclass-tabelas-teste`). O `PYTHONPATH=scripts` é necessário porque o módulo está em `scripts/secclass/`.
3. **Dentro da pasta montada** (é a pasta atual, e só ela, que é enviada para o GitHub):

   ```bash
   cd ../secclass-tabelas
   PYTHON=../SECCLASS/.venv/bin/python bash scripts/configurar_github.sh <dono/repositório> private
   ```

   - O script cria o repositório e envia o ramo e as tags, ativa os issues, dá permissões de leitura e escrita às Actions (e deixa criar pull requests), só permite fusão por squash, apaga os ramos fundidos, cria todas as etiquetas e as releases v1.0 e v2.0.
   - Antes de criar ou enviar o que quer que seja, confirma que a pasta atual é uma montagem: tem de ter `VERSAO`, `importacao/lotes/`, as etiquetas `v1.0` e `v2.0` e o ramo `main`, e não pode ter `docs/superpowers` nem `.superpowers`. Se não for, recusa-se e não toca em nada. **Nunca o corra na pasta de desenvolvimento**: tem ficheiros de trabalho que não são para publicar.
   - `public` só é aceite com os dados fictícios (a marca «(fictício)» em `tabelas/introducao.md`). Para criar logo público um repositório com os dados reais, só depois de acordada a publicação com o Iscte, acrescente `--confirmo-publico`.
   - `PYTHON=…` indica o Python que calcula as etiquetas (precisa do `openpyxl` e do `PyYAML`; por omissão, `python3`). As etiquetas são calculadas antes de tudo o resto: se falharem, nada é criado. Sem elas, o GitHub descarta as etiquetas dos formulários e o robô ignora todas as sugestões.
   - Se o script falhar a meio, corrija o problema e volte a correr o mesmo comando: o repositório e as releases que já existam não são criados de novo, e as etiquetas são atualizadas.
4. Comece com o repositório **privado**. Combine a publicação com os responsáveis do Iscte antes de o tornar público.
   - **Antes de mudar a visibilidade:** o Excel da revisão linguística (`fontes/Tabelas.SECClasS.V2.0_revisao.xlsx`, não publicado) está na história do repositório. O conteúdo dele fica público de qualquer forma nas PRs dos lotes, mas confirme com o Iscte que o próprio ficheiro pode ser público. Se não puder, a história tem de ser reescrita (para o retirar de todos os commits) antes de tornar o repositório público.
5. Depois de público, corra `scripts/proteger_main.sh <dono/repositório>`. Exige o estado **`validar`** (o nome do estado publicado pelo workflow de validação e pelo robô, **não** o nome do job, `verificar`) e uma PR para entrar na `main`. A proteção de ramos precisa de um repositório público no GitHub Free.
6. Importe a revisão (secção acima).

## Site de consulta

O site (GitHub Pages) deixa consultar as tabelas de qualquer versão, pesquisar códigos, ver as diferenças entre versões, descarregar os CSV e ver as sugestões em espera (com os botões «Sugerir novo título» e «Propor subcódigo», que abrem os formulários já preenchidos).

- **Quando é reconstruído:** a cada merge para `main` (workflow **Site**, `site.yml`) e depois de cada versão publicada (o robô despacha o `site.yml` quando publica a release). Também se pode correr à mão: **Actions → Site → Run workflow**.
- **Nunca com o repositório privado:** os dois trabalhos do `site.yml` só correm se `github.event.repository.private == false`, e o `configurar_github.sh` não toca nas Pages num repositório privado. Enquanto o repositório for privado, o site não é construído nem publicado.
- **Tirar o site do ar:** tornar privado um repositório público impede as construções novas, mas a última publicação pode continuar em linha. Para a retirar, desligue as Pages: `gh api -X DELETE repos/<dono/repositório>/pages`. Para voltar a ligar o site, use os comandos do ponto seguinte.
- **Ligar o site depois de tornar público o repositório real** (o `configurar_github.sh <dono/repositório> public` faz isto tudo por si):

  ```bash
  gh api -X POST repos/<dono/repositório>/pages -f build_type=workflow
  gh repo edit <dono/repositório> --homepage https://<dono em minúsculas>.github.io/<repositório>/
  gh workflow run site.yml --repo <dono/repositório>
  ```

  O endereço do site aparece na ligação «About» do repositório.
- **Antes de ligar as Pages:** num repositório público, o workflow **Site** falha (no trabalho `publicar`) até as Pages estarem ativas com `build_type=workflow`. É o esperado logo depois do primeiro envio, antes de o `configurar_github.sh` (ou os comandos acima) ligar as Pages; as construções seguintes publicam normalmente.
- **Limite do GitHub:** a página lê as sugestões em espera diretamente da API do GitHub, que permite 60 pedidos por hora por endereço IP a quem não tem sessão iniciada. Se o limite for atingido (ou a API não responder), a página mostra a lista que ficou guardada na última construção do site, com a data dela.
- **Pré-visualizar no seu computador:**

  ```bash
  PYTHONPATH=scripts .venv/bin/python -m secclass.site --saida _site
  python -m http.server --bind 127.0.0.1 -d _site
  ```

  Depois abra `http://127.0.0.1:8000/`. O `--bind 127.0.0.1` deixa a página só no seu computador (sem ele, qualquer pessoa na mesma rede vê as tabelas). Sem `--repo` nem `GITHUB_REPOSITORY`, a página é gerada sem sugestões. A pasta `_site` não vai para o repositório (está no `.gitignore`).

## Minutos das GitHub Actions

- Num repositório **privado**, o GitHub Free inclui 2000 minutos de Actions por mês, e cada execução conta pelo menos um minuto. A reconciliação de hora a hora (cerca de 720 execuções por mês) e as cerca de 500 execuções da importação da revisão (cada lote aberto, comando e Merge corre o robô) disputam esses minutos. Acompanhe o consumo em **Settings → Billing**; se os minutos acabarem, o robô para até ao mês seguinte.
- Num repositório **público**, os minutos não contam, mas o GitHub desativa os workflows agendados depois de 60 dias sem atividade no repositório. Se isso acontecer, volte a ativar a reconciliação em **Actions → Bot SECClasS → Enable workflow**.
