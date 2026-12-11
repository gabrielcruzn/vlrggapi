"""Execução não interativa de coleta e atualização dos resumos SIGE."""

from __future__ import annotations

import pandas as pd

from src import app
from src.ingest import coletar_dados


def executar_atualizacao() -> dict[str, pd.DataFrame]:
    """Coleta snapshots e recalcula os resumos sem editar os dados brutos."""
    caminho_scrims = app.CAMINHO_SCRIMS
    if not caminho_scrims.is_file():
        raise FileNotFoundError(f"Arquivo de scrims não encontrado: {caminho_scrims}")

    try:
        coletar_dados()
    except RuntimeError as erro:
        print(f"Coleta geral incompleta; tentando atualização com snapshots: {erro}")

    scrims = pd.read_csv(caminho_scrims)
    apelidos = (
        pd.read_csv(app.CAMINHO_APELIDOS)
        if app.CAMINHO_APELIDOS.is_file()
        else None
    )
    resumos = app._atualizar_resumos_scrims(scrims, apelidos)
    print(f"Resumos atualizados: {', '.join(sorted(resumos))}")
    return resumos


if __name__ == "__main__":
    executar_atualizacao()
