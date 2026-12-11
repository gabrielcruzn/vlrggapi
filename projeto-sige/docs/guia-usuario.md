# Guia de uso do SIGE

## Iniciar

```powershell
docker compose up --build
```

Abra `http://localhost:8501`. O painel e a API JSON não exigem login. As portas
publicadas pelo Compose ficam vinculadas ao computador local; não as exponha em
uma rede pública sem adicionar uma camada de autenticação e proteção adequada.

## Dados de scrims

As scrims são dados sintéticos do simulador do projeto. Preserve os arquivos
originais em `data/raw/`. Para começar, copie os modelos:

```powershell
Copy-Item data\raw\scrims.example.csv data\raw\scrims.csv
Copy-Item data\raw\apelidos_equipes.example.csv data\raw\apelidos_equipes.csv
```

Uma linha representa um mapa jogado. Preencha `id_scrim`, `data_hora`,
`adversario`, `mapa`, placares, `lado_inicial` e `agentes`. Os quatro campos de
rounds por lado são necessários para I03. Use `apelidos_equipes.csv` para
padronizar nomes; os vínculos com IDs oficiais do VLR.gg são selecionados
explicitamente na tela e não são inferidos por semelhança.

As opções **Equipes**, **Jogadores** e **Scrims** aparecem lado a lado no topo;
Scrims não depende de uma busca por equipe. Em **Criar time fictício e cadastrar
jogadores**, informe o nome do time e um jogador por linha. Ao cadastrar cada
mapa, os campos de abates, mortes e HS% são exibidos para o elenco atual. Esses
valores ficam no SQLite ligados ao `id_scrim`; alterar o elenco não apaga os
registros anteriores.

Após cadastrar uma scrim, importar um CSV ou selecionar **Atualizar indicadores
de scrims**, o painel recalcula e salva os resumos no SQLite. A auditoria mantém
o estado de cada linha, o motivo de inconsistências e a origem JSON. Placar
inválido ou duplicado não entra nos indicadores.

## Estatísticas individuais oficiais

Na ficha de um jogador real, **HS total** usa o agregado de `headshot_percentage`
da API oficial (`region=all`, `timespan=all`) quando o jogador aparece na tabela;
quando não há esse registro, o painel mostra `—`. A seção **Estatísticas por
arma** consulta os logs dos mapas da mesma amostra escolhida em **Partidas
analisadas** e agrupa abates e mortes pela arma ou habilidade registrada como
fonte pelo VLR.gg. A comparação usa o apelido atual do jogador. HS% por arma
não é exibido porque os logs disponíveis não informam headshots por abate.

## Indicadores, filtros e alertas

Os indicadores I01–I11 e suas fórmulas estão em [indicadores.md](./indicadores.md).
O período padrão é de 30 dias. Abra **Filtros combinados** para selecionar
período, mapa, adversário, agente e lado inicial; os KPIs locais são recalculados
para os filtros aplicados e os resumos oficiais são filtrados quando a dimensão
existe.

Na tela Scrims, é possível configurar:

- mínimo de amostra, inicialmente 5;
- meta de aproveitamento do mapa, usada pelo alerta A1;
- sequência mínima de vitórias oficiais, usada pelo alerta A3.

As duas metas começam vazias porque o levantamento não define valores. A2 usa
o mínimo de amostra e alerta mapas com poucos jogos nos últimos 30 dias. A4
alerta quando há notícia recente sobre o adversário. A lista de notícias é
consultada para I11/A4; não existe uma tela separada de notícias.

## Relatórios e simulação

Abra **Relatórios e simulação**:

- **R1 — Semanal:** I01, I02, I05, I06 e I10, com comparação de aproveitamento
  por mapa contra a meta configurada.
- **R2 — Ficha do adversário:** ranking/aproveitamento I07, I08, I09, I11 e
  histórico de scrims do adversário selecionado.
- **R3 — Pré-campeonato:** ordena os mapas pelo aproveitamento do time, mostra
  o melhor agente disponível por mapa e cruza com partidas oficiais do rival.

Cada relatório pode ser baixado em CSV e JSON. A simulação “se-então” calcula o
aproveitamento atual e o efeito matemático de acrescentar uma vitória ao mapa
selecionado; não é uma previsão do resultado de uma partida real.

## Atualização manual e agendada

O painel atualiza os resumos após a inclusão/importação de scrims. Para executar
uma atualização completa pelo terminal, na pasta `projeto-sige`:

```powershell
.\.venv\Scripts\python.exe -m src.refresh
```

O comando tenta salvar novos snapshots da API e recalcular os resumos; uma
falha na coleta geral é informada e a atualização tenta usar snapshots válidos.
Se não houver dados suficientes nem snapshot, o processo termina com erro.

Para agendar no Windows, crie uma tarefa no **Agendador de Tarefas** que execute
o caminho `projeto-sige\.venv\Scripts\python.exe`, com argumento
`-m src.refresh` e `projeto-sige` como diretório inicial. Escolha a recorrência
adequada à rotina do time. No Linux, o mesmo comando pode ser usado em cron.

## API JSON

Os KPIs também estão disponíveis sem autenticação em
`http://127.0.0.1:8502/api/v1/kpis`. Veja o contrato e exemplo em
[api-json.md](./api-json.md). As portas publicadas pelo Compose ficam vinculadas
ao loopback local.
