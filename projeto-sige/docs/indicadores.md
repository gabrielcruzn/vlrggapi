# Indicadores de scrims

Os indicadores abaixo usam `data/raw/scrims.csv` e, quando preenchido,
`data/raw/apelidos_equipes.csv`. O CSV de scrims tem uma linha por mapa jogado:

| Coluna | Uso |
| --- | --- |
| `id_scrim` | Identificador único da linha/mapa, usado no drill-down |
| `data_hora` | Data e hora do scrim |
| `adversario` | Nome informado para a equipe adversária |
| `mapa` | Mapa jogado |
| `placar_nosso`, `placar_adv` | Rounds da equipe e do adversário |
| `lado_inicial` | Lado em que a equipe começou o mapa |
| `agentes` | Agentes usados pela equipe, separados por `;` |
| `rounds_ataque_nosso`, `rounds_defesa_nosso` | Rounds vencidos pela equipe em cada lado (opcional; necessários para I03) |
| `rounds_ataque_adv`, `rounds_defesa_adv` | Rounds vencidos pelo adversário em cada lado (opcional; necessários para I03) |

A tabela de apelidos contém `apelido` e `nome_padronizado`. A comparação do
apelido ignora maiúsculas/minúsculas e espaços repetidos; sem uma linha de
apelido, o nome é mantido como informado. Preencha também as variantes que
devem apontar para o mesmo nome padronizado.

## Regras aplicadas

- **RN01:** vitória quando `placar_nosso > placar_adv`; os demais resultados
  válidos são derrotas.
- **RN02:** placar válido se o vencedor fizer 13 rounds e o perdedor até 11,
  ou se ambos passarem de 13 e a diferença final for exatamente 2. Empates,
  placares abaixo de 13, 13–12, prorrogações sem diferença de 2 e valores
  ausentes/não inteiros são marcados em `placar_valido`/`motivo_placar` e não
  entram nos indicadores.
- **RN03:** adversários são padronizados pela tabela de apelidos antes de
  agrupar ou deduplicar.
- **RN04:** período padrão de 30 dias, com início e fim inclusivos. I06 compara
  o período atual com os 30 dias imediatamente anteriores; a fronteira entre
  períodos pertence ao atual, sem sobreposição.
- **RN05:** `minimo_amostra=5` por padrão e pode ser configurado na tela Scrims.
  O valor calculado é acompanhado de `status_amostra`; em I06, ambos os
  períodos precisam atingir o mínimo.
- **RN06:** duplicatas são identificadas por dia, adversário padronizado, mapa
  e placares. A primeira linha é mantida; posteriores recebem `duplicado=True`
  e são excluídas.

Datas sem fuso são interpretadas como fornecidas. Em horários idênticos, I05
mantém a ordem original das linhas para desempatar.

## Indicadores implementados

| ID e nome | Fórmula | Fonte e dimensões |
| --- | --- | --- |
| **I01 — Aproveitamento por mapa** | vitórias / scrims válidos × 100 | Scrims; mapa, período, lado inicial e adversário padronizado |
| **I02 — Saldo médio de rounds** | média de `placar_nosso - placar_adv` | Scrims; mapa e período |
| **I03 — Aproveitamento de rounds por lado** | rounds vencidos no lado / rounds jogados no lado × 100 | Scrims com as quatro colunas de rounds por lado; mapa e lado (Ataque/Defesa) |
| **I04 — Aproveitamento por agente** | vitórias com o agente / scrims com o agente × 100 | Scrims; agente e mapa. Cada agente listado participa uma vez por linha |
| **I05 — Sequência atual** | quantidade de resultados iguais consecutivos, começando pelo mais recente; positivo para vitórias, negativo para derrotas | Scrims; período selecionado |
| **I06 — Variação de aproveitamento** | aproveitamento atual − aproveitamento anterior, em pontos percentuais | Scrims; comparação dos dois períodos |
| **I07 — Aproveitamento contra equipes de ranking superior** | vitórias em scrims contra equipes com posição numérica melhor / scrims válidos contra essas equipes × 100 | Scrims e ranking regional; adversário, mapa e período |
| **I08 — Forma recente do adversário** | vitórias nas cinco partidas oficiais mais recentes / 5 × 100; também registra a sequência atual de vitórias | Histórico oficial do adversário; `match_id`, `date`, `result` e `event` |
| **I09 — Mapas mais jogados pelo adversário** | contagem oficial `games` por mapa | Estatísticas oficiais da equipe; `map` e `games` retornados pela API |
| **I10 — Cobertura de treino** | scrims do mapa / total de scrims válidos × 100 | Scrims; mapa e período |
| **I11 — Notícias recentes do adversário** | notícias que citam a equipe nos últimos 7 dias | VLR.gg; adversário |

Quando não há registros para os grupos de I01, I02 e I04, o resultado é um
DataFrame vazio (nenhuma dimensão é inventada). I05 e I06 retornam uma linha
com amostra insuficiente quando não há dados. I10 retorna vazio se o período
não tiver scrims.

## Drill-down e persistência

As linhas de origem são mantidas na coluna `ids_origem` de cada resumo.
Para recuperar os registros:

```python
origens = obter_origens(scrims, resultado.iloc[0]["ids_origem"])
```

I06 também fornece `ids_origem_atual` e `ids_origem_anterior`. Em I10,
`ids_origem` contém o denominador (todos os scrims do período) e `ids_mapa`
identifica os scrims do numerador.

`atualizar_resumos_sqlite(...)` grava/substitui as tabelas `resumo_i01` a
`resumo_i11` disponíveis para os dados fornecidos em `data/processed/sige.sqlite`
por padrão. Colunas de IDs de origem são armazenadas como JSON em texto.

Na mesma atualização, `auditoria_scrims` registra cada linha recebida, seu
status (`válido`, `duplicado` ou `placar inválido`), o motivo quando aplicável
e a linha original em `origem_json`. A chave de auditoria evita inserir a
mesma versão da linha novamente em atualizações repetidas. O painel exibe essa
trilha em **Auditoria de qualidade dos scrims**.

Respostas bem-sucedidas de ranking, notícias, histórico e estatísticas dos
adversários também são salvas como snapshots JSON em `data/raw`. Se uma
requisição falhar, o SIGE tenta usar o snapshot mais recente; se não houver um
snapshot válido, exibe o erro em vez de simular dados.

I07 requer o ranking regional com as colunas reais `rank` e `team` e a equipe
de referência selecionada na seção Scrims. A escolha fica em
`sige_configuracoes` no SQLite; ao atualizar os indicadores, o painel consulta
`/v2/rankings?region=br` e salva `resumo_i07`. Ao trocar a equipe, o resumo
anterior é removido até o próximo recálculo.

I08 e I09 usam vínculos explícitos em `sige_mapeamentos_adversarios`, para que
um nome de scrim não seja associado automaticamente a uma equipe errada. I08
usa `match_id`, `date` e `result` da primeira página do histórico oficial e
calcula a taxa somente quando há cinco resultados válidos; `sequencia_vitorias`
conta vitórias seguidas começando pela partida mais recente. I09 usa `map` e
`games` do endpoint oficial de estatísticas da equipe, incluindo o ID da equipe
e a resposta original em `origens_json` para rastreabilidade. Ambos são salvos
em `resumo_i08` e `resumo_i09`; o painel permite consultar os dados de origem.
I11 conta menções ao nome padronizado ou aos apelidos cadastrados nos campos
`title` e `description` de `/v2/news`. Não existe uma tela separada de notícias;
o indicador aparece apenas no bloco de desempenho do adversário.

## Filtros combinados, alertas e relatórios

Os filtros de período, mapa, adversário, agente e lado inicial aplicam-se em
conjunto. A seleção de período e dimensões recalcula os indicadores locais
somente após a ação **Aplicar filtros**; resultados idênticos ficam em cache por
cinco minutos. I07 pode ser recalculado para o período quando há ranking
salvo; I08, I09 e I11 mantêm suas janelas oficiais (cinco partidas, mapa
agregado e sete dias) e são filtrados pelas dimensões que possuem.

As regras de alerta são:

- **A1:** aproveitamento agregado do mapa abaixo de `meta_aproveitamento_pct`,
  somente quando o total de scrims válidos no mapa alcança `minimo_amostra`.
- **A2:** scrims no mapa nos últimos 30 dias abaixo de `minimo_amostra`.
- **A3:** sequência atual de vitórias oficiais do adversário igual ou maior que
  `minimo_sequencia_vitorias`.
- **A4:** uma ou mais notícias recentes do adversário em I11.

`minimo_amostra` tem padrão 5 e pode ser alterado na tela Scrims.
`meta_aproveitamento_pct` e `minimo_sequencia_vitorias` ficam sem valor até
serem definidos na tela Scrims; portanto A1/A3 não inventam limiares.

Relatórios disponíveis:

- **R1 — Semanal:** I01, I02, I05, I06 e I10, incluindo meta e estado da amostra.
- **R2 — Ficha do adversário:** ranking/aproveitamento I07, I08, I09, I11 e
  histórico de scrims selecionado.
- **R3 — Pré-campeonato:** ordena os mapas pelo aproveitamento do time, mostra
  o melhor agente com dados disponíveis e cruza com mapas oficiais do rival.

Cada relatório pode ser exportado em CSV e JSON. A simulação “se-então” soma
uma vitória aos resultados de um mapa e mostra o novo aproveitamento e a
variação em pontos percentuais; não estima resultados futuros.
O contrato do endpoint de KPIs está em [api-json.md](./api-json.md); o manual
completo está em [guia-usuario.md](./guia-usuario.md).
