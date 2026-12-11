"""Geração de relatórios SIGE a partir dos resumos persistidos."""

from __future__ import annotations

import json

import pandas as pd

from src.transform import preparar_scrims


def _tabela(resumos: dict[str, pd.DataFrame], nome: str) -> pd.DataFrame:
    tabela = resumos.get(nome)
    return tabela.copy() if isinstance(tabela, pd.DataFrame) else pd.DataFrame()


def gerar_relatorio_semanal(
    resumos: dict[str, pd.DataFrame],
    meta_aproveitamento_pct: float | None = None,
    minimo_amostra: int = 5,
) -> dict[str, pd.DataFrame]:
    """Monta R1 com indicadores do time e a comparação com a meta configurada."""
    if minimo_amostra < 1:
        raise ValueError("minimo_amostra precisa ser maior que zero.")
    i01 = _tabela(resumos, "resumo_i01")
    if not i01.empty and "mapa" in i01.columns:
        agregacao = {"scrims": "sum", "vitorias": "sum"}
        mapa = i01.groupby("mapa", as_index=False).agg(agregacao)
        origens = (
            i01.groupby("mapa")["ids_origem"]
            .apply(_ids_agregados)
            .to_dict()
        )
        mapa["ids_origem"] = mapa["mapa"].map(origens)
        mapa["aproveitamento_pct"] = (
            mapa["vitorias"].div(mapa["scrims"]).mul(100)
        )
        mapa["status_amostra"] = mapa["scrims"].map(
            lambda quantidade: (
                "suficiente" if quantidade >= minimo_amostra else "amostra insuficiente"
            )
        )
        if meta_aproveitamento_pct is None:
            mapa["meta_aproveitamento_pct"] = pd.NA
            mapa["atingiu_meta"] = "meta não configurada"
        else:
            mapa["meta_aproveitamento_pct"] = meta_aproveitamento_pct
            mapa["atingiu_meta"] = mapa["aproveitamento_pct"].ge(
                meta_aproveitamento_pct
            )
        i01 = mapa
    return {
        "i01_aproveitamento_por_mapa": i01,
        "i02_saldo_medio_de_rounds": _tabela(resumos, "resumo_i02"),
        "i05_sequencia_atual": _tabela(resumos, "resumo_i05"),
        "i06_variacao_de_aproveitamento": _tabela(resumos, "resumo_i06"),
        "i10_cobertura_de_treino": _tabela(resumos, "resumo_i10"),
    }


def gerar_ficha_adversario(
    adversario: str,
    resumos: dict[str, pd.DataFrame],
    scrims: pd.DataFrame,
    rankings: pd.DataFrame | None = None,
    nome_equipe_oficial: str | None = None,
    apelidos: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """Monta R2 apenas com dados vinculados ao adversário selecionado."""
    nome = adversario.strip().casefold()
    if not nome:
        raise ValueError("Selecione um adversário para gerar a ficha.")

    def filtrar(nome_tabela: str) -> pd.DataFrame:
        tabela = _tabela(resumos, nome_tabela)
        if "adversario" not in tabela.columns:
            return tabela.iloc[0:0].copy()
        return tabela.loc[
            tabela["adversario"].astype(str).str.strip().str.casefold().eq(nome)
        ].copy()

    if scrims.empty:
        historico = pd.DataFrame()
    else:
        if "adversario" not in scrims.columns:
            raise ValueError("O CSV de scrims precisa conter a coluna adversario.")
        if apelidos is not None:
            padronizadas = preparar_scrims(scrims, apelidos)
            mascara_adversario = (
                padronizadas["adversario_padronizado"]
                .astype(str)
                .str.strip()
                .str.casefold()
                .eq(nome)
            )
        else:
            mascara_adversario = (
                scrims["adversario"].astype(str).str.strip().str.casefold().eq(nome)
            )
        historico = scrims.loc[mascara_adversario].copy()
        colunas = [
            "id_scrim",
            "data_hora",
            "adversario",
            "mapa",
            "placar_nosso",
            "placar_adv",
        ]
        historico = historico[[coluna for coluna in colunas if coluna in historico]]

    nome_ranking = (nome_equipe_oficial or adversario).strip().casefold()
    ranking = pd.DataFrame(columns=["rank", "team", "fonte_origem"])
    if rankings is not None and {"rank", "team"}.issubset(rankings.columns):
        ranking = rankings.loc[
            rankings["team"].astype(str).str.strip().str.casefold().eq(nome_ranking),
            ["rank", "team"],
        ].copy()
        ranking["fonte_origem"] = "/v2/rankings?region=br"

    return {
        "ranking_oficial": ranking,
        "aproveitamento_i07": filtrar("resumo_i07"),
        "forma_recente_i08": filtrar("resumo_i08"),
        "mapas_oficiais_i09": filtrar("resumo_i09"),
        "noticias_recentes_i11": filtrar("resumo_i11"),
        "historico_de_scrims": historico,
    }


def gerar_relatorio_pre_campeonato(
    adversario: str,
    resumos: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """Cruza mapas fortes do time com os mapas oficiais mais jogados pelo rival."""
    i01 = _tabela(resumos, "resumo_i01")
    i04 = _tabela(resumos, "resumo_i04")
    i09 = _tabela(resumos, "resumo_i09")
    if i01.empty or "mapa" not in i01.columns:
        return pd.DataFrame(
            columns=[
                "mapa",
                "aproveitamento_pct",
                "agente_recomendado",
                "aproveitamento_agente_pct",
                "partidas_adversario",
                "ids_origem",
                "ids_origem_i04",
                "ids_origem_i09",
            ]
        )

    mapa_time = i01.groupby("mapa", as_index=False).agg(
        scrims=("scrims", "sum"),
        vitorias=("vitorias", "sum"),
    )
    mapa_time["aproveitamento_pct"] = (
        mapa_time["vitorias"].div(mapa_time["scrims"]).mul(100)
    )
    mapa_time = mapa_time.sort_values(
        ["aproveitamento_pct", "scrims"], ascending=[False, False], kind="stable"
    )
    mapa_time["prioridade_time"] = range(1, len(mapa_time) + 1)

    agentes = pd.DataFrame(
        columns=[
            "mapa",
            "agente_recomendado",
            "aproveitamento_agente_pct",
            "ids_origem_i04",
        ]
    )
    if {"mapa", "agente", "aproveitamento_pct"}.issubset(i04.columns):
        agentes = (
            i04.sort_values("aproveitamento_pct", ascending=False, kind="stable")
            .drop_duplicates("mapa")
            .rename(
                columns={
                    "agente": "agente_recomendado",
                    "aproveitamento_pct": "aproveitamento_agente_pct",
                    "ids_origem": "ids_origem_i04",
                }
            )[
                [
                    "mapa",
                    "agente_recomendado",
                    "aproveitamento_agente_pct",
                    "ids_origem_i04",
                ]
            ]
        )

    mapas_rival = pd.DataFrame(
        columns=["mapa", "partidas_adversario", "ids_origem_i09"]
    )
    if {"adversario", "mapa", "partidas"}.issubset(i09.columns):
        mapas_rival = i09.loc[
            i09["adversario"].astype(str).str.strip().str.casefold()
            == adversario.strip().casefold()
        ].rename(
            columns={
                "partidas": "partidas_adversario",
                "ids_origem": "ids_origem_i09",
            }
        )
        colunas_rival = ["mapa", "partidas_adversario"]
        if "ids_origem_i09" in mapas_rival.columns:
            colunas_rival.append("ids_origem_i09")
        mapas_rival = mapas_rival[colunas_rival]

    resultado = mapa_time.merge(agentes, on="mapa", how="left").merge(
        mapas_rival, on="mapa", how="left"
    )
    resultado["partidas_adversario"] = (
        resultado["partidas_adversario"].fillna(0).astype(int)
    )
    origem_i01 = (
        i01.groupby("mapa")["ids_origem"]
        .apply(lambda grupos: [item for grupo in grupos for item in _lista_ids(grupo)])
        .to_dict()
    )
    resultado["ids_origem_i01"] = resultado["mapa"].map(origem_i01)
    resultado["ids_origem"] = resultado["ids_origem_i01"]
    for coluna in ("ids_origem_i04", "ids_origem_i09"):
        if coluna not in resultado.columns:
            resultado[coluna] = [[] for _ in range(len(resultado))]
        else:
            resultado[coluna] = resultado[coluna].map(_lista_ids)
    return resultado.sort_values("prioridade_time", kind="stable").reset_index(drop=True)


def _lista_ids(valor: object) -> list[str]:
    if isinstance(valor, (list, tuple)):
        return [str(item) for item in valor]
    if not isinstance(valor, str) or not valor.strip():
        return []
    try:
        itens = json.loads(valor)
    except json.JSONDecodeError:
        return [valor]
    return [str(item) for item in itens] if isinstance(itens, list) else [valor]


def simular_vitoria_adicional(
    scrims: int,
    vitorias: int,
) -> dict[str, float]:
    """Calcula o aproveitamento projetado após adicionar uma vitória em um mapa."""
    if scrims < 0 or vitorias < 0 or vitorias > scrims:
        raise ValueError("A quantidade de vitórias precisa estar entre zero e scrims.")
    atual = vitorias / scrims * 100 if scrims else 0.0
    projetado = (vitorias + 1) / (scrims + 1) * 100
    return {
        "aproveitamento_atual_pct": atual,
        "aproveitamento_projetado_pct": projetado,
        "variacao_pp": projetado - atual,
    }


def gerar_alertas(
    resumos: dict[str, pd.DataFrame],
    minimo_amostra: int,
    meta_aproveitamento_pct: float | None = None,
    minimo_sequencia_vitorias: int | None = None,
    mapas_disponiveis: tuple[str, ...] = (),
) -> pd.DataFrame:
    """Aplica A1–A4 usando metas configuradas e os resumos persistidos."""
    if minimo_amostra < 1:
        raise ValueError("minimo_amostra precisa ser maior que zero.")
    if meta_aproveitamento_pct is not None and not 0 <= meta_aproveitamento_pct <= 100:
        raise ValueError("A meta de aproveitamento precisa estar entre 0 e 100.")
    if minimo_sequencia_vitorias is not None and minimo_sequencia_vitorias < 1:
        raise ValueError("A sequência mínima de vitórias precisa ser positiva.")

    colunas = ["alerta", "decisao", "mapa", "adversario", "mensagem", "ids_origem"]
    alertas: list[dict] = []
    i01 = _tabela(resumos, "resumo_i01")
    if (
        meta_aproveitamento_pct is not None
        and {"mapa", "scrims", "vitorias", "ids_origem"}.issubset(i01.columns)
    ):
        for mapa, grupo in i01.groupby("mapa", sort=False):
            quantidade = pd.to_numeric(grupo["scrims"], errors="coerce").fillna(0).sum()
            vitorias = pd.to_numeric(grupo["vitorias"], errors="coerce").fillna(0).sum()
            if quantidade < minimo_amostra:
                continue
            aproveitamento = float(vitorias / quantidade * 100)
            if aproveitamento < meta_aproveitamento_pct:
                alertas.append(
                    {
                        "alerta": "A1",
                        "decisao": "D1",
                        "mapa": mapa,
                        "adversario": None,
                        "mensagem": (
                            f"{aproveitamento:.1f}% no mapa {mapa}, abaixo da meta "
                            f"de {meta_aproveitamento_pct:.1f}%."
                        ),
                        "ids_origem": _ids_agregados(grupo["ids_origem"]),
                    }
                )

    i10 = _tabela(resumos, "resumo_i10")
    scrims_mapa = {}
    if {"mapa", "scrims_mapa"}.issubset(i10.columns):
        scrims_mapa = dict(
            zip(i10["mapa"].astype(str), pd.to_numeric(i10["scrims_mapa"], errors="coerce").fillna(0))
        )
    mapas = dict.fromkeys(mapas_disponiveis, 0)
    mapas.update(scrims_mapa)
    for mapa, quantidade in mapas.items():
        if quantidade < minimo_amostra:
            ids = []
            if "mapa" in i10.columns:
                linhas = i10.loc[i10["mapa"].astype(str).eq(mapa)]
                if "ids_mapa" in linhas.columns:
                    ids = _ids_agregados(linhas["ids_mapa"])
            alertas.append(
                {
                    "alerta": "A2",
                    "decisao": "D1",
                    "mapa": mapa,
                    "adversario": None,
                    "mensagem": (
                        f"{quantidade:g} scrims em {mapa} nos últimos 30 dias; "
                        f"mínimo configurado: {minimo_amostra}."
                    ),
                    "ids_origem": ids,
                }
            )

    i08 = _tabela(resumos, "resumo_i08")
    if minimo_sequencia_vitorias is not None and {
        "adversario",
        "sequencia_vitorias",
    }.issubset(i08.columns):
        for _, linha in i08.iterrows():
            valor_sequencia = pd.to_numeric(
                linha["sequencia_vitorias"], errors="coerce"
            )
            sequencia = int(valor_sequencia) if pd.notna(valor_sequencia) else 0
            if sequencia >= minimo_sequencia_vitorias:
                alertas.append(
                    {
                        "alerta": "A3",
                        "decisao": "D2",
                        "mapa": None,
                        "adversario": linha["adversario"],
                        "mensagem": (
                            f"{linha['adversario']} venceu {sequencia} partidas oficiais "
                            "consecutivas recentes."
                        ),
                        "ids_origem": _ids_agregados(
                            pd.Series([linha.get("ids_origem", [])])
                        ),
                    }
                )

    i11 = _tabela(resumos, "resumo_i11")
    if {"adversario", "noticias_7_dias"}.issubset(i11.columns):
        for _, linha in i11.iterrows():
            valor_quantidade = pd.to_numeric(
                linha["noticias_7_dias"], errors="coerce"
            )
            quantidade = int(valor_quantidade) if pd.notna(valor_quantidade) else 0
            if quantidade > 0:
                alertas.append(
                    {
                        "alerta": "A4",
                        "decisao": "D2",
                        "mapa": None,
                        "adversario": linha["adversario"],
                        "mensagem": (
                            f"{quantidade} notícia(s) recente(s) mencionam "
                            f"{linha['adversario']}."
                        ),
                        "ids_origem": _ids_agregados(
                            pd.Series([linha.get("ids_origem", [])])
                        ),
                    }
                )
    return pd.DataFrame(alertas, columns=colunas)


def _ids_agregados(valores: pd.Series) -> list[str]:
    ids = []
    for valor in valores:
        ids.extend(_lista_ids(valor))
    return list(dict.fromkeys(ids))


def serializar_relatorio_json(
    relatorio: dict[str, pd.DataFrame],
) -> str:
    """Serializa as seções de um relatório como JSON UTF-8 legível."""
    registros = {
        secao: json.loads(tabela.to_json(orient="records", date_format="iso"))
        for secao, tabela in relatorio.items()
    }
    return json.dumps(registros, ensure_ascii=False, indent=2)


def serializar_relatorio_csv(
    relatorio: dict[str, pd.DataFrame],
) -> str:
    """Achata as seções de um relatório em CSV com a coluna `secao`."""
    linhas = []
    for secao, tabela in relatorio.items():
        if not tabela.empty:
            linhas.append(tabela.assign(secao=secao))
    if not linhas:
        return "secao\n"
    dados = pd.concat(linhas, ignore_index=True, sort=False)
    for coluna in dados.select_dtypes(include=["object", "string"]).columns:
        dados[coluna] = dados[coluna].map(
            lambda valor: (
                "'" + valor
                if isinstance(valor, str)
                and valor.lstrip().startswith(("=", "+", "-", "@"))
                else valor
            )
        )
    return dados.to_csv(index=False)
