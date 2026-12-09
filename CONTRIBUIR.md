# Como contribuir

Obrigado por ajudar a melhorar o SECClasS. Há duas formas de sugerir alterações, ambas por formulário.

## Os dois formulários

1. **[Alterar título](../../issues/new?template=alterar-titulo.yml)** — para corrigir o título em português de um código que já existe. Indique o código, o novo título e, se quiser, a justificação.
2. **[Propor novo código](../../issues/new?template=novo-codigo.yml)** — para acrescentar um código. Indique o código, os títulos em português e em inglês e a origem (código oficial Uniclass ou termo nacional SECClasS).

No site de consulta (a ligação está no campo «About» do repositório, à direita, no topo da página), cada código tem dois botões que abrem estes mesmos formulários já começados:

- **«Sugerir novo título»** traz o código e o título atual: substitua-o pelo título que propõe (um título igual ao atual é recusado);
- **«Propor subcódigo»** traz o código seguido de `_` (por exemplo `Pr_20_85_`): complete-o com o último grupo de dois dígitos (`Pr_20_85_12`) e preencha os títulos e a origem.

Cada formulário trata de **um único código**. Para sugerir várias alterações, preencha vários formulários.

Os formulários são preferíveis a uma pull request feita à mão: validam o que escreve e dispensam conhecimentos de git. Se mesmo assim preferir, veja a última secção.

## O que é aceite

- **Alterar título:** muda-se apenas o título em português de um código existente. O novo título tem de ser diferente do atual.
- **Código novo:**
  - o código começa pelo prefixo de uma tabela que existe e tem de um a cinco grupos de dois dígitos (por exemplo `Pr_20_85_12`);
  - o código ainda não existe e o código «pai» (o mesmo código sem o último grupo) já existe;
  - os títulos em português e em inglês estão preenchidos.
- **Títulos:** sem espaços no início, no fim ou duplicados, sem caracteres invisíveis ou de controlo, e nunca o texto «A aguardar tradução».
- Não é possível remover códigos, nem alterar os títulos em inglês ou os níveis por esta via.

Se a sugestão não cumprir alguma regra, o robô explica, em português, qual e porquê. Pode editar o formulário (ou o comentário) e ele volta a verificar.

## O que acontece a seguir

1. O robô lê o formulário e abre uma pull request com a alteração, ligada à sua sugestão.
2. A alteração é verificada automaticamente (estado `validar`).
3. Um administrador revê. Pode **aceitar** (a alteração entra nas tabelas), **rejeitar** ou ajustar o título. Pode acompanhar e comentar a discussão na própria sugestão.
4. As alterações aceites seguem na versão seguinte, que é publicada em [Releases](../../releases). O seu contributo fica registado e é-lhe atribuído.

## Pull request feita à mão

Se alterar os ficheiros em `tabelas/` diretamente:

- só pode mexer em `tabelas/<prefixo>.csv`; qualquer alteração a outros ficheiros é recusada;
- os ficheiros CSV têm de ser UTF-8 sem BOM, com o cabeçalho `codigo,titulo_pt,titulo_en,nivel,origem,adicionado` e as linhas ordenadas pelo código;
- o robô converte a sua pull request numa sugestão dele e comenta; a sua pull request não é fundida diretamente;
- se o robô não reagir, faça um novo push (um novo commit) para o voltar a acionar.
