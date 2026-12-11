"""Interface Streamlit para analisar equipes, partidas e scrims."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from src.transform import (
    CAMINHO_BANCO_PADRAO,
    atualizar_resumos_sqlite,
    carregar_jogadores,
    funcao_indica_comissao,
    obter_origens,
    persistir_jogadores,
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
TOP_JOGADORES = 10
ROUNDS_MINIMOS_TOP = 200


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


def extrair_jogadores_busca(resposta: object) -> list[dict]:
    """Valida e devolve os jogadores do resultado categorizado de /v2/search."""
    if not isinstance(resposta, dict) or resposta.get("status") != "success":
        raise ValueError("A API não retornou uma busca válida.")
    dados = resposta.get("data")
    segmentos = dados.get("segments") if isinstance(dados, dict) else None
    resultados = segmentos.get("results") if isinstance(segmentos, dict) else None
    jogadores = resultados.get("players") if isinstance(resultados, dict) else None
    if not isinstance(jogadores, list):
        raise ValueError("A busca da API não contém a lista de jogadores.")
    if any(not isinstance(jogador, dict) for jogador in jogadores):
        raise ValueError("A API retornou um resultado de jogador inválido.")
    return [jogador for jogador in jogadores if str(jogador.get("id", "")).isdigit()]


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


@st.cache_data(ttl=300, show_spinner=False)
def buscar_jogadores(base_url: str, nome: str) -> list[dict]:
    """Pesquisa jogadores pelo nome na rota de busca da vlrggapi."""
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
    return extrair_jogadores_busca(conteudo)


def formatar_data(valor: object) -> str:
    """Formata as datas ISO recebidas da API sem inventar valores ausentes."""
    if not valor:
        return "Data não disponível"
    texto = str(valor).strip()
    # Player match history returns date and time concatenated ("2026/11/013:00 pm"),
    # so the first ten characters still carry a valid date.
    candidatos = [texto[:10], texto] if len(texto) > 10 else [texto]
    for candidato in candidatos:
        for formato in ("%Y/%m/%d", "%Y-%m-%d"):
            try:
                return datetime.strptime(candidato, formato).strftime("%d/%m/%Y")
            except ValueError:
                continue
    return texto


def obter_hora_partida(partida: dict) -> str:
    """Devolve o horário da partida, separando-o da data quando vierem juntos."""
    hora = str(partida.get("time") or partida.get("eta") or "").strip()
    if hora:
        return hora
    data = str(partida.get("date") or "").strip()
    if len(data) > 10:
        return data[10:].strip()
    return ""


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


def _numero(valor: object) -> float | None:
    """Converte métricas textuais da API (``"1.03"``, ``"74%"``) em número."""
    if valor is None:
        return None
    texto = str(valor).strip().replace("%", "").replace(",", ".")
    if not texto:
        return None
    try:
        return float(texto)
    except ValueError:
        return None


def bandeira_pais(codigo: object) -> str:
    """Gera a bandeira (emoji) a partir do código ISO de duas letras."""
    texto = str(codigo or "").strip().lower()
    if len(texto) != 2 or not texto.isalpha() or texto == "un":
        return ""
    return "".join(chr(0x1F1E6 + ord(letra) - ord("a")) for letra in texto)


def url_agente(agente: object) -> str | None:
    """URL do retrato do agente no catálogo do VLR.gg."""
    slug = str(agente or "").strip().lower()
    if not slug:
        return None
    return f"https://www.vlr.gg/img/vlr/game/agents/{slug}.png"


def jogador_clicado(clique: object, ids: object) -> str | None:
    """Mapeia o clique de uma ButtonColumn para o ID do jogador daquela linha."""
    if clique is None or not isinstance(ids, (list, tuple)):
        return None
    try:
        linha = int(clique["row"])  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return None
    if 0 <= linha < len(ids):
        return str(ids[linha])
    return None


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


COLUNAS_AGENTE_API = (
    "agent",
    "usage_count",
    "usage_pct",
    "rounds",
    "rating",
    "acs",
    "kd",
    "kast",
    "adr",
    "kpr",
    "apr",
    "fk_fd",
    "kills",
    "deaths",
    "assists",
    "fk",
    "fd",
)
COLUNAS_AGENTE_TELA = {
    "agent": "Agente",
    "usage_count": "Uso",
    "usage_pct": "Uso (%)",
    "rounds": "Rounds",
    "rating": "Rating",
    "acs": "ACS",
    "kd": "K/D",
    "kast": "KAST",
    "adr": "ADR",
    "kpr": "KPR",
    "apr": "APR",
    "fk_fd": "FK/FD",
    "kills": "Abates",
    "deaths": "Mortes",
    "assists": "Assistências",
    "fk": "FK",
    "fd": "FD",
}


def preparar_tabela_agentes(agentes: object) -> pd.DataFrame:
    """Seleciona as métricas por agente retornadas no perfil do jogador."""
    colunas = list(COLUNAS_AGENTE_TELA.values())
    if not isinstance(agentes, list):
        raise ValueError("O perfil do jogador não contém uma lista de agentes válida.")
    if any(not isinstance(agente, dict) for agente in agentes):
        raise ValueError("O perfil do jogador contém um agente inválido.")
    if not agentes:
        return pd.DataFrame(columns=colunas)
    dados = pd.DataFrame(agentes)
    faltantes = [coluna for coluna in COLUNAS_AGENTE_API if coluna not in dados.columns]
    if faltantes:
        raise ValueError(
            "O perfil do jogador não retornou as métricas esperadas: "
            + ", ".join(faltantes)
        )
    return dados.loc[:, list(COLUNAS_AGENTE_API)].rename(
        columns=COLUNAS_AGENTE_TELA
    )


def preparar_tabela_times_anteriores(times: object) -> pd.DataFrame:
    """Prepara os times anteriores do jogador para exibição."""
    colunas = ["Logo", "Time", "Sigla", "Período"]
    if not isinstance(times, list):
        raise ValueError("O perfil do jogador não contém uma lista de times válida.")
    if any(not isinstance(time, dict) for time in times):
        raise ValueError("O perfil do jogador contém um time anterior inválido.")
    return pd.DataFrame(
        [
            {
                "Logo": link_http_valido(time.get("logo")) or "",
                "Time": time.get("name") or "",
                "Sigla": time.get("tag") or "",
                "Período": time.get("dates") or "",
            }
            for time in times
        ],
        columns=colunas,
    )


def preparar_tabela_colocacoes(colocacoes: object) -> pd.DataFrame:
    """Prepara as colocações em eventos do jogador para exibição."""
    colunas = ["Evento", "Série", "Colocação", "Prêmio", "Time", "Data", "Link"]
    if not isinstance(colocacoes, list):
        raise ValueError(
            "O perfil do jogador não contém uma lista de colocações válida."
        )
    if any(not isinstance(colocacao, dict) for colocacao in colocacoes):
        raise ValueError("O perfil do jogador contém uma colocação inválida.")
    return pd.DataFrame(
        [
            {
                "Evento": colocacao.get("event") or "",
                "Série": colocacao.get("series") or "",
                "Colocação": colocacao.get("placement") or "",
                "Prêmio": colocacao.get("prize") or "",
                "Time": colocacao.get("team") or "",
                "Data": colocacao.get("date") or "",
                "Link": link_http_valido(colocacao.get("url")) or "",
            }
            for colocacao in colocacoes
        ],
        columns=colunas,
    )


def formatar_identidade_jogador(jogador: dict) -> str:
    """Combina alias e nome real sem repetir o mesmo texto."""
    alias = str(jogador.get("alias") or "Jogador sem nome").strip()
    nome_real = str(jogador.get("real_name") or "").strip()
    if not nome_real or nome_real.casefold() == alias.casefold():
        identidade = alias
    else:
        identidade = f"{alias} · {nome_real}"
    funcao = str(jogador.get("role") or "").strip().casefold()
    if funcao in {"inactive", "inativo"}:
        return f"{identidade} (inativo)"
    return identidade


def preparar_jogadores_elenco(elenco: object) -> list[dict]:
    """Seleciona jogadores com ID válido, excluindo a comissão técnica."""
    if not isinstance(elenco, list):
        raise ValueError("O perfil da equipe não contém uma lista de elenco válida.")
    jogadores: list[dict] = []
    vistos: set[str] = set()
    for membro in elenco:
        if not isinstance(membro, dict):
            raise ValueError("O perfil da equipe contém um integrante inválido.")
        if funcao_indica_comissao(membro):
            continue
        id_jogador = str(membro.get("id") or "").strip()
        if not id_jogador.isdigit() or id_jogador in vistos:
            continue
        vistos.add(id_jogador)
        jogadores.append({**membro, "id": id_jogador})
    return jogadores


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


def _carregar_perfil_jogador(player_id: str) -> dict:
    segmentos = requisitar_segmentos(
        API_BASE_URL,
        f"/v2/player/{player_id}",
        (("timespan", "all"),),
    )
    if not segmentos:
        raise ValueError("A API não encontrou dados para esse jogador.")
    perfil = segmentos[0]
    if not isinstance(perfil, dict):
        raise ValueError("A API retornou um perfil de jogador inválido.")
    return perfil


def _carregar_partidas_jogador(player_id: str, pagina: int) -> list[dict]:
    return requisitar_segmentos(
        API_BASE_URL,
        f"/v2/player/{player_id}/matches",
        (("page", str(pagina)),),
    )


def _registrar_jogadores(equipe: dict, team_id: str) -> None:
    """Salva o elenco no SQLite uma vez por versão da resposta da API."""
    elenco = equipe.get("roster")
    if not isinstance(elenco, list):
        return
    assinatura = json.dumps(elenco, sort_keys=True, ensure_ascii=False, default=str)
    resumo = hashlib.sha256(assinatura.encode("utf-8")).hexdigest()
    registro = st.session_state.get("jogadores-registrados")
    if not isinstance(registro, dict):
        registro = {}
        st.session_state["jogadores-registrados"] = registro
    if registro.get(team_id) == resumo:
        return
    try:
        persistir_jogadores(elenco, team_id, obter_nome_equipe(equipe))
    except (OSError, ValueError, SQLAlchemyError) as erro:
        st.sidebar.warning(f"Não foi possível salvar o elenco no banco local: {erro}")
        return
    registro[team_id] = resumo


def _abrir_jogador(player_id: str, team_id: str) -> None:
    """Callback: leva o painel para a ficha do jogador a partir da visão geral."""
    st.session_state["secao-equipe"] = "Elenco"
    st.session_state["jogador-selecionado"] = str(player_id)
    _abrir_ficha_jogador(player_id, "elenco", team_id)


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
    hora = obter_hora_partida(partida)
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
                try:
                    jogadores = preparar_jogadores_elenco(equipe.get("roster", []))
                except ValueError as erro_jogadores:
                    st.warning(str(erro_jogadores))
                else:
                    if jogadores:
                        rotulos = {
                            jogador["id"]: formatar_identidade_jogador(jogador)
                            for jogador in jogadores
                        }
                        escolhido = st.selectbox(
                            "Abrir perfil do jogador",
                            options=list(rotulos),
                            format_func=rotulos.get,
                            key=f"jogador-visao-{team_id}",
                        )
                        st.button(
                            "Ver perfil detalhado",
                            key=f"abrir-perfil-{team_id}",
                            on_click=_abrir_jogador,
                            args=(escolhido, team_id),
                            use_container_width=True,
                        )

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


def calcular_resumo_jogador(perfil: dict) -> dict:
    """Calcula métricas agregadas a partir das estatísticas por agente."""
    agentes = perfil.get("agent_stats")
    agentes = (
        [agente for agente in agentes if isinstance(agente, dict)]
        if isinstance(agentes, list)
        else []
    )

    def ponderado(campo: str) -> float | None:
        total = 0.0
        peso = 0.0
        for agente in agentes:
            valor = _numero(agente.get(campo))
            rounds = _numero(agente.get("rounds"))
            if valor is None or rounds is None or rounds <= 0:
                continue
            total += valor * rounds
            peso += rounds
        return total / peso if peso else None

    rounds = sum(_numero(agente.get("rounds")) or 0 for agente in agentes)
    kills = sum(_numero(agente.get("kills")) or 0 for agente in agentes)
    deaths = sum(_numero(agente.get("deaths")) or 0 for agente in agentes)
    top = sorted(
        agentes,
        key=lambda agente: _numero(agente.get("usage_count")) or 0,
        reverse=True,
    )[:3]
    return {
        "rounds": int(rounds),
        "rating": ponderado("rating"),
        "acs": ponderado("acs"),
        "kast": ponderado("kast"),
        "adr": ponderado("adr"),
        "kd": (kills / deaths) if deaths else None,
        "top_agentes": [
            {
                "agente": str(agente.get("agent") or "").strip(),
                "uso": int(_numero(agente.get("usage_count")) or 0),
                "pct": str(agente.get("usage_pct") or "").strip(),
            }
            for agente in top
            if str(agente.get("agent") or "").strip()
        ],
    }


def preparar_desempenho_mapas(detalhes: object, apelido: object) -> pd.DataFrame:
    """Agrega as estatísticas do jogador por mapa a partir de detalhes de partidas."""
    colunas = [
        "Mapa",
        "Jogos",
        "Vitórias",
        "Derrotas",
        "Aproveitamento (%)",
        "Rating",
        "ACS",
        "K/D",
        "KAST (%)",
        "ADR",
        "HS (%)",
    ]
    if not isinstance(detalhes, list):
        raise ValueError("A API não retornou detalhes de partidas válidos.")
    nome = str(apelido or "").strip().casefold()
    if not nome:
        return pd.DataFrame(columns=colunas)

    acumulado: dict[str, dict] = {}
    for detalhe in detalhes:
        if not isinstance(detalhe, dict):
            continue
        mapas = detalhe.get("maps")
        if not isinstance(mapas, list):
            continue
        for mapa in mapas:
            if not isinstance(mapa, dict):
                continue
            nome_mapa = str(mapa.get("map_name") or "").strip()
            jogadores = mapa.get("players")
            if not nome_mapa or not isinstance(jogadores, dict):
                continue
            lado = None
            entrada = None
            for chave in ("team1", "team2"):
                for jogador in jogadores.get(chave) or []:
                    if not isinstance(jogador, dict):
                        continue
                    if str(jogador.get("name") or "").strip().casefold() == nome:
                        lado, entrada = chave, jogador
                        break
                if entrada is not None:
                    break
            if entrada is None or lado is None:
                continue
            adversario = "team2" if lado == "team1" else "team1"
            placar = mapa.get("score")
            placar = placar if isinstance(placar, dict) else {}
            nosso = _numero(placar.get(lado))
            deles = _numero(placar.get(adversario))
            venceu = nosso is not None and deles is not None and nosso > deles
            registro = acumulado.setdefault(
                nome_mapa,
                {
                    "Jogos": 0,
                    "Vitórias": 0,
                    "rating": [],
                    "acs": [],
                    "kills": 0.0,
                    "deaths": 0.0,
                    "kast": [],
                    "adr": [],
                    "hs": [],
                },
            )
            registro["Jogos"] += 1
            if venceu:
                registro["Vitórias"] += 1
            for campo, chave in (
                ("rating", "rating"),
                ("acs", "acs"),
                ("kast", "kast"),
                ("adr", "adr"),
                ("hs", "hs_pct"),
            ):
                valor = _numero(entrada.get(chave))
                if valor is not None:
                    registro[campo].append(valor)
            registro["kills"] += _numero(entrada.get("kills")) or 0
            registro["deaths"] += _numero(entrada.get("deaths")) or 0

    linhas: list[dict] = []
    for mapa, dados in acumulado.items():
        jogos = dados["Jogos"]
        vitorias = dados["Vitórias"]

        def media(valores: list[float]) -> float | None:
            return sum(valores) / len(valores) if valores else None

        linhas.append(
            {
                "Mapa": mapa,
                "Jogos": jogos,
                "Vitórias": vitorias,
                "Derrotas": jogos - vitorias,
                "Aproveitamento (%)": (vitorias / jogos * 100) if jogos else None,
                "Rating": media(dados["rating"]),
                "ACS": media(dados["acs"]),
                "K/D": (dados["kills"] / dados["deaths"])
                if dados["deaths"]
                else None,
                "KAST (%)": media(dados["kast"]),
                "ADR": media(dados["adr"]),
                "HS (%)": media(dados["hs"]),
            }
        )
    tabela = pd.DataFrame(linhas, columns=colunas)
    if not tabela.empty:
        tabela = tabela.sort_values(
            ["Jogos", "Rating"], ascending=[False, False]
        ).reset_index(drop=True)
    return tabela


def destacar_mapas(
    tabela: pd.DataFrame, minimo_jogos: int = 2
) -> tuple[dict | None, dict | None, str]:
    """Devolve melhor/pior mapa por rating (ou ACS quando o rating falta)."""
    if tabela.empty:
        return None, None, ""
    amostra = tabela.loc[tabela["Jogos"] >= minimo_jogos]
    if amostra.empty:
        amostra = tabela
    if "ACS" not in amostra.columns or amostra["Rating"].notna().sum() >= 2:
        metrica = "Rating"
    else:
        metrica = "ACS"
    amostra = amostra.dropna(subset=[metrica])
    if len(amostra) < 2:
        return None, None, ""
    melhor = amostra.loc[amostra[metrica].idxmax()]
    pior = amostra.loc[amostra[metrica].idxmin()]
    return melhor.to_dict(), pior.to_dict(), metrica


@st.cache_data(ttl=300, show_spinner=False)
def carregar_detalhes_partidas(
    base_url: str, player_id: str, limite: int
) -> list[dict]:
    """Busca detalhes das partidas recentes para analisar o desempenho por mapa."""
    partidas = requisitar_segmentos(
        base_url,
        f"/v2/player/{player_id}/matches",
        (("page", "1"),),
    )
    ids = [
        str(partida.get("match_id") or "").strip()
        for partida in partidas
        if str(partida.get("match_id") or "").strip().isdigit()
    ][: max(1, int(limite))]
    if not ids:
        return []

    def buscar(match_id: str) -> list[dict]:
        try:
            return requisitar_segmentos(
                base_url,
                f"/v2/match/{match_id}/details",
                (("include", "maps,teams"),),
            )
        except (requests.RequestException, ValueError):
            return []

    with ThreadPoolExecutor(max_workers=4) as executor:
        resultados = list(executor.map(buscar, ids))
    return [registros[0] for registros in resultados if registros]


def _abrir_ficha_jogador(player_id: str, origem: str, team_id: str = "") -> None:
    st.session_state["ficha-jogador-id"] = str(player_id)
    st.session_state["ficha-jogador-origem"] = origem
    st.session_state["ficha-jogador-time"] = str(team_id or "")


def _fechar_ficha_jogador() -> None:
    st.session_state.pop("ficha-jogador-id", None)
    st.session_state.pop("ficha-jogador-origem", None)
    st.session_state.pop("ficha-jogador-time", None)


def _clique_jogador_tabela(
    origem: str,
    chave_clique: str,
    chave_ids: str,
) -> None:
    """Callback da ButtonColumn: abre a ficha do jogador da linha clicada."""
    player_id = jogador_clicado(
        st.session_state.get(chave_clique),
        st.session_state.get(chave_ids),
    )
    if player_id and player_id.isdigit():
        _abrir_ficha_jogador(player_id, origem)


def _clique_top_jogador() -> None:
    _clique_jogador_tabela(
        "global-top", "top-jogador-clique", "top-jogador-ids"
    )


def _clique_busca_jogador() -> None:
    _clique_jogador_tabela(
        "global-busca", "busca-jogador-clique", "busca-jogador-ids"
    )


def _trocar_modo_navegacao() -> None:
    """Ao alternar entre Equipes e Jogadores, encerra a ficha aberta."""
    _fechar_ficha_jogador()


def _renderizar_ficha_jogador(player_id: str, origem: str) -> None:
    """Tela dedicada com as informações completas do jogador."""
    player_id = str(player_id).strip()
    topo = st.columns([8, 2])
    topo[0].subheader("Informações do jogador")
    topo[1].button(
        "← Voltar",
        key=f"voltar-ficha-{origem}",
        on_click=_fechar_ficha_jogador,
        use_container_width=True,
    )
    try:
        perfil = _carregar_perfil_jogador(player_id)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar o perfil do jogador: {erro}")
        return

    cabecalho, identidade = st.columns([1, 8])
    avatar = link_http_valido(perfil.get("avatar"))
    if avatar:
        cabecalho.image(avatar, width=96)
    else:
        cabecalho.markdown("## 👤")

    nome = str(perfil.get("name") or "Jogador").strip()
    real = str(perfil.get("real_name") or "").strip()
    pais_codigo = str(perfil.get("country") or "").strip().lower()
    bandeira = bandeira_pais(pais_codigo)
    if pais_codigo and pais_codigo != "un":
        pais = f"{bandeira} {pais_codigo.upper()}".strip()
    else:
        pais = ""
    identidade.subheader(nome)
    identidade.caption(" · ".join(valor for valor in (real, pais) if valor))

    atual = perfil.get("current_team")
    atual = atual if isinstance(atual, dict) else {}
    if atual.get("name"):
        coluna_logo, coluna_time = st.columns([1, 11])
        logo = link_http_valido(atual.get("logo"))
        if logo:
            coluna_logo.image(logo, width=36)
        desde = str(atual.get("joined") or "").strip()
        coluna_time.markdown(
            f"**Time atual:** {escape(str(atual['name']))}"
            + (f" · {escape(desde)}" if desde else "")
        )
    else:
        st.caption("Sem equipe no momento.")

    url_perfil = link_http_valido(perfil.get("url"))
    if url_perfil is None and player_id.isdigit():
        url_perfil = f"https://www.vlr.gg/player/{player_id}"
    if url_perfil:
        st.link_button("Abrir perfil no VLR.gg", url_perfil)

    resumo = calcular_resumo_jogador(perfil)
    metricas = st.columns(5)
    metricas[0].metric("Premiações", str(perfil.get("total_winnings") or "—"))
    metricas[1].metric(
        "Rounds", f"{resumo['rounds']:,}".replace(",", ".") if resumo["rounds"] else "—"
    )
    metricas[2].metric(
        "Rating",
        f"{resumo['rating']:.2f}" if resumo["rating"] is not None else "—",
    )
    metricas[3].metric(
        "ACS", f"{resumo['acs']:.1f}" if resumo["acs"] is not None else "—"
    )
    metricas[4].metric(
        "K/D", f"{resumo['kd']:.2f}" if resumo["kd"] is not None else "—"
    )

    if resumo["top_agentes"]:
        st.markdown("**Agentes mais jogados**")
        colunas = st.columns(len(resumo["top_agentes"]))
        for coluna, agente in zip(colunas, resumo["top_agentes"]):
            foto = url_agente(agente["agente"])
            if foto:
                coluna.image(foto, width=48)
            coluna.markdown(f"**{agente['agente'].title()}**")
            coluna.caption(f"{agente['uso']} usos · {agente['pct'] or '—'}")

    st.subheader("Desempenho por mapa")
    st.caption(
        "Calculado a partir das partidas mais recentes do jogador "
        "(usa o apelido atual)."
    )
    amostra = st.selectbox(
        "Partidas analisadas",
        options=[5, 10, 20],
        index=0,
        key=f"amostra-mapas-{player_id}",
    )
    try:
        with st.spinner("Analisando os mapas..."):
            detalhes = carregar_detalhes_partidas(
                API_BASE_URL, player_id, int(amostra)
            )
            tabela_mapas = preparar_desempenho_mapas(detalhes, nome)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível analisar os mapas: {erro}")
        tabela_mapas = pd.DataFrame()
    else:
        if detalhes and len(detalhes) < int(amostra):
            st.caption(
                f"Amostra parcial: {len(detalhes)} de {int(amostra)} "
                "partidas analisadas."
            )
    if tabela_mapas.empty:
        st.info("Não foi possível identificar o jogador nas partidas recentes.")
    else:
        st.caption(
            "Destaques por rating (ou ACS quando o rating não está disponível)."
        )
        melhor, pior, metrica = destacar_mapas(tabela_mapas)
        destaques = st.columns(2)
        if melhor is not None:
            detalhe = (
                f"Rating {melhor['Rating']:.2f}"
                if metrica == "Rating"
                else f"ACS {melhor['ACS']:.1f}"
            )
            destaques[0].metric(
                "Melhor mapa",
                str(melhor["Mapa"]),
                f"{detalhe} · {int(melhor['Jogos'])} jogo(s)",
            )
        if pior is not None:
            detalhe = (
                f"Rating {pior['Rating']:.2f}"
                if metrica == "Rating"
                else f"ACS {pior['ACS']:.1f}"
            )
            destaques[1].metric(
                "Pior mapa",
                str(pior["Mapa"]),
                f"{detalhe} · {int(pior['Jogos'])} jogo(s)",
            )
        if melhor is None:
            st.caption(
                "Amostra insuficiente para destacar melhor e pior mapa."
            )
        st.dataframe(
            tabela_mapas,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Jogos": st.column_config.NumberColumn(format="%d"),
                "Vitórias": st.column_config.NumberColumn(format="%d"),
                "Derrotas": st.column_config.NumberColumn(format="%d"),
                "Aproveitamento (%)": st.column_config.NumberColumn(format="%.0f%%"),
                "Rating": st.column_config.NumberColumn(format="%.2f"),
                "ACS": st.column_config.NumberColumn(format="%.1f"),
                "K/D": st.column_config.NumberColumn(format="%.2f"),
                "KAST (%)": st.column_config.NumberColumn(format="%.0f%%"),
                "ADR": st.column_config.NumberColumn(format="%.1f"),
                "HS (%)": st.column_config.NumberColumn(format="%.0f%%"),
            },
        )

    agentes = perfil.get("agent_stats")
    agentes = agentes if isinstance(agentes, list) else []
    st.subheader("Estatísticas por agente")
    try:
        tabela_agentes = preparar_tabela_agentes(agentes)
    except ValueError as erro:
        st.error(str(erro))
    else:
        if tabela_agentes.empty:
            st.info("O perfil não retornou estatísticas por agente.")
        else:
            tabela_agentes["Agente"] = (
                tabela_agentes["Agente"].astype(str).str.title()
            )
            tabela_agentes.insert(
                0, "Foto", tabela_agentes["Agente"].map(url_agente)
            )
            st.dataframe(
                tabela_agentes,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Foto": st.column_config.ImageColumn("Foto", width="small"),
                },
            )

    coluna_times, coluna_eventos = st.columns(2)
    with coluna_times:
        st.subheader("Times anteriores")
        try:
            tabela_times = preparar_tabela_times_anteriores(
                perfil.get("past_teams") or []
            )
        except ValueError as erro:
            st.error(str(erro))
        else:
            if tabela_times.empty:
                st.info("O perfil não retornou times anteriores.")
            else:
                st.dataframe(
                    tabela_times,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Logo": st.column_config.ImageColumn("Logo", width="small"),
                    },
                )

    with coluna_eventos:
        st.subheader("Colocações em eventos")
        try:
            tabela_colocacoes = preparar_tabela_colocacoes(
                perfil.get("event_placements") or []
            )
        except ValueError as erro:
            st.error(str(erro))
        else:
            if tabela_colocacoes.empty:
                st.info("O perfil não retornou colocações em eventos.")
            else:
                st.dataframe(
                    tabela_colocacoes,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Link": st.column_config.LinkColumn(
                            "Evento", display_text="Abrir"
                        ),
                    },
                )

    st.subheader("Histórico de partidas")
    pagina = st.number_input(
        "Página do histórico",
        min_value=1,
        max_value=100,
        value=1,
        step=1,
        key=f"pagina-jogador-{player_id}",
    )
    try:
        partidas = _carregar_partidas_jogador(player_id, int(pagina))
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar as partidas do jogador: {erro}")
        return
    if not partidas:
        st.info("Nenhuma partida encontrada para essa página.")
        return
    vitorias = sum(
        1 for partida in partidas if str(partida.get("result") or "").lower() == "win"
    )
    derrotas = sum(
        1
        for partida in partidas
        if str(partida.get("result") or "").lower() == "loss"
    )
    st.caption(
        f"{vitorias} vitória(s) e {derrotas} derrota(s) nesta página."
    )
    for indice, partida in enumerate(partidas):
        _renderizar_partida(partida, indice, team_id="")



def _abrir_jogador_elenco(team_id: str) -> None:
    """Callback: abre a ficha do jogador selecionado no elenco da equipe."""
    escolhido = st.session_state.get("jogador-selecionado")
    if escolhido is None:
        return
    _abrir_ficha_jogador(str(escolhido), "elenco", team_id)


def _renderizar_jogadores(team_id: str, equipe: dict) -> None:
    if st.session_state.get("ficha-jogador-origem") == "elenco":
        if (
            st.session_state.get("ficha-jogador-time") == str(team_id)
            and st.session_state.get("ficha-jogador-id")
        ):
            _renderizar_ficha_jogador(
                str(st.session_state["ficha-jogador-id"]), "elenco"
            )
            return
        _fechar_ficha_jogador()

    st.header("Elenco")
    try:
        elenco = preparar_jogadores_elenco(equipe.get("roster", []))
    except ValueError as erro:
        st.error(str(erro))
        return

    opcoes = {
        jogador["id"]: formatar_identidade_jogador(jogador) for jogador in elenco
    }
    try:
        salvos = carregar_jogadores(team_id=team_id)
    except (OSError, SQLAlchemyError) as erro:
        st.warning(f"Não foi possível ler os jogadores salvos: {erro}")
    else:
        if not salvos.empty:
            salvos = salvos.loc[~salvos["comissao"].astype(bool)]
        if not salvos.empty:
            st.caption(
                f"{len(salvos)} jogador(es) salvo(s) no banco local para esta equipe."
            )
            for linha in salvos.itertuples(index=False):
                opcoes.setdefault(
                    str(linha.id_jogador),
                    formatar_identidade_jogador(
                        {"alias": linha.alias, "real_name": linha.nome_real}
                    ),
                )

    if not opcoes:
        st.info("A API não retornou jogadores com identificador para esta equipe.")
        return

    selecionado = st.session_state.get("jogador-selecionado")
    if selecionado is not None and str(selecionado) not in opcoes:
        st.session_state.pop("jogador-selecionado", None)
    st.selectbox(
        "Jogador",
        options=list(opcoes),
        format_func=opcoes.get,
        key="jogador-selecionado",
    )
    st.button(
        "Abrir ficha do jogador",
        key=f"abrir-ficha-{team_id}",
        on_click=_abrir_jogador_elenco,
        args=(team_id,),
        use_container_width=True,
    )


COLUNAS_TOP_JOGADOR = {
    "player": "Jogador",
    "org": "Time",
    "country": "País",
    "agents": "Agentes",
    "rounds_played": "Rounds",
    "rating": "Rating",
    "average_combat_score": "ACS",
    "kill_deaths": "K/D",
}
CAMPOS_TOP_JOGADOR = tuple(COLUNAS_TOP_JOGADOR)


def preparar_tabela_top_jogadores(segmentos: object) -> pd.DataFrame:
    """Prepara os dez primeiros jogadores do ranking global do VLR.gg."""
    colunas = ["player_id", "Posição", *COLUNAS_TOP_JOGADOR.values()]
    if not isinstance(segmentos, list):
        raise ValueError("A API não retornou uma lista de jogadores válida.")
    if any(not isinstance(jogador, dict) for jogador in segmentos):
        raise ValueError("A API retornou um jogador inválido.")
    linhas: list[dict] = []
    for posicao, jogador in enumerate(segmentos[:TOP_JOGADORES], start=1):
        faltantes = [campo for campo in CAMPOS_TOP_JOGADOR if campo not in jogador]
        if faltantes:
            raise ValueError(
                "A API não retornou os campos esperados do jogador: "
                + ", ".join(faltantes)
            )
        time = str(jogador.get("org") or "").strip()
        agentes = jogador.get("agents")
        agentes = agentes if isinstance(agentes, list) else []
        pais = str(jogador.get("country") or "").strip().lower()
        linhas.append(
            {
                "player_id": str(jogador.get("player_id") or "").strip(),
                "Posição": posicao,
                "Jogador": str(jogador.get("player") or "Jogador").strip(),
                "Time": "Sem equipe" if not time or time.upper() == "N/A" else time,
                "País": "—" if not pais or pais == "un" else pais.upper(),
                "Agentes": ", ".join(str(agente) for agente in agentes),
                "Rounds": pd.to_numeric(jogador.get("rounds_played"), errors="coerce"),
                "Rating": pd.to_numeric(jogador.get("rating"), errors="coerce"),
                "ACS": pd.to_numeric(
                    jogador.get("average_combat_score"), errors="coerce"
                ),
                "K/D": pd.to_numeric(jogador.get("kill_deaths"), errors="coerce"),
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


def preparar_tabela_busca_jogadores(jogadores: object) -> pd.DataFrame:
    """Prepara os resultados de /v2/search para a lista de jogadores."""
    colunas = ["player_id", "Foto", "Jogador", "Detalhe"]
    if not isinstance(jogadores, list):
        raise ValueError("A API não retornou uma lista de jogadores válida.")
    if any(not isinstance(jogador, dict) for jogador in jogadores):
        raise ValueError("A API retornou um resultado de jogador inválido.")
    linhas: list[dict] = []
    for jogador in jogadores:
        id_jogador = str(jogador.get("id") or "").strip()
        if not id_jogador.isdigit():
            continue
        foto = str(jogador.get("img") or "").strip()
        if foto.startswith("//"):
            foto = f"https:{foto}"
        linhas.append(
            {
                "player_id": id_jogador,
                "Foto": link_http_valido(foto) or "",
                "Jogador": str(jogador.get("name") or "Jogador").strip(),
                "Detalhe": str(jogador.get("description") or "—").strip() or "—",
            }
        )
    return pd.DataFrame(linhas, columns=colunas)


def _carregar_top_jogadores() -> list[dict]:
    return requisitar_segmentos(
        API_BASE_URL,
        "/v2/stats",
        (
            ("region", "all"),
            ("timespan", "all"),
            ("min_rounds", str(ROUNDS_MINIMOS_TOP)),
            ("min_rating", "0"),
        ),
    )


def _renderizar_top_jogadores() -> None:
    st.subheader("Top 10 global")
    st.caption(
        f"Os {TOP_JOGADORES} maiores ratings do VLR.gg no histórico, "
        f"com pelo menos {ROUNDS_MINIMOS_TOP} rounds. "
        "Jogadores sem equipe aparecem como “Sem equipe”."
    )
    try:
        with st.spinner("Carregando o Top 10..."):
            tabela = preparar_tabela_top_jogadores(_carregar_top_jogadores())
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível carregar o Top 10: {erro}")
        return
    if tabela.empty:
        st.info("A API não retornou jogadores para o Top 10.")
        return

    st.session_state["top-jogador-ids"] = [
        str(player_id) for player_id in tabela["player_id"]
    ]
    st.dataframe(
        tabela.drop(columns=["player_id"]),
        use_container_width=True,
        hide_index=True,
        column_config={
            "Jogador": st.column_config.ButtonColumn(
                "Jogador",
                type="tertiary",
                on_click=_clique_top_jogador,
                key="top-jogador-clique",
            ),
            "Rounds": st.column_config.NumberColumn(format="%d"),
            "Rating": st.column_config.NumberColumn(format="%.2f"),
            "ACS": st.column_config.NumberColumn(format="%.1f"),
            "K/D": st.column_config.NumberColumn(format="%.2f"),
        },
    )
    st.caption("Clique no nome do jogador para abrir a ficha.")
    if not tabela["player_id"].str.isdigit().all():
        st.caption(
            "Jogadores sem identificador não abrem a ficha; use a busca por nome."
        )


def _renderizar_busca_jogadores() -> None:
    st.subheader("Buscar por nome")
    st.caption("Encontre qualquer jogador do VLR.gg, com ou sem equipe.")
    with st.form("form-busca-jogador"):
        termo = st.text_input("Nome ou apelido", key="global-busca-termo")
        enviar = st.form_submit_button("Buscar jogadores")
    if enviar:
        nome = termo.strip()
        if len(nome) < 2:
            st.warning("Digite pelo menos duas letras.")
        else:
            try:
                with st.spinner("Buscando jogadores..."):
                    resultados = buscar_jogadores(API_BASE_URL, nome)
            except (requests.RequestException, ValueError) as erro:
                st.error(f"Não foi possível buscar jogadores: {erro}")
            else:
                st.session_state["global-busca-resultados"] = resultados
                st.session_state["global-busca-consulta"] = nome

    if "global-busca-resultados" not in st.session_state:
        return
    resultados = st.session_state.get("global-busca-resultados") or []
    consulta = str(st.session_state.get("global-busca-consulta") or "")
    if not resultados:
        st.info("Nenhum jogador encontrado com esse nome.")
        return
    try:
        tabela = preparar_tabela_busca_jogadores(resultados)
    except ValueError as erro:
        st.error(str(erro))
        return
    st.caption(f"{len(tabela)} jogador(es) encontrado(s) para “{consulta}”.")
    st.session_state["busca-jogador-ids"] = [
        str(player_id) for player_id in tabela["player_id"]
    ]
    st.dataframe(
        tabela.drop(columns=["player_id"]),
        use_container_width=True,
        hide_index=True,
        column_config={
            "Jogador": st.column_config.ButtonColumn(
                "Jogador",
                type="tertiary",
                on_click=_clique_busca_jogador,
                key="busca-jogador-clique",
            ),
            "Foto": st.column_config.ImageColumn("Foto", width="small"),
        },
    )
    st.caption("Clique no nome do jogador para abrir a ficha.")


def _renderizar_jogadores_global() -> None:
    origem = st.session_state.get("ficha-jogador-origem")
    player_id = st.session_state.get("ficha-jogador-id")
    if player_id and origem in {"global-top", "global-busca"}:
        _renderizar_ficha_jogador(str(player_id), str(origem))
        return

    st.header("Jogadores")
    st.caption("Consulta global ao VLR.gg, sem precisar selecionar uma equipe.")
    with st.sidebar:
        st.header("Jogadores")
        st.caption("Top 10 global e busca por nome.")
        if st.button("Atualizar dados", key="atualizar-jogadores-global"):
            requisitar_segmentos.clear()
            buscar_jogadores.clear()
            st.session_state.pop("global-busca-resultados", None)
            st.session_state.pop("global-busca-consulta", None)
            _fechar_ficha_jogador()
            st.rerun()
        st.caption(f"API configurada: {API_BASE_URL}")
    _renderizar_top_jogadores()
    st.divider()
    _renderizar_busca_jogadores()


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
    modo = st.radio(
        "Navegação principal",
        ["Equipes", "Jogadores"],
        horizontal=True,
        label_visibility="collapsed",
        key="modo-navegacao",
        on_change=_trocar_modo_navegacao,
    )
    if modo == "Jogadores":
        _renderizar_jogadores_global()
        return

    secao = st.radio(
        "Seção do SIGE",
        [
            "Visão geral",
            "Elenco",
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
            st.session_state.pop("jogadores-registrados", None)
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

    _registrar_jogadores(equipe, team_id)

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
    if secao == "Elenco":
        _renderizar_jogadores(team_id, equipe)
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
