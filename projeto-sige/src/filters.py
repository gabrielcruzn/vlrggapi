"""Cálculo sob demanda dos indicadores locais para filtros combinados."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from src.transform import (
    calcular_i01_aproveitamento_por_mapa,
    calcular_i02_saldo_medio_rounds,
    calcular_i03_rounds_por_lado,
    calcular_i04_aproveitamento_por_agente,
    calcular_i05_sequencia_atual,
    calcular_i06_variacao_aproveitamento,
    calcular_i10_cobertura_treino,
    preparar_scrims,
)


def calcular_resumos_filtrados(
    scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
    data_inicio: date | datetime | str,
    data_fim: date | datetime | str,
    minimo_amostra: int,
    mapa: str | None = None,
    adversario: str | None = None,
    agente: str | None = None,
    lado_inicial: str | None = None,
) -> dict[str, pd.DataFrame]:
    """Calcula I01–I06 e I10 para período e dimensões escolhidos pelo usuário."""
    inicio = pd.Timestamp(data_inicio).normalize()
    fim = pd.Timestamp(data_fim).normalize()
    if pd.isna(inicio) or pd.isna(fim) or inicio > fim:
        raise ValueError("O período selecionado precisa ter datas válidas e em ordem.")
    if minimo_amostra < 1:
        raise ValueError("minimo_amostra precisa ser maior que zero.")

    preparados = preparar_scrims(scrims, apelidos)
    limite_exclusivo = fim + pd.Timedelta(days=1)
    mascara = preparados["data_hora"] < limite_exclusivo
    if mapa:
        mascara &= preparados["mapa"].astype(str).str.casefold().eq(mapa.casefold())
    if adversario:
        mascara &= (
            preparados["adversario_padronizado"]
            .astype(str)
            .str.casefold()
            .eq(adversario.casefold())
        )
    if lado_inicial:
        mascara &= (
            preparados["lado_inicial"].astype(str).str.casefold().eq(lado_inicial.casefold())
        )
    if agente:
        alvo = agente.casefold()
        mascara &= preparados["agentes"].astype("string").fillna("").map(
            lambda lista: alvo
            in {nome.strip().casefold() for nome in str(lista).split(";") if nome.strip()}
        )

    dados = preparados.loc[mascara, scrims.columns].copy()
    periodo_dias = (fim - inicio).days + 1
    parametros = {
        "periodo_dias": periodo_dias,
        "minimo_amostra": minimo_amostra,
        "data_fim": limite_exclusivo,
        "apelidos": apelidos,
    }
    resumos = {
        "resumo_i01": calcular_i01_aproveitamento_por_mapa(dados, **parametros),
        "resumo_i02": calcular_i02_saldo_medio_rounds(dados, **parametros),
        "resumo_i03": calcular_i03_rounds_por_lado(dados, **parametros),
        "resumo_i04": calcular_i04_aproveitamento_por_agente(dados, **parametros),
        "resumo_i05": calcular_i05_sequencia_atual(dados, **parametros),
        "resumo_i06": calcular_i06_variacao_aproveitamento(dados, **parametros),
        "resumo_i10": calcular_i10_cobertura_treino(dados, **parametros),
    }
    if agente and not resumos["resumo_i04"].empty:
        resumos["resumo_i04"] = resumos["resumo_i04"].loc[
            resumos["resumo_i04"]["agente"].astype(str).str.casefold().eq(
                agente.casefold()
            )
        ].copy()
    return resumos
