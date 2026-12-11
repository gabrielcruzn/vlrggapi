# Dicionário de dados

Os dados de scrims são sintéticos, gerados pelo simulador do projeto. Os
snapshots da API são cópias brutas e não substituem nem alteram as fontes.
`data/processed/sige.sqlite` contém os resumos e as tabelas locais abaixo.

## Arquivos de entrada

### `data/raw/scrims.csv`

Uma linha por mapa disputado. Os campos abaixo são os cabeçalhos do modelo
`scrims.example.csv`.

| Campo | Tipo/uso |
| --- | --- |
| `id_scrim` | Texto; identificador da linha de mapa e chave de drill-down |
| `data_hora` | Data/hora local registrada para o mapa |
| `adversario` | Texto original da equipe adversária |
| `mapa` | Nome do mapa |
| `placar_nosso`, `placar_adv` | Inteiros; rounds finais |
| `lado_inicial` | `Ataque` ou `Defesa` para a equipe do projeto |
| `agentes` | Agentes aliados separados por `;` |
| `rounds_ataque_nosso`, `rounds_defesa_nosso` | Rounds da equipe por lado; necessários para I03 |
| `rounds_ataque_adv`, `rounds_defesa_adv` | Rounds do adversário por lado; necessários para I03 |
| `agentes_adversarios` | Composição inimiga separada por `;`; informativa, não usada nos indicadores I01–I11 |

### `data/raw/apelidos_equipes.csv`

| Campo | Tipo/uso |
| --- | --- |
| `apelido` | Variação de grafia informada nos dados |
| `nome_padronizado` | Nome canônico usado para agrupar scrims |

### Snapshots VLR.gg

Arquivos JSON em `data/raw/` preservam respostas de partidas, rankings,
estatísticas, notícias e dados dos adversários. Os nomes dos arquivos indicam
endpoint e data/hora da captura; o envelope da API não é normalizado nem
sobrescrito.

## SQLite

### `auditoria_scrims`

| Campo | Tipo lógico | Descrição |
| --- | --- | --- |
| `id_auditoria` | texto | Hash da versão da linha e do resultado da validação |
| `id_scrim` | texto | Identificador da linha original |
| `status` | texto | `válido`, `duplicado` ou `placar inválido` |
| `motivo` | texto anulável | Inconsistências detectadas, se houver |
| `origem_json` | JSON em texto | Linha preparada e valores usados na auditoria |

### `sige_configuracoes`

| Campo | Tipo lógico | Descrição |
| --- | --- | --- |
| `chave` | texto, chave primária | Nome do parâmetro |
| `valor` | texto | Valor serializado |

Chaves usadas: `equipe_referencia`, `minimo_amostra`,
`meta_aproveitamento_pct` e `minimo_sequencia_vitorias`. Metas ausentes não
representam zero: significam que ainda não foram configuradas.

### `sige_mapeamentos_adversarios`

| Campo | Tipo lógico | Descrição |
| --- | --- | --- |
| `adversario` | texto, chave primária | Nome padronizado no CSV |
| `team_id` | texto | ID VLR.gg selecionado manualmente |
| `team_name` | texto | Nome oficial retornado pela busca |

### Elenco fictício e desempenho individual em scrims

| Tabela | Campos principais | Uso |
| --- | --- | --- |
| `sige_time_ficticio` | `id`, `nome` | Nome do time simulado (um registro ativo) |
| `sige_jogadores_ficticios` | `nome`, `ordem` | Elenco ativo exibido ao cadastrar um mapa |
| `sige_estatisticas_jogador_scrim` | `id_scrim`, `jogador`, `abates`, `mortes`, `hs_pct` | Estatísticas individuais por mapa, ligadas ao ID do CSV |

O histórico individual mantém o nome do jogador registrado na época e não é
apagado quando o elenco ativo é alterado. `hs_pct` aceita valores de 0 a 100.

### `jogadores`

| Campo | Tipo lógico | Descrição |
| --- | --- | --- |
| `id_jogador` | texto, chave primária lógica | ID oficial do jogador |
| `alias`, `nome_real`, `pais`, `funcao` | texto | Identidade retornada pela API |
| `capitao`, `comissao` | booleano | Indicadores do elenco |
| `url`, `avatar` | texto | URL pública retornada pela API |
| `team_id`, `team_name` | texto | Equipe associada ao registro |
| `atualizado_em` | data/hora textual | Instante da última gravação local |

### Tabelas `resumo_i01`–`resumo_i11`

As tabelas de resumo são substituídas em cada atualização. Valores de lista,
como `ids_origem`, ficam serializados em JSON dentro de uma coluna textual.

| Tabela | Dimensões/campos principais | Origem |
| --- | --- | --- |
| `resumo_i01` | mapa, lado inicial, adversário, período, scrims, vitórias, aproveitamento, estado da amostra, IDs | `id_scrim` |
| `resumo_i02` | mapa, período, scrims, saldo médio, estado da amostra, IDs | `id_scrim` |
| `resumo_i03` | mapa, lado, rounds ganhos/perdidos/jogados, aproveitamento, IDs | `id_scrim` |
| `resumo_i04` | agente, mapa, scrims, vitórias, aproveitamento, IDs | `id_scrim` |
| `resumo_i05` | período, resultado recente, sequência, amostra, IDs | `id_scrim` |
| `resumo_i06` | períodos atual/anterior, amostras, taxas, variação em p.p., IDs | `id_scrim` |
| `resumo_i07` | adversário, mapa, rankings, período, taxa, amostra, IDs | `id_scrim` e ranking |
| `resumo_i08` | adversário, eventos, partidas consideradas, vitórias, sequência, taxa, IDs | `match_id` |
| `resumo_i09` | adversário, mapa, partidas, endpoint e JSON de origem | estatísticas da equipe ou `match_id` |
| `resumo_i10` | mapa, período, scrims no mapa/total, cobertura e IDs | `id_scrim` |
| `resumo_i11` | adversário, notícias em 7 dias e URLs de origem | `url_path` |

Os tipos SQLite concretos das tabelas de resumo são inferidos pelo pandas na
gravação e podem variar entre tabelas; consulte `PRAGMA table_info` no banco
gerado para os tipos físicos.
