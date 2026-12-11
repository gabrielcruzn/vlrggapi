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
- **RN05:** `minimo_amostra=5` por padrão. O valor calculado é acompanhado de
  `status_amostra`; em I06, ambos os períodos precisam atingir o mínimo.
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
| **I10 — Cobertura de treino** | scrims do mapa / total de scrims válidos × 100 | Scrims; mapa e período |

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

`atualizar_resumos_sqlite(...)` calcula os sete indicadores implementados e
grava/substitui as tabelas `resumo_i01`, `resumo_i02`, `resumo_i03`,
`resumo_i04`, `resumo_i05`, `resumo_i06` e `resumo_i10` em `data/processed/sige.sqlite` por padrão. Colunas de IDs de
origem são armazenadas como JSON em texto.

I07, I08 e I09 não fazem parte desta implementação. I11 também não está
implementado neste projeto.
