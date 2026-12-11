"""Interface Streamlit para analisar equipes, partidas e scrims."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st

from src.transform import (
    CAMINHO_BANCO_PADRAO,
    atualizar_resumos_sqlite,
    obter_origens,
)

API_BASE_URL = os.getenv("VLRGGAPI_BASE_URL", "http://127.0.0.1:3001").rstrip("/")
TIMEOUT_SECONDS = 30
DIRETORIO_DADOS = Path(__file__).resolve().parents[1] / "data"
CAMINHO_SCRIMS = DIRETORIO_DADOS / "raw" / "scrims.csv"
CAMINHO_APELIDOS = DIRETORIO_DADOS / "raw" / "apelidos_equipes.csv"
TABELAS_RESUMO = (
    "resumo_i01",
    "resumo_i02",
    "resumo_i03",
    "resumo_i04",
    "resumo_i05",
    "resumo_i06",
    "resumo_i10",
)


def extrair_segmentos(resposta: object) -> list[dict]:
    """Valida o envelope V2 e devolve os registros da resposta."""
    if not isinstance(resposta, dict):
        raise ValueError("A API retornou uma resposta em formato inesperado.")
    if resposta.get("status") != "success":
        raise ValueError(str(resposta.get("message") or "A API informou uma falha."))

    dados = resposta.get("data")
    if not isinstance(dados, dict):
        raise ValueError("A resposta da API não contém o objeto 'data'.")
    segmentos = dados.get("segments")
    if not isinstance(segmentos, list):
        raise ValueError("A resposta da API não contém a lista 'segments'.")
    if any(not isinstance(segmento, dict) for segmento in segmentos):
        raise ValueError("A API retornou um registro de partida inválido.")
    return segmentos


def extrair_equipes_busca(resposta: object) -> list[dict]:
    """Valida e devolve as equipes do resultado categorizado de /v2/search."""
    if not isinstance(resposta, dict) or resposta.get("status") != "success":
        raise ValueError("A API não retornou uma busca válida.")
    dados = resposta.get("data")
    segmentos = dados.get("segments") if isinstance(dados, dict) else None
    resultados = segmentos.get("results") if isinstance(segmentos, dict) else None
    equipes = resultados.get("teams") if isinstance(resultados, dict) else None
    if not isinstance(equipes, list):
        raise ValueError("A busca da API não contém a lista de equipes.")
    if any(not isinstance(equipe, dict) for equipe in equipes):
        raise ValueError("A API retornou um resultado de equipe inválido.")
    return [equipe for equipe in equipes if str(equipe.get("id", "")).isdigit()]


@st.cache_data(ttl=300, show_spinner=False)
def requisitar_segmentos(
    base_url: str,
    rota: str,
    parametros: tuple[tuple[str, str], ...] = (),
) -> list[dict]:
    """Consulta uma rota da API e mantém a resposta em cache por cinco minutos."""
    resposta = requests.get(
        f"{base_url.rstrip('/')}/{rota.lstrip('/')}",
        params=dict(parametros),
        timeout=TIMEOUT_SECONDS,
    )
    resposta.raise_for_status()
    try:
        conteudo = resposta.json()
    except ValueError as erro:
        raise ValueError("A API retornou conteúdo que não é JSON válido.") from erro
    return extrair_segmentos(conteudo)


@st.cache_data(ttl=300, show_spinner=False)
def requisitar_dados(base_url: str, rota: str, parametros: tuple[tuple[str, str], ...] = ()) -> dict:
    """Consulta endpoints V2 cujo payload não usa necessariamente segments."""
    resposta = requests.get(
        f"{base_url.rstrip('/')}/{rota.lstrip('/')}",
        params=dict(parametros),
        timeout=TIMEOUT_SECONDS,
    )
    resposta.raise_for_status()
    try:
        conteudo = resposta.json()
    except ValueError as erro:
        raise ValueError("A API retornou conteúdo que não é JSON válido.") from erro
    if not isinstance(conteudo, dict) or conteudo.get("status") != "success":
        raise ValueError(str(conteudo.get("message") if isinstance(conteudo, dict) else "Resposta inválida da API"))
    dados = conteudo.get("data")
    if not isinstance(dados, dict):
        raise ValueError("A API não retornou o objeto data esperado.")
    return dados


@st.cache_data(ttl=900, show_spinner=False)
def carregar_agentes_valorant() -> list[dict]:
    """Obtém retratos oficiais dos agentes para o seletor visual."""
    resposta = requests.get(
        "https://valorant-api.com/v1/agents",
        params={"isPlayableCharacter": "true", "language": "pt-BR"},
        timeout=15,
    )
    resposta.raise_for_status()
    conteudo = resposta.json()
    if not isinstance(conteudo, dict) or not isinstance(conteudo.get("data"), list):
        raise ValueError("A API de agentes retornou uma resposta inválida.")
    dados = conteudo["data"]
    return [
        {"nome": item.get("displayName"), "imagem": item.get("displayIcon")}
        for item in dados
        if isinstance(item, dict) and item.get("displayName") and item.get("displayIcon")
    ]


@st.cache_data(ttl=900, show_spinner=False)
def buscar_id_jogador(base_url: str, nome: str) -> str | None:
    dados = requisitar_dados(base_url, "/v2/search", (("q", nome),))
    segmentos = dados.get("segments", {})
    resultados = segmentos.get("results", {}) if isinstance(segmentos, dict) else {}
    jogadores = resultados.get("players", []) if isinstance(resultados, dict) else []
    for jogador in jogadores if isinstance(jogadores, list) else []:
        if not isinstance(jogador, dict):
            continue
        nome_api = str(jogador.get("name") or jogador.get("player") or jogador.get("alias") or "").casefold()
        if nome_api == nome.casefold():
            identificador = jogador.get("id") or jogador.get("player_id")
            if identificador:
                return str(identificador)
    return None


@st.cache_data(ttl=900, show_spinner=False)
def carregar_agentes_jogador(base_url: str, player_id: str) -> list[dict]:
    dados = requisitar_dados(base_url, "/v2/player", (("id", player_id), ("timespan", "all")))
    candidatos = dados.get("agent_stats")
    if candidatos is None and isinstance(dados.get("segments"), list):
        candidatos = dados["segments"][0].get("agent_stats") if dados["segments"] else []
    if candidatos is None and isinstance(dados.get("info"), dict):
        candidatos = dados["info"].get("agent_stats")
    return candidatos if isinstance(candidatos, list) else []


@st.cache_data(ttl=300, show_spinner=False)
def buscar_equipes(base_url: str, nome: str) -> list[dict]:
    """Pesquisa equipes pelo nome na rota de busca da vlrggapi."""
    resposta = requests.get(
        f"{base_url.rstrip('/')}/v2/search",
        params={"q": nome.strip()},
        timeout=TIMEOUT_SECONDS,
    )
    resposta.raise_for_status()
    try:
        conteudo = resposta.json()
    except ValueError as erro:
        raise ValueError("A API retornou conteúdo que não é JSON válido.") from erro
    return extrair_equipes_busca(conteudo)


def formatar_data(valor: object) -> str:
    """Formata as datas ISO recebidas da API sem inventar valores ausentes."""
    if not valor:
        return "Data não disponível"
    texto = str(valor).strip()
    for formato in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto, formato).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return texto


def obter_nome_equipe(equipe: object) -> str:
    if isinstance(equipe, dict):
        return str(equipe.get("name") or equipe.get("tag") or "Equipe")
    return str(equipe or "Equipe")


def formatar_identidade_equipe(equipe: dict) -> str:
    nome = obter_nome_equipe(equipe)
    tag = str(equipe.get("tag") or "").strip()
    if not tag or tag.casefold() == nome.casefold():
        return nome
    return f"{nome} · {tag}"


def obter_placar_mapa(mapa: dict) -> str:
    placar = mapa.get("score")
    if not isinstance(placar, dict):
        return "Placar indisponível"
    equipe1 = placar.get("team1")
    equipe2 = placar.get("team2")
    if equipe1 is None or equipe2 is None:
        return "Placar indisponível"
    return f"{equipe1} – {equipe2}"


def link_http_valido(valor: object) -> str | None:
    if not isinstance(valor, str):
        return None
    endereco = valor.strip()
    if urlparse(endereco).scheme not in {"http", "https"}:
        return None
    return endereco


def preparar_estatisticas_mapa(segmentos: list[dict]) -> pd.DataFrame:
    """Valida e seleciona os campos de estatísticas por mapa retornados pela API."""
    colunas_api = (
        "map",
        "games",
        "wins",
        "losses",
        "win_pct",
        "atk_rwin_pct",
        "def_rwin_pct",
    )
    colunas_tela = {
        "map": "Mapa",
        "games": "Jogos",
        "wins": "Vitórias",
        "losses": "Derrotas",
        "win_pct": "Aproveitamento",
        "atk_rwin_pct": "Rounds vencidos no ataque",
        "def_rwin_pct": "Rounds vencidos na defesa",
    }
    if not segmentos:
        return pd.DataFrame(columns=list(colunas_tela.values()))
    dados = pd.DataFrame(segmentos)
    faltantes = [coluna for coluna in colunas_api if coluna not in dados.columns]
    if faltantes:
        raise ValueError(
            "A API não retornou os campos de estatísticas esperados: "
            + ", ".join(faltantes)
        )
    return dados.loc[:, list(colunas_api)].rename(columns=colunas_tela)


def preparar_tabela_elenco(elenco: object) -> pd.DataFrame:
    """Prepara os campos reais do elenco para exibição na visão geral."""
    colunas = ["Jogador", "Nome real", "Função", "País"]
    if not isinstance(elenco, list):
        raise ValueError("O perfil da equipe não contém uma lista de elenco válida.")
    if any(not isinstance(membro, dict) for membro in elenco):
        raise ValueError("O perfil da equipe contém um integrante inválido.")
    return pd.DataFrame(
        [
            {
                "Jogador": membro.get("alias") or "Nome não informado",
                "Nome real": membro.get("real_name") or "",
                "Função": membro.get("role") or "Função não informada",
                "País": membro.get("country") or "País não informado",
            }
            for membro in elenco
        ],
        columns=colunas,
    )


def extrair_ids_origem(valor: object) -> list[str]:
    """Lê a lista de IDs de origem armazenada em JSON no SQLite."""
    if isinstance(valor, (list, tuple)):
        return [str(item) for item in valor]
    if not isinstance(valor, str) or not valor.strip():
        return []
    try:
        ids = json.loads(valor)
    except json.JSONDecodeError as erro:
        raise ValueError("A lista de IDs de origem no SQLite não é JSON válido.") from erro
    if not isinstance(ids, list):
        raise ValueError("A lista de IDs de origem no SQLite tem formato inválido.")
    return [str(item) for item in ids]


def carregar_resumos_sqlite(
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> dict[str, pd.DataFrame]:
    """Lê os resumos já calculados, sem recalcular indicadores a cada acesso."""
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return {}
    with sqlite3.connect(caminho) as conexao:
        nomes_tabelas = set(
            pd.read_sql_query(
                "SELECT name FROM sqlite_master WHERE type = 'table'",
                conexao,
            )["name"]
        )
        return {
            tabela: pd.read_sql_query(f'SELECT * FROM "{tabela}"', conexao)
            for tabela in TABELAS_RESUMO
            if tabela in nomes_tabelas
        }


def _carregar_equipe(team_id: str) -> dict:
    segmentos = requisitar_segmentos(API_BASE_URL, f"/v2/team/{team_id}")
    if not segmentos:
        raise ValueError("A API não encontrou dados para essa equipe.")
    return segmentos[0]


def _carregar_partidas(team_id: str, status: str, pagina: int) -> list[dict]:
    partidas: list[dict] = []
    if status in {"Concluídas", "Todas"}:
        partidas.extend(
            requisitar_segmentos(
                API_BASE_URL,
                f"/v2/team/{team_id}/matches",
                (("page", str(pagina)),),
            )
        )
    if status in {"Próximas", "Todas"}:
        partidas.extend(
            requisitar_segmentos(
                API_BASE_URL,
                f"/v2/team/{team_id}/schedule",
            )
        )
    return partidas


def _renderizar_mapas(team_id: str, partida: dict) -> None:
    match_id = str(partida.get("match_id") or "").strip()
    if not match_id:
        st.info("Esta partida não tem identificador para consultar os mapas.")
        return

    try:
        detalhes = requisitar_segmentos(
            API_BASE_URL,
            f"/v2/match/{match_id}/details",
            (("light", "true"), ("include", "maps,teams")),
        )
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar os mapas: {erro}")
        return

    if not detalhes:
        st.info("A API não retornou detalhes para esta partida.")
        return

    detalhe = detalhes[0]
    mapas = detalhe.get("maps")
    if isinstance(mapas, list) and mapas:
        st.caption("Placar por mapa")
        for mapa in mapas:
            if not isinstance(mapa, dict):
                continue
            nome_mapa = escape(str(mapa.get("map_name") or "Mapa"))
            st.markdown(f"**{nome_mapa}** · {obter_placar_mapa(mapa)}")
    else:
        st.info("A API não disponibilizou mapas para esta partida.")

    vods = detalhe.get("vods")
    links_vod = []
    if isinstance(vods, list):
        for vod in vods:
            if isinstance(vod, dict):
                endereco = link_http_valido(vod.get("url"))
                nome = str(vod.get("name") or "Assistir VOD")
                if endereco:
                    links_vod.append((nome, endereco))
    if links_vod:
        for nome, endereco in links_vod:
            st.link_button(nome, endereco)
    else:
        st.caption("VOD indisponível")


def _renderizar_partida(partida: dict, indice: int, team_id: str) -> None:
    proxima = not bool(partida.get("result"))
    equipe1 = obter_nome_equipe(partida.get("team1"))
    equipe2 = obter_nome_equipe(partida.get("team2"))
    resultado = str(partida.get("result") or "").lower()
    rotulo = (
        "EM BREVE"
        if proxima
        else "VITÓRIA"
        if resultado == "win"
        else "DERROTA"
        if resultado == "loss"
        else "CONCLUÍDA"
    )
    cor_resultado = (
        "#e5aa38"
        if proxima
        else "#29d391"
        if resultado == "win"
        else "#ff5d63"
        if resultado == "loss"
        else "#9aa7b5"
    )
    evento = escape(str(partida.get("event") or "Campeonato não informado"))
    etapa = escape(str(partida.get("event_stage") or "").strip())
    data = formatar_data(partida.get("date"))
    hora = str(partida.get("time") or partida.get("eta") or "")
    placar = str(partida.get("score") or "– : –")
    match_id = str(partida.get("match_id") or f"sem-id-{indice}")

    with st.container(border=True):
        topo, data_coluna = st.columns([4, 1])
        topo.markdown(f"**Campeonato: {evento}**")
        if etapa:
            topo.caption(f"Etapa: {etapa}")
        data_coluna.markdown(
            f"<div style='text-align:right'>{escape(data)}<br>"
            f"<span style='color:#9aa7b5'>{escape(hora)}</span></div>",
            unsafe_allow_html=True,
        )
        st.divider()
        esquerda, centro, direita = st.columns([2, 1, 2])
        esquerda.markdown(f"**{escape(equipe1)}**")
        centro.markdown(
            f"<div style='text-align:center;font-size:1.35rem;font-weight:700'>"
            f"{escape(placar)}<br>"
            f"<span style='font-size:.72rem;color:{cor_resultado}'>{rotulo}</span>"
            "</div>",
            unsafe_allow_html=True,
        )
        direita.markdown(
            f"<div style='text-align:right;color:#9aa7b5;font-size:.72rem'>"
            "ADVERSÁRIO</div>"
            f"<div style='text-align:right'><strong>{escape(equipe2)}</strong></div>",
            unsafe_allow_html=True,
        )

        url_partida = link_http_valido(partida.get("url"))
        if url_partida is None:
            url_partida = link_http_valido(partida.get("match_page"))
        botoes = st.columns([1, 1, 3])
        if url_partida:
            botoes[0].link_button("Página da partida", url_partida)
        if not proxima:
            if botoes[1].button("Mapas e VOD", key=f"mapas-{match_id}"):
                st.session_state["partida_detalhes"] = match_id

        if st.session_state.get("partida_detalhes") == match_id:
            _renderizar_mapas(team_id, partida)


def _renderizar_origens(
    titulo: str,
    resumo: pd.DataFrame,
    scrims: pd.DataFrame | None,
    coluna_ids: str = "ids_origem",
) -> None:
    if scrims is None or scrims.empty or coluna_ids not in resumo.columns:
        return
    escolhas: dict[str, list[str]] = {}
    for indice, linha in resumo.iterrows():
        ids = extrair_ids_origem(linha[coluna_ids])
        if not ids:
            continue
        dimensoes = [
            f"{coluna}: {linha[coluna]}"
            for coluna in ("mapa", "agente", "lado_inicial", "adversario")
            if coluna in linha.index
            and pd.notna(linha[coluna])
            and str(linha[coluna]).strip()
        ]
        rotulo = " · ".join(dimensoes) or f"Grupo {indice + 1}"
        if rotulo in escolhas:
            rotulo = f"{rotulo} ({indice + 1})"
        escolhas[rotulo] = ids
    if not escolhas:
        return
    selecionado = st.selectbox(
        f"Ver scrims de origem — {titulo}",
        options=list(escolhas),
        key=f"origens-{titulo}",
    )
    st.dataframe(
        obter_origens(scrims, escolhas[selecionado]),
        use_container_width=True,
        hide_index=True,
    )


def _renderizar_tabela_resumo(
    titulo: str,
    resumo: pd.DataFrame,
    scrims: pd.DataFrame | None,
    coluna_ids: str = "ids_origem",
) -> None:
    with st.expander(titulo):
        if resumo.empty:
            st.info("Sem registros para este indicador no período.")
            return
        colunas_ids = [coluna for coluna in resumo if coluna.startswith("ids_")]
        tabela = resumo.drop(columns=colunas_ids).rename(
            columns={
                "mapa": "Mapa",
                "lado_inicial": "Lado inicial",
                "adversario": "Adversário",
                "agente": "Agente",
                "periodo_inicio": "Início do período",
                "periodo_fim": "Fim do período",
                "scrims": "Scrims",
                "vitorias": "Vitórias",
                "aproveitamento_pct": "Aproveitamento (%)",
                "saldo_medio_rounds": "Saldo médio de rounds",
                "lado": "Lado",
                "rounds_vencidos": "Rounds vencidos",
                "rounds_perdidos": "Rounds perdidos",
                "rounds_jogados": "Rounds jogados",
                "aproveitamento_rounds_pct": "Aproveitamento de rounds (%)",
                "scrims_mapa": "Scrims no mapa",
                "scrims_total": "Scrims totais",
                "cobertura_pct": "Cobertura (%)",
                "status_amostra": "Status da amostra",
            }
        )
        st.dataframe(tabela, use_container_width=True, hide_index=True)
        _renderizar_origens(titulo, resumo, scrims, coluna_ids)


def _renderizar_painel_oficial(team_id: str, equipe: dict) -> None:
    """Painel inicial calculado apenas com estatísticas e elenco oficiais do VLR.gg."""
    st.subheader("Desempenho oficial por mapa")
    st.caption("Indicadores baseados nos dados oficiais disponíveis no VLR.gg; scrims não entram nestes gráficos.")
    try:
        segmentos = requisitar_segmentos(API_BASE_URL, f"/v2/team/{team_id}/stats")
        estatisticas = preparar_estatisticas_mapa(segmentos)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar os indicadores oficiais: {erro}")
        estatisticas = pd.DataFrame()

    if estatisticas.empty:
        st.info("Ainda não há estatísticas oficiais por mapa disponíveis para esta equipe.")
    else:
        lado = st.selectbox(
            "Filtrar lado",
            ["Geral (vitórias em mapas)", "Atacante", "Defensor"],
            key=f"filtro-lado-oficial-{team_id}",
        )
        coluna = {
            "Geral (vitórias em mapas)": "Aproveitamento",
            "Atacante": "Rounds vencidos no ataque",
            "Defensor": "Rounds vencidos na defesa",
        }[lado]
        grafico = estatisticas[["Mapa", coluna]].copy()
        grafico[coluna] = pd.to_numeric(
            grafico[coluna].astype(str).str.replace("%", "", regex=False),
            errors="coerce",
        )
        grafico = grafico.dropna().sort_values(coluna, ascending=False)
        if grafico.empty:
            st.info(f"A API não retornou dados suficientes para o filtro {lado.lower()}.")
        else:
            esquerda, direita = st.columns([3, 1])
            with esquerda:
                st.markdown(f"**Melhores mapas — {lado}**")
                st.bar_chart(grafico.set_index("Mapa"), y=coluna, height=320)
            with direita:
                st.markdown("**Ranking de mapas**")
                ranking = grafico.rename(columns={coluna: "Aproveitamento (%)"})
                st.dataframe(ranking, hide_index=True, use_container_width=True)
        total_jogos = pd.to_numeric(estatisticas["Jogos"], errors="coerce").fillna(0).sum()
        total_vitorias = pd.to_numeric(estatisticas["Vitórias"], errors="coerce").fillna(0).sum()
        total_derrotas = pd.to_numeric(estatisticas["Derrotas"], errors="coerce").fillna(0).sum()
        taxa = total_vitorias / total_jogos * 100 if total_jogos else 0
        m = st.columns(4)
        m[0].metric("Mapas no histórico", len(estatisticas))
        m[1].metric("Jogos em mapas", int(total_jogos))
        m[2].metric("Vitórias / derrotas", f"{int(total_vitorias)} / {int(total_derrotas)}")
        m[3].metric("Aproveitamento", f"{taxa:.1f}%")

    st.divider()
    st.subheader("Aproveitamento de agentes por jogador")
    st.caption("Estatísticas de agentes do perfil oficial de cada jogador no VLR.gg. O período depende do histórico que a API disponibiliza.")
    elenco = equipe.get("roster", [])
    if not isinstance(elenco, list) or not elenco:
        st.info("A API não retornou o elenco para calcular o desempenho individual.")
        return

    opcoes = []
    for membro in elenco:
        if not isinstance(membro, dict):
            continue
        alias = str(membro.get("alias") or "").strip()
        if alias:
            opcoes.append(alias)
    if not opcoes:
        st.info("Não há nomes de jogadores disponíveis no elenco.")
        return
    jogador_escolhido = st.selectbox("Jogador", opcoes, key=f"jogador-agentes-{team_id}")
    membro = next((m for m in elenco if isinstance(m, dict) and str(m.get("alias") or "").strip() == jogador_escolhido), {})
    player_id = membro.get("id") or membro.get("player_id")
    try:
        if not player_id:
            player_id = buscar_id_jogador(API_BASE_URL, jogador_escolhido)
        if not player_id:
            st.info("Não foi possível localizar o ID deste jogador na busca oficial da API.")
            return
        agentes = carregar_agentes_jogador(API_BASE_URL, str(player_id))
    except (requests.RequestException, ValueError) as erro:
        st.warning(f"Não foi possível consultar os agentes deste jogador: {erro}")
        return
    if not agentes:
        st.info("A API não disponibilizou estatísticas por agente para este jogador.")
        return
    tabela = []
    for item in agentes:
        if not isinstance(item, dict):
            continue
        tabela.append({
            "Agente": item.get("agent", "—"),
            "Partidas/uso": item.get("usage_count", "—"),
            "Uso (%)": item.get("usage_pct", "—"),
            "Rating": item.get("rating", "—"),
            "ACS": item.get("acs", "—"),
            "K/D": item.get("kd", "—"),
            "KAST": item.get("kast", "—"),
        })
    if tabela:
        dados_agentes = pd.DataFrame(tabela)
        st.bar_chart(
            dados_agentes.assign(
                **{"Uso numérico (%)": pd.to_numeric(
                    dados_agentes["Uso (%)"].astype(str).str.replace("%", "", regex=False),
                    errors="coerce",
                )}
            ).dropna(subset=["Uso numérico (%)"]).set_index("Agente"),
            y="Uso numérico (%)",
            height=280,
        )
        st.dataframe(dados_agentes, hide_index=True, use_container_width=True)


def _renderizar_visao_geral(team_id: str, equipe: dict) -> None:
    st.header("Visão geral")
    _renderizar_painel_oficial(team_id, equipe)
    st.divider()
    st.subheader("Resumo da equipe")
    rating = equipe.get("rating")
    rating = rating if isinstance(rating, dict) else {}
    posicao = str(rating.get("rank") or "").strip()
    rating_vlr = str(rating.get("rating") or "").strip()
    registro = str(rating.get("streak") or "").strip()
    premiacoes = str(equipe.get("total_winnings") or "").strip()

    metricas = st.columns(4)
    metricas[0].metric("Posição no VLR.gg", f"#{posicao}" if posicao else "—")
    metricas[1].metric("Rating VLR", rating_vlr or "—")
    metricas[2].metric("Registro V / D", registro or "—")
    metricas[3].metric("Premiações", premiacoes or "—")

    elenco_coluna, eventos_coluna = st.columns(2)
    with elenco_coluna:
        st.subheader("Elenco e comissão")
        try:
            elenco = preparar_tabela_elenco(equipe.get("roster", []))
        except ValueError as erro:
            st.error(str(erro))
        else:
            if elenco.empty:
                st.info("A API não retornou integrantes para esta equipe.")
            else:
                st.dataframe(elenco, use_container_width=True, hide_index=True)

    with eventos_coluna:
        st.subheader("Resultados em eventos")
        eventos = equipe.get("event_placements")
        if not isinstance(eventos, list):
            st.error("O perfil da equipe retornou resultados de eventos inválidos.")
        elif not eventos:
            st.info("A API não retornou resultados em eventos.")
        else:
            for indice, evento in enumerate(eventos[:5]):
                if not isinstance(evento, dict):
                    st.error("A API retornou um resultado de evento inválido.")
                    continue
                with st.container(border=True):
                    titulo = escape(str(evento.get("event") or "Evento"))
                    st.markdown(f"**{titulo}**")
                    serie = str(evento.get("series") or "").strip()
                    colocacao = str(evento.get("placement") or "").strip()
                    detalhes = [serie] if serie else []
                    if colocacao and colocacao.casefold() not in serie.casefold():
                        detalhes.append(colocacao)
                    detalhes.extend(
                        str(evento[campo]).strip()
                        for campo in ("date", "prize")
                        if evento.get(campo)
                    )
                    if detalhes:
                        st.caption(" · ".join(escape(valor) for valor in detalhes))
                    url = link_http_valido(evento.get("url"))
                    if url:
                        st.link_button(
                            "Abrir evento",
                            url,
                            key=f"evento-{indice}-{team_id}",
                        )

    st.subheader("Partidas recentes")
    try:
        partidas = _carregar_partidas(team_id, "Concluídas", 1)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar as partidas recentes: {erro}")
        return
    if not partidas:
        st.info("A API não encontrou partidas recentes para esta equipe.")
        return
    for indice, partida in enumerate(partidas[:3]):
        _renderizar_partida(partida, indice, team_id)


def _selecionar_agentes_com_imagens(rotulo: str, agentes_catalogo: list[dict], chave: str) -> list[str]:
    st.markdown(f"**{rotulo}**")
    selecionados = []
    if not agentes_catalogo:
        st.warning("Não foi possível carregar as imagens dos agentes. Use o campo de texto abaixo.")
        texto = st.text_input(f"{rotulo} (separados por ;)", key=f"{chave}-fallback")
        return [nome.strip() for nome in texto.split(";") if nome.strip()]
    colunas = st.columns(6)
    for indice, agente in enumerate(agentes_catalogo):
        coluna = colunas[indice % 6]
        with coluna:
            st.image(agente["imagem"], width=76)
            if st.checkbox(
                agente["nome"],
                key=f"{chave}-{agente['nome']}",
                help=f"Selecionar {agente['nome']}",
            ):
                selecionados.append(agente["nome"])
    st.caption(f"{len(selecionados)} agente(s) selecionado(s).")
    return selecionados


def _registrar_scrim_no_csv(registro: dict) -> pd.DataFrame:
    """Acrescenta uma scrim ao CSV, preservando os registros existentes."""
    CAMINHO_SCRIMS.parent.mkdir(parents=True, exist_ok=True)
    colunas = (
        "id_scrim", "data_hora", "adversario", "mapa", "placar_nosso",
        "placar_adv", "lado_inicial", "agentes", "agentes_adversarios",
        "rounds_ataque_nosso", "rounds_defesa_nosso",
        "rounds_ataque_adv", "rounds_defesa_adv",
    )
    novo = pd.DataFrame([{coluna: registro.get(coluna, "") for coluna in colunas}], columns=colunas)
    if CAMINHO_SCRIMS.exists():
        existente = pd.read_csv(CAMINHO_SCRIMS)
        if not existente.empty and existente["id_scrim"].astype(str).eq(str(registro["id_scrim"])).any():
            raise ValueError("Já existe uma scrim com esse ID. Informe outro identificador.")
        novo = pd.concat([existente, novo], ignore_index=True)
    novo.to_csv(CAMINHO_SCRIMS, index=False, encoding="utf-8")
    return novo


def _renderizar_estatisticas(team_id: str) -> None:
    st.header("Estatísticas")
    st.subheader("Estatísticas oficiais por mapa · VLR.gg")
    st.caption("Dados acumulados no histórico disponível da equipe.")
    try:
        segmentos = requisitar_segmentos(
            API_BASE_URL,
            f"/v2/team/{team_id}/stats",
        )
        estatisticas = preparar_estatisticas_mapa(segmentos)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar as estatísticas do VLR.gg: {erro}")
        estatisticas = pd.DataFrame()

    if estatisticas.empty:
        st.info("A API não encontrou estatísticas por mapa para esta equipe.")
    else:
        jogos = pd.to_numeric(estatisticas["Jogos"], errors="coerce").fillna(0)
        vitorias = pd.to_numeric(estatisticas["Vitórias"], errors="coerce").fillna(0)
        derrotas = pd.to_numeric(estatisticas["Derrotas"], errors="coerce").fillna(0)
        total_jogos = int(jogos.sum())
        total_vitorias = int(vitorias.sum())
        total_derrotas = int(derrotas.sum())
        aproveitamento = (
            total_vitorias / total_jogos * 100 if total_jogos else 0
        )
        colunas = st.columns(4)
        colunas[0].metric("Mapas", len(estatisticas))
        colunas[1].metric("Jogos", total_jogos)
        colunas[2].metric("Vitórias / derrotas", f"{total_vitorias} / {total_derrotas}")
        colunas[3].metric("Aproveitamento", f"{aproveitamento:.1f}%")
        st.dataframe(estatisticas, use_container_width=True, hide_index=True)

def _renderizar_scrims() -> None:
    st.header("Scrims")
    st.caption("Cadastre treinos e consulte os indicadores sem precisar selecionar uma equipe.")
    st.subheader("Cadastrar scrim")
    st.caption(
        "Registre aqui o resultado do treino por mapa. O SIGE salva os dados em "
        "data/raw/scrims.csv e atualiza os indicadores locais."
    )
    mapas_disponiveis = ["Ascent", "Bind", "Breeze", "Fracture", "Haven", "Icebox", "Lotus", "Pearl", "Split", "Sunset", "Abyss"]
    try:
        catalogo_agentes = carregar_agentes_valorant()
    except (requests.RequestException, ValueError, KeyError) as erro:
        catalogo_agentes = []
        st.warning(f"Catálogo visual de agentes indisponível: {erro}")
    with st.form("form-cadastro-scrim", clear_on_submit=True):
        st.markdown("**Dados da partida**")
        c1, c2, c3 = st.columns(3)
        with c1:
            data_scrim = st.date_input("Data da scrim", value=datetime.now().date())
            adversario = st.text_input("Equipe adversária")
        with c2:
            hora_scrim = st.time_input("Horário", value=datetime.now().time().replace(second=0, microsecond=0))
            mapa_scrim = st.selectbox("Mapa", mapas_disponiveis)
        with c3:
            placar_nosso = st.number_input("Placar da sua equipe", min_value=0, max_value=30, value=13, step=1)
            placar_adv = st.number_input("Placar adversário", min_value=0, max_value=30, value=8, step=1)
        lado_inicial = st.selectbox("Lado inicial da sua equipe", ["Ataque", "Defesa"])
        st.markdown("### Composição de agentes")
        agentes_aliados = _selecionar_agentes_com_imagens(
            "Agentes aliados", catalogo_agentes, "scrim-agentes-aliados"
        )
        agentes_inimigos = _selecionar_agentes_com_imagens(
            "Agentes adversários", catalogo_agentes, "scrim-agentes-inimigos"
        )
        st.markdown("**Rounds vencidos por equipe e lado**")
        r1, r2, r3, r4 = st.columns(4)
        rounds_ataque_nosso = r1.number_input("Nosso ataque", min_value=0, max_value=30, value=7, step=1)
        rounds_defesa_nosso = r2.number_input("Nossa defesa", min_value=0, max_value=30, value=6, step=1)
        rounds_ataque_adv = r3.number_input("Ataque adversário", min_value=0, max_value=30, value=4, step=1)
        rounds_defesa_adv = r4.number_input("Defesa adversária", min_value=0, max_value=30, value=4, step=1)
        enviar_scrim = st.form_submit_button("Salvar scrim e atualizar indicadores", type="primary", use_container_width=True)
    if enviar_scrim:
        if not adversario.strip():
            st.error("Informe o nome da equipe adversária.")
        elif placar_nosso == placar_adv:
            st.error("O placar final não pode terminar empatado.")
        elif rounds_ataque_nosso + rounds_defesa_nosso != placar_nosso or rounds_ataque_adv + rounds_defesa_adv != placar_adv:
            st.error("A soma dos rounds de ataque e defesa precisa corresponder ao placar final de cada equipe.")
        else:
            registro = {
                "id_scrim": f"SCRIM-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}",
                "data_hora": datetime.combine(data_scrim, hora_scrim).isoformat(sep=" ", timespec="minutes"),
                "adversario": adversario.strip(), "mapa": mapa_scrim,
                "placar_nosso": int(placar_nosso), "placar_adv": int(placar_adv),
                "lado_inicial": lado_inicial,
                "agentes": ";".join(agentes_aliados),
                "agentes_adversarios": ";".join(agentes_inimigos),
                "rounds_ataque_nosso": int(rounds_ataque_nosso),
                "rounds_defesa_nosso": int(rounds_defesa_nosso),
                "rounds_ataque_adv": int(rounds_ataque_adv),
                "rounds_defesa_adv": int(rounds_defesa_adv),
            }
            try:
                scrims_salvas = _registrar_scrim_no_csv(registro)
                apelidos_salvos = pd.read_csv(CAMINHO_APELIDOS) if CAMINHO_APELIDOS.is_file() else None
                atualizar_resumos_sqlite(scrims_salvas, apelidos_salvos)
            except (OSError, UnicodeDecodeError, pd.errors.ParserError, sqlite3.Error, ValueError) as erro:
                st.error(f"Não foi possível salvar a scrim: {erro}")
            else:
                st.success("Scrim salva no CSV e indicadores atualizados.")
                st.rerun()

    st.divider()
    st.subheader("Desempenho em scrims")
    st.caption("Últimos 30 dias · amostra suficiente a partir de 5 scrims.")

    scrims: pd.DataFrame | None = None
    apelidos: pd.DataFrame | None = None
    if CAMINHO_SCRIMS.is_file():
        try:
            scrims = pd.read_csv(CAMINHO_SCRIMS)
            if CAMINHO_APELIDOS.is_file():
                apelidos = pd.read_csv(CAMINHO_APELIDOS)
        except (
            OSError,
            UnicodeDecodeError,
            pd.errors.EmptyDataError,
            pd.errors.ParserError,
        ) as erro:
            st.error(f"Não foi possível ler os CSVs de scrims: {erro}")
    else:
        st.info(
            "Arquivo data/raw/scrims.csv não encontrado. "
            "Crie-o a partir do modelo CSV e preencha os scrims."
        )

    if scrims is not None and scrims.empty:
        st.info("O CSV de scrims ainda não tem registros.")
    botao_desabilitado = scrims is None or scrims.empty
    if st.button(
        "Atualizar indicadores de scrims",
        disabled=botao_desabilitado,
        key="atualizar-indicadores-scrims",
    ):
        try:
            atualizar_resumos_sqlite(scrims, apelidos)
        except (OSError, sqlite3.Error, ValueError) as erro:
            st.error(f"Não foi possível atualizar os indicadores de scrims: {erro}")
        else:
            st.success("Indicadores de scrims atualizados.")
            st.rerun()

    try:
        resumos = carregar_resumos_sqlite()
    except sqlite3.Error as erro:
        st.error(f"Não foi possível ler os resumos de scrims: {erro}")
        return
    if not resumos:
        st.info(
            "Preencha os CSVs e atualize os indicadores para gerar os resumos locais."
        )
        return

    sequencia = resumos.get("resumo_i05", pd.DataFrame())
    with st.expander("Sequência recente"):
        if sequencia.empty:
            st.info("Ainda não há sequência calculada.")
        else:
            linha = sequencia.iloc[0]
            valor = int(linha["sequencia_atual"])
            descricao = (
                f"{abs(valor)} vitórias"
                if valor > 0
                else f"{abs(valor)} derrotas"
                if valor < 0
                else "Sem sequência"
            )
            st.metric("Sequência", descricao)
            st.caption(
                f"Amostra: {linha['scrims_periodo']} scrims · "
                f"{linha['status_amostra']}"
            )
            _renderizar_origens("sequência recente", sequencia, scrims)

    variacao = resumos.get("resumo_i06", pd.DataFrame())
    with st.expander("Variação de aproveitamento"):
        if variacao.empty:
            st.info("Ainda não há variação calculada.")
        else:
            linha = variacao.iloc[0]
            valor = linha["variacao_pp"]
            percentual = "Sem dados" if pd.isna(valor) else f"{valor:+.1f} p.p."
            colunas = st.columns(3)
            colunas[0].metric("Variação", percentual)
            colunas[1].metric(
                "Período atual",
                f"{linha['aproveitamento_atual_pct']:.1f}%"
                if pd.notna(linha["aproveitamento_atual_pct"])
                else "Sem dados",
            )
            colunas[2].metric(
                "Período anterior",
                f"{linha['aproveitamento_anterior_pct']:.1f}%"
                if pd.notna(linha["aproveitamento_anterior_pct"])
                else "Sem dados",
            )
            st.caption(
                f"Amostra: {linha['status_amostra']} · "
                f"{linha['scrims_atual']} scrims atuais e "
                f"{linha['scrims_anterior']} anteriores"
            )
            _renderizar_origens("variação de aproveitamento", variacao, scrims)

    for tabela, titulo, coluna_ids in (
        ("resumo_i01", "Aproveitamento por mapa", "ids_origem"),
        ("resumo_i02", "Saldo médio de rounds por mapa", "ids_origem"),
        ("resumo_i03", "Aproveitamento de rounds por lado", "ids_origem"),
        ("resumo_i04", "Aproveitamento por agente", "ids_origem"),
        ("resumo_i10", "Cobertura de treino por mapa", "ids_mapa"),
    ):
        _renderizar_tabela_resumo(
            titulo,
            resumos.get(tabela, pd.DataFrame()),
            scrims,
            coluna_ids,
        )


def main() -> None:
    st.set_page_config(
        page_title="SIGE · Análise de equipe",
        page_icon="🎯",
        layout="wide",
    )
    st.markdown(
        """
        <style>
        .stApp { background: #101419; color: #e8edf2; }
        .block-container { max-width: 1040px; padding-top: 2rem; }
        [data-testid="stVerticalBlockBorderWrapper"] {
            background: #1a2028; border-color: #2a3440;
        }
        div[data-testid="stRadio"] label { color: #aab5c2; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.title("SIGE · Análise de equipe")
    st.caption("Dados consultados na API vlrggapi a partir do VLR.gg.")
    secao = st.radio(
        "Seção do SIGE",
        [
            "Visão geral",
            "Estatísticas",
            "Partidas",
            "Scrims",
            "Notícias",
            "Transferências",
        ],
        horizontal=True,
        label_visibility="collapsed",
        key="secao-equipe",
    )

    if secao == "Scrims":
        _renderizar_scrims()
        return

    with st.sidebar:
        st.header("Equipe")
        nome_equipe = st.text_input(
            "Nome da equipe no VLR.gg",
            placeholder="Ex.: LOUD",
        ).strip()
        if st.button("Buscar equipes", disabled=len(nome_equipe) < 2):
            st.session_state["equipes_encontradas"] = []
            st.session_state["busca_equipes_realizada"] = True
            st.session_state.pop("equipe_selecionada", None)
            try:
                st.session_state["equipes_encontradas"] = buscar_equipes(
                    API_BASE_URL,
                    nome_equipe,
                )
            except (requests.RequestException, ValueError) as erro:
                st.session_state["erro_busca_equipes"] = str(erro)
            else:
                st.session_state.pop("erro_busca_equipes", None)

        equipes = st.session_state.get("equipes_encontradas", [])
        equipe_selecionada = None
        if equipes:
            equipe_selecionada = st.selectbox(
                "Resultados da busca",
                options=equipes,
                format_func=formatar_identidade_equipe,
                key="equipe_selecionada",
            )
        elif st.session_state.get("erro_busca_equipes"):
            st.error(st.session_state["erro_busca_equipes"])
        elif st.session_state.get("busca_equipes_realizada"):
            st.info("Nenhuma equipe encontrada com esse nome.")

        team_id = str((equipe_selecionada or {}).get("id", ""))
        status = "Todas"
        pagina = 1
        if secao == "Partidas":
            status = st.radio("Status", ["Todas", "Concluídas", "Próximas"])
            pagina = st.number_input(
                "Página do histórico",
                min_value=1,
                max_value=100,
                value=1,
                step=1,
                disabled=status == "Próximas",
            )
            st.selectbox(
                "Escalação",
                ["Todas"],
                disabled=True,
                help="O histórico disponível na API não identifica a escalação usada em cada partida.",
            )
        if st.button("Atualizar dados"):
            requisitar_segmentos.clear()
            buscar_equipes.clear()
            st.rerun()

    if not team_id:
        st.info("Busque uma equipe pelo nome e selecione o resultado.")
        st.caption(f"API configurada: {API_BASE_URL}")
        return

    try:
        equipe = _carregar_equipe(team_id)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar os dados: {erro}")
        st.caption(f"API consultada: {API_BASE_URL}")
        return

    logo = link_http_valido(equipe.get("logo"))
    cabecalho, identidade = st.columns([1, 8])
    if logo:
        cabecalho.image(logo, width=64)
    else:
        cabecalho.markdown("## 🎯")
    identidade.subheader(formatar_identidade_equipe(equipe))
    pais = equipe.get("country_name") or equipe.get("country") or "País não informado"
    identidade.caption(f"VLR.gg · {pais}")

    if secao == "Visão geral":
        _renderizar_visao_geral(team_id, equipe)
        return
    if secao == "Estatísticas":
        _renderizar_estatisticas(team_id)
        return
    if secao != "Partidas":
        st.info(f"A seção “{secao}” ainda não está disponível.")
        return

    st.header("Partidas")
    try:
        partidas = _carregar_partidas(team_id, status, int(pagina))
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar as partidas: {erro}")
        return

    if not partidas:
        st.info("Nenhuma partida encontrada para os filtros selecionados.")
        return
    for indice, partida in enumerate(partidas):
        _renderizar_partida(partida, indice, team_id)


if __name__ == "__main__":
    main()
