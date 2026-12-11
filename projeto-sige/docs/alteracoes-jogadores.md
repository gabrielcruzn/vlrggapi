# Alterações na área de jogadores do SIGE

Este documento descreve as mudanças feitas no painel SIGE para transformar a
consulta de jogadores em uma experiência global (sem depender de uma equipe) e
criar a ficha dedicada do jogador. Também registra os ajustes feitos na API
`vlrggapi` que dão suporte à tela.

## Visão geral

Antes, o único caminho para ver um jogador era selecionar uma equipe e abrir a
aba de jogadores do elenco. Jogadores sem equipe ficavam inacessíveis, e o
perfil era exibido como um bloco abaixo da lista, sem navegação própria.

Agora o painel tem duas navegações no topo:

- **Equipes** — fluxo original (busca da equipe, visão geral, elenco,
  estatísticas, partidas, scrims e transferências).
- **Jogadores** — consulta global, sem precisar escolher equipe.

Dentro da navegação global existem dois blocos:

1. **Top 10 global** — os dez maiores ratings do VLR.gg com pelo menos 200
   rounds. O nome de cada jogador é clicável na tabela.
2. **Buscar por nome** — consulta `/v2/search` e lista qualquer jogador do
   VLR.gg, com ou sem equipe. O nome também é clicável.

Ao clicar em um nome, a lista dá lugar à **ficha do jogador**, com botão
**← Voltar** para retornar ao contexto anterior.

```
Equipes ──► busca da equipe ──► Visão geral / Elenco / Estatísticas / Partidas
                                  └── Elenco ──► ficha do jogador

Jogadores ─┬─ Top 10 global ──► clique no nome ──► ficha do jogador
           └─ Buscar por nome ─► clique no nome ──► ficha do jogador
```

## Arquitetura

```
Navegador
   │
   ▼
Streamlit (projeto-sige/src/app.py)
   │  HTTP /v2/...
   ▼
API vlrggapi (FastAPI, api/scrapers/*.py)
   │  scraping
   ▼
VLR.gg
```

- O SIGE **não acessa o VLR.gg diretamente**. Toda leitura passa pela API local
  (`VLRGGAPI_BASE_URL`, padrão `http://127.0.0.1:3001`).
- A API normaliza as respostas no envelope
  `{"status": "success", "data": {"status": 200, "segments": [...]}}`.
- O SIGE valida esse envelope em `extrair_segmentos` e em funções específicas
  (`extrair_jogadores_busca`, `extrair_equipes_busca`).
- Respostas HTTP ficam em cache no Streamlit por 5 minutos
  (`requisitar_segmentos`, `buscar_jogadores`, `buscar_equipes`,
  `carregar_detalhes_partidas`). A própria API também tem cache por endpoint.
- O elenco carregado de cada equipe é persistido no SQLite local
  (`data/processed/sige.sqlite`, tabela `jogadores`).

## Mudanças na API

### `/v2/stats` passou a devolver `player_id` e `country`

Arquivo: `api/scrapers/stats.py`.

As linhas do ranking de jogadores do VLR.gg têm o link
`/player/<id>/<slug>` e uma bandeira com o código do país. O scraper passou a
extrair esses dois dados:

```python
anchor = player_cell.css_first("a")
player_id, _ = parse_href_id_slug(anchor.attributes.get("href", ""))
country = extract_region_from_flag(player_cell.css_first("i.flag"))
```

Isso é importante porque **apelidos não são únicos** no VLR.gg (há vários
"Nami", por exemplo). Sem o ID, abrir o perfil de um jogador do Top 10 exigiria
uma busca por apelido, com risco de abrir a pessoa errada.

O campo é aditivo: consumidores antigos continuam funcionando. Os exemplos de
resposta em `API.md` e os testes `tests/test_stats_scraper.py` foram
atualizados.

## Tela de jogadores

Arquivo principal: `projeto-sige/src/app.py`.

### Navegação

- O rádio `Navegação principal` (`modo-navegacao`) alterna entre **Equipes** e
  **Jogadores**.
- A aba do time que antes se chamava "Jogadores" passou a se chamar **Elenco**,
  para não confundir com a área global.
- Ao trocar de navegação, a ficha aberta é fechada
  (`_trocar_modo_navegacao`).

### Top 10 global

Função: `_renderizar_top_jogadores`.

1. Consulta `/v2/stats?region=all&timespan=all&min_rounds=200&min_rating=0`
   (`_carregar_top_jogadores`).
2. `preparar_tabela_top_jogadores` valida os campos e monta a tabela com
   `Posição`, `Jogador`, `Time` (ou **Sem equipe**), `País`, `Agentes`,
   `Rounds`, `Rating`, `ACS` e `K/D`. O ID fica em uma coluna oculta.
3. A lista de IDs é guardada em `st.session_state["top-jogador-ids"]`.
4. A coluna **Jogador** é renderizada como
   `st.column_config.ButtonColumn(type="tertiary")`: as células viram texto
   clicável, sem borda/fundo.
5. O callback `_clique_top_jogador` lê o clique em
   `st.session_state["top-jogador-clique"]` (`{"row", "label"}`), mapeia a
   linha para o ID com `jogador_clicado` e abre a ficha.

Não há mais `selectbox` nem botão "Abrir ficha do jogador" nesta seção. A
tabela continua ordenável e com os formatos numéricos.

### Buscar por nome

Função: `_renderizar_busca_jogadores`.

1. Formulário com nome/apelido → `buscar_jogadores` → `/v2/search`.
2. `extrair_jogadores_busca` lê somente `results.players` e descarta IDs
   inválidos.
3. `preparar_tabela_busca_jogadores` monta `Foto`, `Jogador` e `Detalhe`
   (nome real ou "N maps played").
4. A coluna **Jogador** também é uma `ButtonColumn`; o clique usa o callback
   `_clique_busca_jogador` e abre a ficha com origem `global-busca`.

Os resultados ficam em `st.session_state["global-busca-resultados"]`, então
voltar da ficha preserva a busca.

### Estado de sessão usado pela navegação de jogadores

| Chave | Uso |
|---|---|
| `ficha-jogador-id` | ID do jogador cuja ficha está aberta |
| `ficha-jogador-origem` | `global-top`, `global-busca` ou `elenco` |
| `ficha-jogador-time` | Equipe de origem quando a ficha veio do Elenco |
| `top-jogador-ids` | IDs na ordem das linhas do Top 10 |
| `top-jogador-clique` | Estado do clique da `ButtonColumn` (só existe no rerun do clique) |
| `busca-jogador-ids` | IDs na ordem das linhas da busca |
| `busca-jogador-clique` | Estado do clique da busca |
| `global-busca-resultados` / `global-busca-consulta` | Última busca executada |

O estado do clique é temporário (resetado no rerun seguinte), então a ficha não
reabre sozinha ao voltar. O botão **← Voltar** apenas limpa as chaves da ficha.

## Ficha do jogador

Função: `_renderizar_ficha_jogador`. É usada pela área global e pela aba
**Elenco** (nesta, pelo botão "Abrir ficha do jogador"; na Visão geral, pelo
botão "Ver perfil detalhado").

### Cabeçalho

- Avatar, apelido, nome real e país (código + bandeira gerada em
  `bandeira_pais`).
- Time atual com logo, tag e "desde" (ou **Sem equipe**).
- Link "Abrir perfil no VLR.gg".

### Resumo calculado

Função: `calcular_resumo_jogador`. A partir de `agent_stats`:

- rounds totais;
- rating, ACS, KAST e ADR **ponderados por rounds**;
- K/D agregado (soma de abates ÷ soma de mortes);
- três agentes mais usados, com retrato e percentual de uso.

### Desempenho por mapa

Funções:

- `carregar_detalhes_partidas` — pega as partidas recentes em
  `/v2/player/<id>/matches` de forma paginada e busca os detalhes de cada uma em
  `/v2/match/<id>/details?include=maps,teams`, respeitando o `Retry-After` da API.
- `preparar_desempenho_mapas` — percorre `maps[].players.team1/team2`, localiza
  o jogador pelo apelido, identifica o lado (team1/team2) e agrega por mapa:
  jogos, vitórias, derrotas, aproveitamento, rating, ACS, K/D, KAST, ADR e
  HS%.
- `destacar_mapas` — escolhe o melhor e o pior mapa por rating; se o VLR.gg
  não publicou rating em pelo menos dois mapas, usa ACS como critério.

A amostra é configurável em **5, 10, 20, 50 ou todas as partidas** (padrão 5).
“Todas” percorre até 100 páginas do histórico; pode demorar para jogadores com
muitas partidas. A tela avisa quando a amostra limitada veio parcial.

### Demais blocos

- **Estatísticas por agente** — tabela de 17 métricas + retrato do agente,
  montado a partir de `preparar_tabela_agentes`.
- **Times anteriores** — tabela com logo, nome, sigla e período
  (`preparar_tabela_times_anteriores`).
- **Colocações em eventos** — tabela com evento, série, colocação, prêmio,
  time, ano e link do evento (`preparar_tabela_colocacoes`).
- **Histórico de partidas** — paginação de 50 em 50, cards de partida e resumo
  de vitórias/derrotas da página.

## Correções incluídas

- **Data do histórico**: partidas de jogador vêm com data e hora concatenadas
  (`2026/11/013:00 pm`). `formatar_data` agora lê os dez primeiros caracteres
  como data, e `obter_hora_partida` extrai o restante como horário.
- **Comissão técnica**: a API às vezes devolve `is_staff=False` para técnicos
  e gerentes. `funcao_indica_comissao` (em `transform.py`) também verifica o
  cargo (`coach`, `manager`, `analyst`, `performance`…). Isso vale para a
  lista do Elenco e para a coluna `comissao` do SQLite.
- **Jogadores inativos**: `formatar_identidade_jogador` acrescenta
  "(inativo)" quando o cargo é `Inactive`.

## Testes

- `projeto-sige/tests/test_app.py` cobre os preparadores das tabelas, o resumo
  ponderado, a agregação por mapa, o mapeamento `jogador_clicado` e os casos de
  erro.
- `projeto-sige/tests/test_transform.py` cobre a normalização do elenco e a
  detecção de comissão por cargo.
- `tests/test_stats_scraper.py` cobre `player_id` e `country` no scraper da API.
- Total atual: **56 testes do SIGE** e **47 testes do scraper de stats**
  passando.

## Como executar

```bash
cd projeto-sige
docker compose up -d --build
# painel: http://localhost:8501
# API:    http://localhost:3001
```

Como o Compose monta apenas `data/`, alterações no código exigem rebuild da
imagem. O serviço `vlrggapi` precisa estar saudável para a ficha funcionar.

## Limitações conhecidas

- O VLR.gg expõe no máximo **100 jogadores** por consulta em `/stats`; o Top 10
  usa apenas os dez primeiros. Para achar alguém fora do ranking, use a busca
  por nome.
- O desempenho por mapa usa o **apelido atual**. Partidas disputadas com outro
  apelido não entram na amostra.
- A análise de mapas consome requisições "caras" da API. O cache e o tratamento
  de `Retry-After` respeitam o limite; “Todas” pode levar mais tempo.
- `social_links` e `news` do perfil não são exibidos: os links vêm genéricos
  (do próprio VLR) e as notícias vêm vazias.
- A aba **Elenco** mantém o seletor de jogador + botão para abrir a ficha; a
  mudança de clique direto no nome foi aplicada ao Top 10 e à busca global.

## Arquivos alterados

- `api/scrapers/stats.py` — `player_id` e `country` no ranking.
- `tests/test_stats_scraper.py` — testes dos novos campos.
- `API.md` — exemplos de resposta do `/v2/stats`.
- `projeto-sige/src/app.py` — navegação global, Top 10, busca, ficha, mapa,
  `ButtonColumn` e correções.
- `projeto-sige/src/transform.py` — `funcao_indica_comissao` e coluna
  `comissao`.
- `projeto-sige/tests/test_app.py` — novos testes.
- `projeto-sige/tests/test_transform.py` — testes de comissão.
- `projeto-sige/README.md` — documentação de uso.
- `projeto-sige/requirements.txt` — `streamlit>=1.68` (a `ButtonColumn` usada
  no clique do nome exige essa versão).
- `projeto-sige/docs/alteracoes-jogadores.md` — este documento.
