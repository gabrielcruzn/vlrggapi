"""Coleta e armazena respostas brutas da API vlrggapi."""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

BASE_URL = os.getenv("VLRGGAPI_BASE_URL", "http://127.0.0.1:3001").rstrip("/")
TIMEOUT_SECONDS = 60
RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"

# Rotas e parâmetros confirmados na documentação/código da API vlrggapi.
ENDPOINTS = {
    "partidas_resultados": ("/v2/match", {"q": "results", "num_pages": 1}),
    "eventos": ("/v2/events", {}),
    "rankings_br": ("/v2/rankings", {"region": "br"}),
    "estatisticas": ("/v2/stats", {"region": "americas", "timespan": "all"}),
    "noticias": ("/v2/news", {}),
}


def coletar_dados(
    base_url: str = BASE_URL,
    pasta_saida: Path = RAW_DIR,
) -> list[Path]:
    """Busca os endpoints e salva os JSONs sem modificar as respostas."""
    pasta_saida.mkdir(parents=True, exist_ok=True)
    momento = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    arquivos_salvos: list[Path] = []
    erros: list[str] = []

    for nome, (rota, parametros) in ENDPOINTS.items():
        url = f"{base_url.rstrip('/')}{rota}"
        try:
            resposta = requests.get(
                url,
                params=parametros,
                timeout=TIMEOUT_SECONDS,
            )
            resposta.raise_for_status()
            dados: Any = resposta.json()
        except requests.RequestException as erro:
            mensagem = f"{nome}: falha ao consultar {url}: {erro}"
            print(mensagem)
            erros.append(mensagem)
            continue
        except ValueError as erro:
            mensagem = f"{nome}: a API não retornou JSON válido em {url}: {erro}"
            print(mensagem)
            erros.append(mensagem)
            continue

        caminho = pasta_saida / f"{nome}_{momento}.json"
        caminho.write_text(
            json.dumps(dados, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        arquivos_salvos.append(caminho)
        print(f"Salvo: {caminho}")

    if erros:
        raise RuntimeError(
            "A coleta terminou com falhas. Verifique se a API está em execução "
            "e confira as mensagens acima."
        )

    return arquivos_salvos


if __name__ == "__main__":
    coletar_dados()
