# Projeto SIGE - análise de Valorant competitivo

Projeto acadêmico do IFAL - Campus Maceió. Nesta etapa, o coletor salva respostas
brutas da API local `vlrggapi` em `data/raw/`. Os arquivos originais não são
alterados.

## Requisitos

- Python 3.10 ou superior
- Git
- A API `vlrggapi` clonada ao lado desta pasta e iniciada localmente

## Executar localmente (PowerShell)

Inicie a API `vlrggapi` em um terminal separado, a partir da raiz do repositório:

```powershell
cd C:\caminho\para\vlrggapi
.\.venv\Scripts\Activate.ps1
python main.py
```

A API fica em `http://127.0.0.1:3001`; a documentação interativa fica em
`http://127.0.0.1:3001/`.

No terminal do SIGE, crie o ambiente Python 3.11 e instale as dependências:

```powershell
cd C:\caminho\para\vlrggapi\projeto-sige
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Com a API em execução, inicie o painel:

```powershell
python -m streamlit run src\app.py
```

O painel abre em `http://localhost:8501` sem exigir login.

## Executar SIGE e API com Docker

Instale e inicie o Docker Desktop. Na raiz `projeto-sige`, inicie os serviços:

```powershell
docker compose up --build
```

Abra `http://localhost:8501`. O Compose inicia a API `vlrggapi`, o painel e a
API JSON SIGE, sem exigir login. A API JSON fica em
`http://127.0.0.1:8502/api/v1/kpis`. Ambos os serviços SIGE usam o mesmo SQLite
montado em `data/`; as portas do painel e da API JSON ficam limitadas ao
computador local e não devem ser publicadas em uma rede pública.

Para encerrar, use `Ctrl+C` e depois:

```powershell
docker compose down
```

## Visão geral oficial

A tela inicial usa exclusivamente as estatísticas oficiais por mapa do VLR.gg.
O filtro de lado compara o aproveitamento geral de mapas com rounds vencidos
no ataque e na defesa. O painel individual consulta os perfis dos jogadores
para exibir estatísticas de agentes quando a API disponibiliza esses dados.

A seleção de equipe continua sendo feita pela busca na barra lateral. O painel
oficial não usa nem mistura dados do CSV de scrims.

As opções principais **Equipes**, **Jogadores** e **Scrims** ficam lado a lado
no topo. A área de Scrims é independente da busca de equipes.

## Cadastro de scrims

O cadastro e os indicadores ficam na seção **Scrims**, independente da busca
por uma equipe. Os agentes aliados e adversários podem ser selecionados
visualmente por retratos carregados do catálogo Valorant-API. O CSV mantém
`agentes` para os aliados e adiciona `agentes_adversarios` para a composição
inimiga. Os indicadores locais de scrims continuam usando apenas `agentes`
aliados.

Na tela **Scrims**, é possível cadastrar um time fictício e seu elenco. Ao
registrar um mapa, o operador pode informar abates, mortes e HS% de cada jogador;
essas estatísticas ficam no SQLite vinculadas ao `id_scrim`, sem alterar o CSV
de resultados.

Para iniciar a planilha local de scrims, copie os modelos e preencha os
registros:

```powershell
Copy-Item data\raw\scrims.example.csv data\raw\scrims.csv
Copy-Item data\raw\apelidos_equipes.example.csv data\raw\apelidos_equipes.csv
```

Na seção **Scrims**, use **Atualizar indicadores de scrims** após alterar os
CSVs. O resumo é salvo em `data/processed/sige.sqlite`; o Compose monta a pasta
`data` para manter os CSVs e o banco entre reinicializações.

## Tela de jogadores

O painel tem duas navegações no topo: **Equipes** e **Jogadores**. A navegação
**Jogadores** é global e não exige selecionar uma equipe — útil para jogadores
que estão sem time no momento.

- **Top 10 global** — os dez maiores ratings do VLR.gg com pelo menos 200
  rounds, com time (ou **Sem equipe**), país, agentes, rounds, rating, ACS e
  K/D. Clique no nome do jogador na tabela para abrir a ficha.
- **Buscar por nome** — consulta `/v2/search` e lista qualquer jogador do
  VLR.gg, com ou sem equipe, incluindo quem está fora do Top 10. O nome também
  é clicável.

### Ficha do jogador

Ao abrir um jogador, a lista é substituída pela ficha, com **← Voltar**
retornando ao contexto anterior. A ficha mostra:

- avatar, nome real, país, time atual com logo e “desde” (ou **Sem equipe**);
- resumo calculado a partir das estatísticas por agente: premiações, rounds,
  rating e ACS ponderados por rounds, K/D agregado e os agentes mais jogados;
- **desempenho por mapa** calculado a partir das últimas partidas (amostra de
  5, 10, 20, 50 ou todas): jogos, vitórias, aproveitamento, rating, ACS, K/D,
  KAST, ADR e HS%, com destaque para o melhor e o pior mapa (usa ACS quando o
  VLR.gg não publica o rating da partida);
- estatísticas por agente (17 métricas) com retrato de cada agente;
- times anteriores com logo e colocações em eventos com link;
- histórico de partidas paginado e o resumo de vitórias/derrotas da página.

O desempenho por mapa usa o apelido atual do jogador; partidas disputadas com
outro apelido não entram na amostra. As redes sociais e notícias devolvidas pela
API não são exibidas: hoje esses campos vêm genéricos ou vazios.

Dentro de **Equipes**, a aba **Elenco** abre a mesma ficha pelo botão
**Abrir ficha do jogador**. Na **Visão geral**, o seletor **Ver perfil
detalhado** também leva direto à ficha escolhida.

Ao carregar uma equipe, o elenco é salvo na tabela `jogadores` do
`data/processed/sige.sqlite`. A tabela guarda uma linha por jogador (`id`,
alias, nome real, país, função, capitão, comissão, URL, avatar, `team_id`,
nome da equipe e `atualizado_em`) e é usada para listar jogadores já
conhecidos quando a API não devolve o elenco. Reencontrar o mesmo jogador em
outra equipe atualiza a linha, sem duplicar registros. Integrantes com cargo de
comissão técnica (coach, manager, analista) são marcados como `comissao` mesmo
quando a API devolve `is_staff` falso.

## Coletar dados

Com a API em execução e o ambiente virtual do SIGE ativado, a coleta bruta
continua disponível por:

```powershell
python src\ingest.py
```

O coletor grava uma resposta JSON por endpoint em `data/raw/`, com data e hora
no nome. Por padrão usa `http://127.0.0.1:3001`. Para configurar outra URL base:

```powershell
$env:VLRGGAPI_BASE_URL = "http://127.0.0.1:3001"
python src\ingest.py
```

Endpoints consultados:

- `/v2/match?q=results&num_pages=1`
- `/v2/events`
- `/v2/rankings?region=br`
- `/v2/stats?region=americas&timespan=all`
- `/v2/news`

As capturas de `data/raw/` são ignoradas pelo Git; mantenha cópias externas se
precisar arquivar esses dados.

Para atualizar snapshots e resumos sem abrir o painel:

```powershell
.\.venv\Scripts\python.exe -m src.refresh
```

Esse comando pode ser configurado no Agendador de Tarefas do Windows; detalhes
em [docs/guia-usuario.md](./docs/guia-usuario.md).

## Documentação de dados

- [Indicadores e regras](./docs/indicadores.md)
- [Guia do usuário](./docs/guia-usuario.md)
- [Contrato da API JSON](./docs/api-json.md)
- [Dicionário de dados](./docs/dicionario-dados.md)
- [Diagrama ER](./docs/diagrama-er.mmd)
