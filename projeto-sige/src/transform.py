"""Prepara scrims e calcula indicadores para análise competitiva."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL

CAMINHO_BANCO_PADRAO = (
    Path(__file__).resolve().parents[1] / "data" / "processed" / "sige.sqlite"
)

TABELA_JOGADORES = "jogadores"
COLUNAS_JOGADOR = (
    "id_jogador",
    "alias",
    "nome_real",
    "pais",
    "funcao",
    "capitao",
    "comissao",
    "url",
    "avatar",
    "team_id",
    "team_name",
    "atualizado_em",
)

COLUNAS_SCRIM = (
    "id_scrim",
    "data_hora",
    "adversario",
    "mapa",
    "placar_nosso",
    "placar_adv",
    "lado_inicial",
    "agentes",
)

COLUNAS_ROUNDS_LADO = ("rounds_ataque_nosso", "rounds_defesa_nosso", "rounds_ataque_adv", "rounds_defesa_adv")
TODOS_OS_MAPAS = "Todos os mapas"
LADO_ATAQUE = "Ataque"
LADO_DEFESA = "Defesa"

# VLR.GG's team-page roster often reports coaches and managers with
# ``is_staff=False``. The role text is the reliable signal, so both are checked.
TERMOS_COMISSAO = (
    "coach",
    "manager",
    "analyst",
    "analista",
    "treinador",
    "gerente",
    "performance",
    "staff",
)


def funcao_indica_comissao(membro: dict) -> bool:
    """Diz se um integrante do elenco é comissão técnica, não jogador."""
    if membro.get("is_staff"):
        return True
    funcao = str(membro.get("role") or "").strip().casefold()
    if not funcao:
        return False
    return any(termo in funcao for termo in TERMOS_COMISSAO)



def _validar_colunas(
    df: pd.DataFrame,
    colunas: Iterable[str],
    nome: str,
) -> None:
    faltantes = [coluna for coluna in colunas if coluna not in df.columns]
    if faltantes:
        raise ValueError(
            f"Colunas ausentes em {nome}: {', '.join(faltantes)}"
        )


def _chave_texto(valor: object) -> str | None:
    if pd.isna(valor):
        return None
    return " ".join(str(valor).strip().casefold().split())


def _mapa_apelidos(apelidos: pd.DataFrame | None) -> dict[str, str]:
    if apelidos is None:
        return {}
    _validar_colunas(apelidos, ("apelido", "nome_padronizado"), "apelidos")

    resultado: dict[str, str] = {}
    for apelido, nome in apelidos[["apelido", "nome_padronizado"]].itertuples(
        index=False, name=None
    ):
        chave = _chave_texto(apelido)
        if chave is None or pd.isna(nome) or not str(nome).strip():
            continue
        nome_padronizado = str(nome).strip()
        if chave in resultado and resultado[chave] != nome_padronizado:
            raise ValueError(f"O apelido '{apelido}' aponta para mais de uma equipe.")
        resultado[chave] = nome_padronizado
    return resultado


def _validar_placar(nosso: object, adversario: object) -> tuple[bool, str | None]:
    if pd.isna(nosso) or pd.isna(adversario):
        return False, "placar ausente ou não numérico"

    nosso_numero = float(nosso)
    adversario_numero = float(adversario)
    if (
        nosso_numero < 0
        or adversario_numero < 0
        or not nosso_numero.is_integer()
        or not adversario_numero.is_integer()
    ):
        return False, "placar negativo ou não inteiro"
    if nosso_numero == adversario_numero:
        return False, "empate não é placar final válido"

    vencedor = max(nosso_numero, adversario_numero)
    perdedor = min(nosso_numero, adversario_numero)
    if vencedor < 13:
        return False, "vencedor não chegou a 13 rounds"
    if vencedor == 13 and perdedor > 11:
        return False, "placar de 13 rounds não pode terminar em 12"
    if vencedor > 13 and vencedor - perdedor != 2:
        return False, "prorrogação exige diferença de 2 rounds"
    return True, None


def preparar_scrims(
    df_scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Marca placares inválidos e duplicatas sem alterar o DataFrame recebido."""
    _validar_colunas(df_scrims, COLUNAS_SCRIM, "scrims")
    scrims = df_scrims.copy()

    if scrims["id_scrim"].isna().any() or scrims["id_scrim"].astype(str).str.strip().eq("").any():
        raise ValueError("Todo scrim precisa ter um id_scrim.")
    scrims["id_scrim"] = scrims["id_scrim"].astype(str).str.strip()

    datas = pd.to_datetime(
        scrims["data_hora"],
        format="mixed",
        errors="coerce",
        utc=True,
    )
    if datas.isna().any():
        raise ValueError("data_hora contém valor ausente ou inválido.")
    scrims["data_hora"] = datas.dt.tz_convert(None)

    scrims["placar_nosso"] = pd.to_numeric(
        scrims["placar_nosso"], errors="coerce"
    )
    scrims["placar_adv"] = pd.to_numeric(scrims["placar_adv"], errors="coerce")
    validacoes = [
        _validar_placar(nosso, adversario)
        for nosso, adversario in zip(
            scrims["placar_nosso"], scrims["placar_adv"]
        )
    ]
    scrims["placar_valido"] = [validade for validade, _ in validacoes]
    scrims["motivo_placar"] = [motivo for _, motivo in validacoes]
    scrims["vitoria"] = (
        scrims["placar_valido"]
        & (scrims["placar_nosso"] > scrims["placar_adv"])
    )
    scrims["saldo_rounds"] = scrims["placar_nosso"] - scrims["placar_adv"]

    mapa = _mapa_apelidos(apelidos)

    def padronizar_adversario(valor: object) -> object:
        chave = _chave_texto(valor)
        if chave is None:
            return pd.NA
        return mapa.get(chave, str(valor).strip())

    scrims["adversario_padronizado"] = scrims["adversario"].apply(
        padronizar_adversario
    )
    chaves_duplicata = scrims.assign(
        _data=scrims["data_hora"].dt.normalize()
    )
    scrims["duplicado"] = chaves_duplicata.duplicated(
        subset=[
            "_data",
            "adversario_padronizado",
            "mapa",
            "placar_nosso",
            "placar_adv",
        ],
        keep="first",
    )
    return scrims


def obter_origens(
    df_scrims: pd.DataFrame,
    ids_origem: object,
) -> pd.DataFrame:
    """Retorna as linhas originais identificadas por ids_origem."""
    _validar_colunas(df_scrims, ("id_scrim",), "scrims")
    if ids_origem is None:
        return df_scrims.iloc[0:0].copy()
    if isinstance(ids_origem, str):
        ids = {ids_origem}
    elif isinstance(ids_origem, Iterable):
        ids = {str(valor) for valor in ids_origem}
    else:
        ids = {str(ids_origem)}
    return df_scrims[df_scrims["id_scrim"].astype(str).isin(ids)].copy()


def _validos(
    df_scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
) -> pd.DataFrame:
    scrims = preparar_scrims(df_scrims, apelidos)
    return scrims.loc[scrims["placar_valido"] & ~scrims["duplicado"]].copy()


def _parametros_periodo(
    periodo_dias: int,
    minimo_amostra: int,
    data_fim: str | date | datetime | pd.Timestamp | None,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    if periodo_dias < 1:
        raise ValueError("periodo_dias precisa ser maior que zero.")
    if minimo_amostra < 1:
        raise ValueError("minimo_amostra precisa ser maior que zero.")

    fim = pd.Timestamp.now() if data_fim is None else pd.Timestamp(data_fim)
    if pd.isna(fim):
        raise ValueError("data_fim precisa ser uma data válida.")
    if fim.tzinfo is not None:
        fim = fim.tz_convert("UTC").tz_localize(None)
    return fim - pd.Timedelta(days=periodo_dias), fim


def _dentro_do_periodo(
    scrims: pd.DataFrame,
    inicio: pd.Timestamp,
    fim: pd.Timestamp,
    fim_exclusivo: bool = False,
) -> pd.DataFrame:
    mascara = scrims["data_hora"] >= inicio
    if fim_exclusivo:
        mascara &= scrims["data_hora"] < fim
    else:
        mascara &= scrims["data_hora"] <= fim
    return scrims.loc[mascara].copy()


def _status_amostra(quantidade: int, minimo_amostra: int) -> str:
    if quantidade < minimo_amostra:
        return "amostra insuficiente"
    return "suficiente"


def _ids(grupo: pd.DataFrame) -> list[str]:
    return grupo["id_scrim"].astype(str).tolist()


def _taxa_vitorias(grupo: pd.DataFrame) -> float:
    if grupo.empty:
        return float("nan")
    return float(grupo["vitoria"].mean() * 100)


# I01: aproveitamento por mapa, lado inicial e adversário no período.
def calcular_i01_aproveitamento_por_mapa(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    periodo = _dentro_do_periodo(_validos(df_scrims, apelidos), inicio, fim)
    colunas = [
        "mapa",
        "lado_inicial",
        "adversario",
        "periodo_inicio",
        "periodo_fim",
        "scrims",
        "vitorias",
        "aproveitamento_pct",
        "status_amostra",
        "ids_origem",
    ]
    linhas = []
    for (mapa, lado, adversario), grupo in periodo.groupby(
        ["mapa", "lado_inicial", "adversario_padronizado"],
        dropna=False,
        sort=False,
    ):
        linhas.append(
            {
                "mapa": mapa,
                "lado_inicial": lado,
                "adversario": adversario,
                "periodo_inicio": inicio,
                "periodo_fim": fim,
                "scrims": len(grupo),
                "vitorias": int(grupo["vitoria"].sum()),
                "aproveitamento_pct": _taxa_vitorias(grupo),
                "status_amostra": _status_amostra(len(grupo), minimo_amostra),
                "ids_origem": _ids(grupo),
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


# I02: saldo médio de rounds por mapa no período.
def calcular_i02_saldo_medio_rounds(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    periodo = _dentro_do_periodo(_validos(df_scrims, apelidos), inicio, fim)
    colunas = [
        "mapa",
        "periodo_inicio",
        "periodo_fim",
        "scrims",
        "saldo_medio_rounds",
        "status_amostra",
        "ids_origem",
    ]
    linhas = []
    for mapa, grupo in periodo.groupby("mapa", dropna=False, sort=False):
        linhas.append(
            {
                "mapa": mapa,
                "periodo_inicio": inicio,
                "periodo_fim": fim,
                "scrims": len(grupo),
                "saldo_medio_rounds": float(grupo["saldo_rounds"].mean()),
                "status_amostra": _status_amostra(len(grupo), minimo_amostra),
                "ids_origem": _ids(grupo),
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


def _normalizar_lado_inicial(valor: object) -> str | None:
    chave = _chave_texto(valor)
    if chave is None:
        return None
    if chave.startswith(("atac", "ataq", "att", "atk")):
        return LADO_ATAQUE
    if chave.startswith("def"):
        return LADO_DEFESA
    return None


def _validar_rounds_lado(
    nosso: object,
    adv: object,
    ataque_n: object,
    defesa_n: object,
    ataque_a: object,
    defesa_a: object,
    lado_inicial: object,
) -> tuple[bool, str | None]:
    valores = [ataque_n, defesa_n, ataque_a, defesa_a]
    if any(pd.isna(v) for v in valores) or pd.isna(nosso) or pd.isna(adv):
        return False, "rounds por lado ausentes ou não numéricos"
    nums = [float(v) for v in valores]
    if any(v < 0 or not v.is_integer() for v in nums):
        return False, "rounds por lado negativos ou não inteiros"
    an, dn, aa, da = nums
    if an + dn != float(nosso) or aa + da != float(adv):
        return False, "rounds por lado não somam o placar"
    jogados_atk, jogados_def = an + da, dn + aa
    total = float(nosso) + float(adv)
    if total > 24 and jogados_atk != jogados_def:
        return False, "prorrogação exige o mesmo número de rounds em cada lado"
    lado = _normalizar_lado_inicial(lado_inicial)
    if total <= 24 and lado is not None:
        primeiro = min(total, 12.0)
        esperado = primeiro if lado == LADO_ATAQUE else total - primeiro
        if jogados_atk != esperado:
            return False, "rounds incompatíveis com o lado inicial"
    return True, None


def calcular_i03_rounds_por_lado(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """I03: rounds vencidos no lado / rounds jogados no lado, por mapa."""
    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    colunas = [
        "mapa",
        "lado",
        "periodo_inicio",
        "periodo_fim",
        "scrims",
        "rounds_vencidos",
        "rounds_perdidos",
        "rounds_jogados",
        "aproveitamento_rounds_pct",
        "status_amostra",
        "ids_origem",
    ]
    presentes = [c for c in COLUNAS_ROUNDS_LADO if c in df_scrims.columns]
    if not presentes:
        return pd.DataFrame(columns=colunas)
    if len(presentes) != len(COLUNAS_ROUNDS_LADO):
        faltam = [c for c in COLUNAS_ROUNDS_LADO if c not in presentes]
        raise ValueError("Colunas de rounds por lado incompletas: " + ", ".join(faltam))
    scrims = preparar_scrims(df_scrims, apelidos)
    for c in COLUNAS_ROUNDS_LADO:
        scrims[c] = pd.to_numeric(scrims[c], errors="coerce")
    checks = [
        _validar_rounds_lado(*row)
        for row in zip(
            scrims.placar_nosso,
            scrims.placar_adv,
            *(scrims[c] for c in COLUNAS_ROUNDS_LADO),
            scrims.lado_inicial,
        )
    ]
    scrims["lados_validos"] = [ok for ok, _ in checks]
    validos = scrims.loc[scrims.placar_valido & ~scrims.duplicado & scrims.lados_validos]
    periodo = _dentro_do_periodo(validos, inicio, fim)
    if periodo.empty:
        return pd.DataFrame(columns=colunas)
    grupos = list(periodo.groupby("mapa", dropna=False, sort=False)) + [(TODOS_OS_MAPAS, periodo)]
    linhas = []
    for mapa, grupo in grupos:
        dados_lados = [
            (
                LADO_ATAQUE,
                grupo.rounds_ataque_nosso.sum(),
                (grupo.rounds_ataque_nosso + grupo.rounds_defesa_adv).sum(),
            ),
            (
                LADO_DEFESA,
                grupo.rounds_defesa_nosso.sum(),
                (grupo.rounds_defesa_nosso + grupo.rounds_ataque_adv).sum(),
            ),
        ]
        for lado, vencidos, jogados in dados_lados:
            linhas.append(
                {
                    "mapa": mapa,
                    "lado": lado,
                    "periodo_inicio": inicio,
                    "periodo_fim": fim,
                    "scrims": len(grupo),
                    "rounds_vencidos": int(vencidos),
                    "rounds_perdidos": int(jogados - vencidos),
                    "rounds_jogados": int(jogados),
                    "aproveitamento_rounds_pct": (
                        float(vencidos / jogados * 100)
                        if jogados
                        else float("nan")
                    ),
                    "status_amostra": _status_amostra(len(grupo), minimo_amostra),
                    "ids_origem": _ids(grupo),
                }
            )
    return pd.DataFrame(linhas, columns=colunas)


def _separar_agentes(valor: object) -> list[str]:
    if isinstance(valor, (list, tuple, set)):
        partes = valor
    elif pd.isna(valor):
        return []
    else:
        partes = str(valor).split(";")
    return list(dict.fromkeys(str(parte).strip() for parte in partes if str(parte).strip()))


# I04: aproveitamento por agente e mapa no período.
def calcular_i04_aproveitamento_por_agente(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    periodo = _dentro_do_periodo(_validos(df_scrims, apelidos), inicio, fim)
    linhas_agentes = []
    for _, scrim in periodo.iterrows():
        for agente in _separar_agentes(scrim["agentes"]):
            linhas_agentes.append(
                {
                    "id_scrim": scrim["id_scrim"],
                    "agente": agente,
                    "mapa": scrim["mapa"],
                    "vitoria": bool(scrim["vitoria"]),
                }
            )
    por_agente = pd.DataFrame(
        linhas_agentes,
        columns=["id_scrim", "agente", "mapa", "vitoria"],
    )
    colunas = [
        "agente",
        "mapa",
        "periodo_inicio",
        "periodo_fim",
        "scrims",
        "vitorias",
        "aproveitamento_pct",
        "status_amostra",
        "ids_origem",
    ]
    linhas = []
    for (agente, mapa), grupo in por_agente.groupby(
        ["agente", "mapa"], dropna=False, sort=False
    ):
        linhas.append(
            {
                "agente": agente,
                "mapa": mapa,
                "periodo_inicio": inicio,
                "periodo_fim": fim,
                "scrims": len(grupo),
                "vitorias": int(grupo["vitoria"].sum()),
                "aproveitamento_pct": _taxa_vitorias(grupo),
                "status_amostra": _status_amostra(len(grupo), minimo_amostra),
                "ids_origem": grupo["id_scrim"].astype(str).tolist(),
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


# I05: sequência consecutiva mais recente dentro do período selecionado.
def calcular_i05_sequencia_atual(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    periodo = _dentro_do_periodo(_validos(df_scrims, apelidos), inicio, fim)
    ordenado = periodo.sort_values("data_hora", kind="mergesort")
    ids_sequencia: list[str] = []
    sequencia = 0
    resultado_mais_recente: str | None = None

    if not ordenado.empty:
        vitoria_recente = bool(ordenado.iloc[-1]["vitoria"])
        resultado_mais_recente = "vitória" if vitoria_recente else "derrota"
        for _, scrim in ordenado.iloc[::-1].iterrows():
            if bool(scrim["vitoria"]) != vitoria_recente:
                break
            ids_sequencia.append(str(scrim["id_scrim"]))
        sequencia = len(ids_sequencia) if vitoria_recente else -len(ids_sequencia)

    return pd.DataFrame(
        [
            {
                "periodo_inicio": inicio,
                "periodo_fim": fim,
                "scrims_periodo": len(periodo),
                "resultado_mais_recente": resultado_mais_recente,
                "sequencia_atual": sequencia,
                "status_amostra": _status_amostra(len(periodo), minimo_amostra),
                "ids_origem": ids_sequencia,
            }
        ]
    )


# I06: diferença, em pontos percentuais, entre os dois períodos consecutivos.
def calcular_i06_variacao_aproveitamento(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    inicio_atual, fim_atual = _parametros_periodo(
        periodo_dias, minimo_amostra, data_fim
    )
    validos = _validos(df_scrims, apelidos)
    inicio_anterior = inicio_atual - pd.Timedelta(days=periodo_dias)
    atual = _dentro_do_periodo(validos, inicio_atual, fim_atual)
    anterior = _dentro_do_periodo(
        validos,
        inicio_anterior,
        inicio_atual,
        fim_exclusivo=True,
    )
    taxa_atual = _taxa_vitorias(atual)
    taxa_anterior = _taxa_vitorias(anterior)
    variacao = (
        taxa_atual - taxa_anterior
        if not pd.isna(taxa_atual) and not pd.isna(taxa_anterior)
        else float("nan")
    )
    suficiente = (
        len(atual) >= minimo_amostra and len(anterior) >= minimo_amostra
    )
    return pd.DataFrame(
        [
            {
                "periodo_atual_inicio": inicio_atual,
                "periodo_atual_fim": fim_atual,
                "periodo_anterior_inicio": inicio_anterior,
                "periodo_anterior_fim": inicio_atual,
                "scrims_atual": len(atual),
                "scrims_anterior": len(anterior),
                "aproveitamento_atual_pct": taxa_atual,
                "aproveitamento_anterior_pct": taxa_anterior,
                "variacao_pp": variacao,
                "status_amostra": (
                    "suficiente" if suficiente else "amostra insuficiente"
                ),
                "ids_origem_atual": _ids(atual),
                "ids_origem_anterior": _ids(anterior),
                "ids_origem": _ids(atual) + _ids(anterior),
            }
        ]
    )


# I10: participação de cada mapa no total de scrims do período.
def calcular_i10_cobertura_treino(
    df_scrims: pd.DataFrame,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    periodo = _dentro_do_periodo(_validos(df_scrims, apelidos), inicio, fim)
    colunas = [
        "mapa",
        "periodo_inicio",
        "periodo_fim",
        "scrims_mapa",
        "scrims_total",
        "cobertura_pct",
        "status_amostra",
        "ids_mapa",
        "ids_origem",
    ]
    if periodo.empty:
        return pd.DataFrame(columns=colunas)

    total = len(periodo)
    ids_periodo = _ids(periodo)
    linhas = []
    for mapa, grupo in periodo.groupby("mapa", dropna=False, sort=False):
        linhas.append(
            {
                "mapa": mapa,
                "periodo_inicio": inicio,
                "periodo_fim": fim,
                "scrims_mapa": len(grupo),
                "scrims_total": total,
                "cobertura_pct": len(grupo) / total * 100,
                "status_amostra": _status_amostra(total, minimo_amostra),
                "ids_mapa": _ids(grupo),
                "ids_origem": ids_periodo,
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


def calcular_i07_aproveitamento_contra_superior(
    df_scrims: pd.DataFrame,
    rankings: pd.DataFrame,
    equipe_referencia: str,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    apelidos: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Calcula aproveitamento apenas contra equipes acima no ranking regional."""
    _validar_colunas(rankings, ("rank", "team"), "rankings")
    if not equipe_referencia.strip():
        raise ValueError("equipe_referencia não pode estar vazia.")
    mapa_apelidos = _mapa_apelidos(apelidos)

    def nome_padronizado(valor: object) -> str:
        chave = _chave_texto(valor)
        if chave is None:
            return ""
        return mapa_apelidos.get(chave, str(valor).strip())

    ranking_limpo = rankings[["rank", "team"]].copy()
    ranking_limpo["team_padronizado"] = ranking_limpo["team"].map(nome_padronizado)
    ranking_limpo["posicao"] = pd.to_numeric(
        ranking_limpo["rank"].astype(str).str.replace("#", "", regex=False),
        errors="coerce",
    )
    ranking_limpo = ranking_limpo.dropna(subset=["posicao"])
    posicoes = ranking_limpo.set_index("team_padronizado")["posicao"].to_dict()
    referencia = nome_padronizado(equipe_referencia)
    if referencia not in posicoes:
        raise ValueError(
            f"A equipe '{equipe_referencia}' não foi encontrada no ranking fornecido."
        )
    rank_referencia = float(posicoes[referencia])

    inicio, fim = _parametros_periodo(periodo_dias, minimo_amostra, data_fim)
    periodo = _dentro_do_periodo(
        _validos(df_scrims, apelidos), inicio, fim
    )
    periodo["rank_adversario"] = periodo["adversario_padronizado"].map(
        lambda nome: posicoes.get(nome_padronizado(nome))
    )
    superiores = periodo.loc[periodo["rank_adversario"] < rank_referencia]
    colunas = [
        "adversario",
        "mapa",
        "rank_adversario",
        "rank_referencia",
        "periodo_inicio",
        "periodo_fim",
        "scrims",
        "vitorias",
        "aproveitamento_pct",
        "status_amostra",
        "ids_origem",
    ]
    linhas = []
    for (adversario, mapa), grupo in superiores.groupby(
        ["adversario_padronizado", "mapa"], dropna=False, sort=False
    ):
        linhas.append(
            {
                "adversario": adversario,
                "mapa": mapa,
                "rank_adversario": int(grupo["rank_adversario"].iloc[0]),
                "rank_referencia": int(rank_referencia),
                "periodo_inicio": inicio,
                "periodo_fim": fim,
                "scrims": len(grupo),
                "vitorias": int(grupo["vitoria"].sum()),
                "aproveitamento_pct": float(grupo["vitoria"].mean() * 100),
                "status_amostra": _status_amostra(len(grupo), minimo_amostra),
                "ids_origem": _ids(grupo),
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


def calcular_i08_forma_recente_adversario(
    partidas: pd.DataFrame,
    adversario: str,
    minimo_amostra: int = 5,
) -> pd.DataFrame:
    """Calcula a forma nas cinco partidas oficiais mais recentes do adversário."""
    _validar_colunas(partidas, ("match_id", "date", "result"), "partidas oficiais")
    if minimo_amostra < 1:
        raise ValueError("minimo_amostra precisa ser maior que zero.")
    if not adversario.strip():
        raise ValueError("adversario não pode estar vazio.")

    historico = partidas.copy()
    historico["data_partida"] = pd.to_datetime(
        historico["date"], format="mixed", errors="coerce"
    )
    historico["resultado_normalizado"] = (
        historico["result"].astype(str).str.strip().str.casefold()
    )
    historico = historico.loc[
        historico["data_partida"].notna()
        & historico["resultado_normalizado"].isin({"win", "loss"})
    ].sort_values("data_partida", ascending=False, kind="stable")
    recentes = historico.head(5).copy()
    vitorias = int(recentes["resultado_normalizado"].eq("win").sum())
    sequencia_vitorias = 0
    for resultado in recentes["resultado_normalizado"]:
        if resultado != "win":
            break
        sequencia_vitorias += 1
    completa = len(recentes) == 5
    suficiente = len(recentes) >= minimo_amostra and completa
    eventos = (
        recentes["event"].dropna().astype(str).str.strip().drop_duplicates().tolist()
        if "event" in recentes.columns
        else []
    )
    return pd.DataFrame(
        [
            {
                "adversario": adversario,
                "eventos": eventos,
                "partidas_consideradas": len(recentes),
                "vitorias": vitorias,
                "sequencia_vitorias": sequencia_vitorias,
                "forma_pct": vitorias / 5 * 100 if suficiente else float("nan"),
                "status_amostra": (
                    "suficiente" if suficiente else "amostra insuficiente"
                ),
                "ids_origem": recentes["match_id"].astype(str).tolist(),
                "origens_json": json.dumps(
                    recentes[["match_id", "date", "result"]].to_dict("records"),
                    ensure_ascii=False,
                    default=str,
                ),
            }
        ]
    )


def calcular_i09_mapas_mais_jogados_adversario(
    mapas_partidas: pd.DataFrame,
    adversario: str,
    team_id: str | None = None,
) -> pd.DataFrame:
    """Conta mapas por partida detalhada ou pelo resumo oficial da equipe."""
    if not adversario.strip():
        raise ValueError("adversario não pode estar vazio.")
    colunas = ["adversario", "mapa", "partidas", "ids_origem", "fonte_origem"]
    linhas = []
    if {"match_id", "map_name"}.issubset(mapas_partidas.columns):
        mapas = mapas_partidas.copy()
        mapas["map_name"] = mapas["map_name"].astype(str).str.strip()
        mapas = mapas.loc[mapas["map_name"].ne("") & mapas["map_name"].ne("nan")]
        for mapa, grupo in mapas.groupby("map_name", sort=False):
            ids = grupo["match_id"].astype(str).tolist()
            linhas.append(
                {
                    "adversario": adversario,
                    "mapa": mapa,
                    "partidas": len(grupo),
                    "ids_origem": ids,
                    "fonte_origem": ", ".join(
                        f"/v2/match/{match_id}/details" for match_id in ids
                    ),
                    "origens_json": json.dumps(
                        grupo.to_dict("records"), ensure_ascii=False, default=str
                    ),
                }
            )
    else:
        _validar_colunas(
            mapas_partidas, ("map", "games"), "estatísticas de mapa do adversário"
        )
        if not team_id or not str(team_id).isdigit():
            raise ValueError("team_id é obrigatório para rastrear estatísticas agregadas.")
        for _, linha in mapas_partidas.iterrows():
            mapa = str(linha["map"]).strip()
            jogos = pd.to_numeric(linha["games"], errors="coerce")
            if not mapa or mapa.casefold() == "nan" or pd.isna(jogos) or jogos <= 0:
                continue
            linhas.append(
                {
                    "adversario": adversario,
                    "mapa": mapa,
                    "partidas": int(jogos),
                    "ids_origem": [f"team:{team_id}"],
                    "fonte_origem": f"/v2/team/{team_id}/stats",
                    "origens_json": json.dumps(
                        linha.to_dict(), ensure_ascii=False, default=str
                    ),
                }
            )
    return pd.DataFrame(linhas, columns=colunas)


def calcular_i11_noticias_recentes_adversario(
    noticias: pd.DataFrame,
    adversario: str,
    apelidos: pd.DataFrame | None = None,
    periodo_dias: int = 7,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Conta notícias recentes que mencionam o adversário no título ou texto."""
    _validar_colunas(
        noticias,
        ("title", "description", "date", "url_path"),
        "notícias oficiais",
    )
    if not adversario.strip():
        raise ValueError("adversario não pode estar vazio.")
    if periodo_dias < 1:
        raise ValueError("periodo_dias precisa ser maior que zero.")
    fim = pd.Timestamp.now() if data_fim is None else pd.Timestamp(data_fim)
    if fim.tzinfo is not None:
        fim = fim.tz_convert("UTC").tz_localize(None)
    inicio = fim - pd.Timedelta(days=periodo_dias)

    nomes = {adversario.strip()}
    if apelidos is not None:
        _validar_colunas(apelidos, ("apelido", "nome_padronizado"), "apelidos")
        for apelido, padronizado in apelidos[
            ["apelido", "nome_padronizado"]
        ].itertuples(index=False, name=None):
            if _chave_texto(padronizado) == _chave_texto(adversario):
                nomes.add(str(apelido).strip())
    padroes = [
        re.compile(rf"(?<!\w){re.escape(nome)}(?!\w)", re.IGNORECASE)
        for nome in nomes
        if nome
    ]

    def converter_data(valor: object) -> pd.Timestamp:
        texto = str(valor).strip()
        relativo = re.fullmatch(
            r"(?:(\d+)\s+)?(minute|hour|day|week|month|year)s?\s+ago",
            texto.casefold(),
        )
        if relativo:
            quantidade = int(relativo.group(1) or "1")
            dias_por_unidade = {
                "minute": 1 / 1440,
                "hour": 1 / 24,
                "day": 1,
                "week": 7,
                "month": 30,
                "year": 365,
            }
            return fim - pd.Timedelta(
                days=quantidade * dias_por_unidade[relativo.group(2)]
            )
        if texto.casefold() == "today":
            return fim
        if texto.casefold() == "yesterday":
            return fim - pd.Timedelta(days=1)
        data = pd.to_datetime(texto, errors="coerce")
        if pd.notna(data) and data.tzinfo is not None:
            data = data.tz_convert("UTC").tz_localize(None)
        return data

    linhas = []
    for _, noticia in noticias.iterrows():
        data_noticia = converter_data(noticia["date"])
        if pd.isna(data_noticia) or not inicio <= data_noticia <= fim:
            continue
        texto = f"{noticia['title']} {noticia['description']}"
        if not any(padrao.search(texto) for padrao in padroes):
            continue
        linhas.append(
            {
                "url_path": str(noticia["url_path"]),
                "title": noticia["title"],
                "description": noticia["description"],
                "date": noticia["date"],
            }
        )
    return pd.DataFrame(
        [
            {
                "adversario": adversario,
                "noticias_7_dias": len(linhas),
                "ids_origem": [linha["url_path"] for linha in linhas],
                "origens_json": json.dumps(linhas, ensure_ascii=False, default=str),
            }
        ]
    )


def atualizar_resumos_sqlite(
    df_scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None = None,
    periodo_dias: int = 30,
    minimo_amostra: int = 5,
    data_fim: str | date | datetime | pd.Timestamp | None = None,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
    rankings: pd.DataFrame | None = None,
    equipe_referencia: str | None = None,
    historicos_adversarios: dict[str, pd.DataFrame] | None = None,
    estatisticas_adversarios: dict[str, tuple[str, pd.DataFrame]] | None = None,
    noticias_adversarios: dict[str, pd.DataFrame] | None = None,
) -> dict[str, pd.DataFrame]:
    """Calcula os indicadores e substitui suas tabelas-resumo no SQLite."""
    funcoes = {
        "resumo_i01": calcular_i01_aproveitamento_por_mapa,
        "resumo_i02": calcular_i02_saldo_medio_rounds,
        "resumo_i03": calcular_i03_rounds_por_lado,
        "resumo_i04": calcular_i04_aproveitamento_por_agente,
        "resumo_i05": calcular_i05_sequencia_atual,
        "resumo_i06": calcular_i06_variacao_aproveitamento,
        "resumo_i10": calcular_i10_cobertura_treino,
    }
    resumos = {
        nome: funcao(
            df_scrims,
            periodo_dias=periodo_dias,
            minimo_amostra=minimo_amostra,
            data_fim=data_fim,
            apelidos=apelidos,
        )
        for nome, funcao in funcoes.items()
    }
    if rankings is not None or equipe_referencia is not None:
        if rankings is None or equipe_referencia is None:
            raise ValueError(
                "rankings e equipe_referencia precisam ser informados juntos."
            )
        resumos["resumo_i07"] = calcular_i07_aproveitamento_contra_superior(
            df_scrims,
            rankings,
            equipe_referencia,
            periodo_dias=periodo_dias,
            minimo_amostra=minimo_amostra,
            data_fim=data_fim,
            apelidos=apelidos,
        )
    if historicos_adversarios is not None:
        resumos["resumo_i08"] = pd.concat(
            [
                calcular_i08_forma_recente_adversario(historico, adversario)
                for adversario, historico in historicos_adversarios.items()
            ],
            ignore_index=True,
        ) if historicos_adversarios else pd.DataFrame(
            columns=[
                "adversario",
                "eventos",
                "partidas_consideradas",
                "vitorias",
                "sequencia_vitorias",
                "forma_pct",
                "status_amostra",
                "ids_origem",
                "origens_json",
            ]
        )
    if estatisticas_adversarios is not None:
        resumos["resumo_i09"] = pd.concat(
            [
                calcular_i09_mapas_mais_jogados_adversario(
                    estatisticas,
                    adversario,
                    team_id,
                )
                for adversario, (team_id, estatisticas) in estatisticas_adversarios.items()
            ],
            ignore_index=True,
        ) if estatisticas_adversarios else pd.DataFrame(
            columns=[
                "adversario",
                "mapa",
                "partidas",
                "ids_origem",
                "fonte_origem",
                "origens_json",
            ]
        )
    if noticias_adversarios is not None:
        resumos["resumo_i11"] = pd.concat(
            [
                calcular_i11_noticias_recentes_adversario(
                    noticias,
                    adversario,
                    apelidos=apelidos,
                    data_fim=data_fim,
                )
                for adversario, noticias in noticias_adversarios.items()
            ],
            ignore_index=True,
        ) if noticias_adversarios else pd.DataFrame(
            columns=["adversario", "noticias_7_dias", "ids_origem", "origens_json"]
        )

    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(caminho)))
    try:
        with engine.begin() as conexao:
            trilha = preparar_scrims(df_scrims, apelidos)
            auditoria = []
            for _, linha in trilha.iterrows():
                status = (
                    "placar inválido"
                    if not linha["placar_valido"]
                    else "duplicado"
                    if linha["duplicado"]
                    else "válido"
                )
                motivos = []
                if pd.notna(linha["motivo_placar"]) and linha["motivo_placar"]:
                    motivos.append(str(linha["motivo_placar"]))
                if linha["duplicado"]:
                    motivos.append("duplicata conforme RN06")
                origem = json.dumps(
                    linha.to_dict(), ensure_ascii=False, default=str, sort_keys=True
                )
                chave = hashlib.sha256(
                    f"{linha['id_scrim']}|{status}|{origem}".encode()
                ).hexdigest()
                auditoria.append(
                    {
                        "id_auditoria": chave,
                        "id_scrim": str(linha["id_scrim"]),
                        "status": status,
                        "motivo": "; ".join(motivos) or None,
                        "origem_json": origem,
                    }
                )
            auditoria_df = pd.DataFrame(auditoria)
            if not auditoria_df.empty:
                if inspect(conexao).has_table("auditoria_scrims"):
                    existentes = pd.read_sql_query(
                        "SELECT id_auditoria FROM auditoria_scrims", conexao
                    )["id_auditoria"]
                    auditoria_df = auditoria_df[
                        ~auditoria_df["id_auditoria"].isin(existentes)
                    ]
                if not auditoria_df.empty:
                    auditoria_df.to_sql(
                        "auditoria_scrims",
                        con=conexao,
                        if_exists="append",
                        index=False,
                    )
            for nome, resumo in resumos.items():
                persistivel = resumo.copy()
                for coluna in persistivel.columns:
                    if persistivel[coluna].dtype == object:
                        persistivel[coluna] = persistivel[coluna].map(
                            lambda valor: (
                                json.dumps(valor, ensure_ascii=False)
                                if isinstance(valor, (list, tuple, dict))
                                else valor
                            )
                        )
                persistivel.to_sql(
                    nome,
                    con=conexao,
                    if_exists="replace",
                    index=False,
                )
    finally:
        engine.dispose()
    return resumos


def preparar_jogadores(
    elenco: object,
    team_id: str,
    team_name: str,
    atualizado_em: str | datetime | None = None,
) -> pd.DataFrame:
    """Normaliza o elenco recebido da API para a tabela local de jogadores."""
    if not isinstance(elenco, list):
        raise ValueError("O perfil da equipe não contém uma lista de elenco válida.")
    momento = (
        datetime.now().astimezone().replace(microsecond=0).isoformat()
        if atualizado_em is None
        else pd.Timestamp(atualizado_em).isoformat()
    )
    linhas = []
    vistos: set[str] = set()
    for membro in elenco:
        if not isinstance(membro, dict):
            raise ValueError("O perfil da equipe contém um integrante inválido.")
        id_jogador = str(membro.get("id") or "").strip()
        if not id_jogador.isdigit() or id_jogador in vistos:
            continue
        vistos.add(id_jogador)
        linhas.append(
            {
                "id_jogador": id_jogador,
                "alias": str(membro.get("alias") or "").strip(),
                "nome_real": str(membro.get("real_name") or "").strip(),
                "pais": str(membro.get("country") or "").strip(),
                "funcao": str(membro.get("role") or "").strip(),
                "capitao": bool(membro.get("is_captain")),
                "comissao": funcao_indica_comissao(membro),
                "url": str(membro.get("url") or "").strip(),
                "avatar": str(membro.get("avatar") or "").strip(),
                "team_id": str(team_id),
                "team_name": str(team_name).strip(),
                "atualizado_em": momento,
            }
        )
    return pd.DataFrame(linhas, columns=COLUNAS_JOGADOR)


def persistir_jogadores(
    elenco: object,
    team_id: str,
    team_name: str,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
    atualizado_em: str | datetime | None = None,
) -> pd.DataFrame:
    """Grava o elenco no SQLite sem apagar jogadores de outras equipes."""
    novos = preparar_jogadores(elenco, team_id, team_name, atualizado_em)
    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(caminho)))
    try:
        with engine.begin() as conexao:
            if inspect(conexao).has_table(TABELA_JOGADORES):
                existentes = pd.read_sql_query(
                    f'SELECT * FROM "{TABELA_JOGADORES}"', conexao
                ).reindex(columns=COLUNAS_JOGADOR)
            else:
                existentes = pd.DataFrame(columns=COLUNAS_JOGADOR)
            combinados = pd.concat([existentes, novos], ignore_index=True)
            combinados = combinados.drop_duplicates(
                subset=["id_jogador"], keep="last"
            )
            combinados.to_sql(
                TABELA_JOGADORES,
                con=conexao,
                if_exists="replace",
                index=False,
            )
    finally:
        engine.dispose()
    return combinados.reset_index(drop=True)


def carregar_jogadores(
    team_id: str | None = None,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> pd.DataFrame:
    """Lê os jogadores persistidos, opcionalmente filtrando por equipe."""
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return pd.DataFrame(columns=COLUNAS_JOGADOR)
    engine = create_engine(URL.create("sqlite", database=str(caminho)))
    try:
        with engine.connect() as conexao:
            if not inspect(conexao).has_table(TABELA_JOGADORES):
                return pd.DataFrame(columns=COLUNAS_JOGADOR)
            jogadores = pd.read_sql_query(
                f'SELECT * FROM "{TABELA_JOGADORES}"', conexao
            )
    finally:
        engine.dispose()
    if team_id is not None:
        jogadores = jogadores.loc[
            jogadores["team_id"].astype(str) == str(team_id)
        ]
    return jogadores.reindex(columns=COLUNAS_JOGADOR).reset_index(drop=True)
