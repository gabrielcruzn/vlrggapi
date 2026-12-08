# Projeto SIGE - análise de Valorant competitivo

Projeto acadêmico do IFAL - Campus Maceió. Nesta etapa, o coletor salva respostas
brutas da API local `vlrggapi` em `data/raw/`. Os arquivos originais não são
alterados.

## Requisitos

- Python 3.10 ou superior
- Git
- A API `vlrggapi` clonada ao lado desta pasta e iniciada localmente

## Preparar os ambientes (PowerShell)

Na pasta que contém `vlrggapi\` e `projeto-sige\`:

```powershell
cd .\vlrggapi
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install httpx==0.28.1 cachetools==7.2.8 uvicorn==0.54.0 fastapi==0.162.4 selectolax==1.0.2 tzdata
python main.py
```

A API fica em `http://127.0.0.1:3001`; a documentação interativa fica em
`http://127.0.0.1:3001/`. O código da API declara Python 3.11 ou superior. Para
usar outra porta, defina a variável `PORT` antes de iniciar a API.

Em outro terminal PowerShell, na pasta do projeto:

```powershell
cd .\projeto-sige
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Coletar dados

Com a API em execução e o ambiente virtual do projeto ativado, rode:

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
- `/v2/rankings?region=br`
- `/v2/stats?region=americas&timespan=all`
- `/v2/news`

As capturas de `data/raw/` são ignoradas pelo Git; mantenha cópias externas se
precisar arquivar esses dados.
