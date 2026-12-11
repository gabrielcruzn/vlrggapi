# API JSON de KPIs do SIGE

## Endpoint

- `GET /api/v1/kpis`
- Sem autenticação.
- Resposta: `application/json`.
- O serviço escuta na porta `8502`, publicada apenas em `127.0.0.1`.
- `GET /health` retorna apenas o estado do serviço.
- `/openapi.json` e `/docs` descrevem o contrato, mas não expõem dados.

Exemplo PowerShell:

```powershell
curl.exe --fail-with-body http://127.0.0.1:8502/api/v1/kpis
```

## Estrutura da resposta

```json
{
  "schema_version": "1.0",
  "gerado_em": "2026-12-11T18:00:00-03:00",
  "kpis": {
    "resumo_i01": [
      {
        "mapa": "Bind",
        "scrims": 5,
        "vitorias": 3,
        "aproveitamento_pct": 60.0,
        "status_amostra": "suficiente",
        "ids_origem": "[\"scrim-001\", \"scrim-002\"]"
      }
    ]
  }
}
```

Os valores do exemplo são ilustrativos. `kpis` inclui somente tabelas de resumo
existentes no SQLite: `resumo_i01` a `resumo_i11`. Valores ausentes são `null`;
listas persistidas como texto JSON, como `ids_origem`, continuam serializadas
como texto para preservar o tipo real do banco. Cada indicador mantém seus IDs
de origem para drill-down.

Se o banco ainda não existir, a API responde `503`. O endpoint é somente leitura
e não exige credenciais. Não exponha a porta em uma interface pública: a API não
tem autenticação nem TLS nesta instalação.
