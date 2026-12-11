"""API JSON para consultar os KPIs persistidos do SIGE."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, status

from src.transform import CAMINHO_BANCO_PADRAO

app = FastAPI(
    title="SIGE KPI API",
    version="1.0.0",
    description="KPIs SIGE persistidos em SQLite.",
)
TABELAS_KPI = tuple(f"resumo_i{i:02}" for i in range(1, 12))


@app.get("/health")
def health() -> dict[str, str]:
    """Endpoint de saúde sem acesso aos dados."""
    return {"status": "ok"}


@app.get("/api/v1/kpis")
def consultar_kpis() -> dict:
    """Retorna as tabelas de resumo disponíveis no SQLite."""
    banco = Path(CAMINHO_BANCO_PADRAO)
    if not banco.is_file():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Banco de resumos ainda não foi criado.",
        )
    try:
        with sqlite3.connect(f"file:{banco}?mode=ro", uri=True) as conexao:
            existentes = {
                linha[0]
                for linha in conexao.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                )
            }
            kpis = {}
            for tabela in TABELAS_KPI:
                if tabela not in existentes:
                    continue
                dados = pd.read_sql_query(f'SELECT * FROM "{tabela}"', conexao)
                kpis[tabela] = json.loads(
                    dados.to_json(orient="records", date_format="iso")
                )
    except sqlite3.Error as erro:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Não foi possível consultar os resumos SIGE.",
        ) from erro
    return {
        "schema_version": "1.0",
        "gerado_em": datetime.now().astimezone().isoformat(),
        "kpis": kpis,
    }
