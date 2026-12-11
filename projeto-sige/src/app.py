"""Interface Streamlit para analisar equipes, partidas e scrims."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import time
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from src.filters import calcular_resumos_filtrados
from src.reporting import (
    gerar_alertas,
    gerar_ficha_adversario,
    gerar_relatorio_pre_campeonato,
    gerar_relatorio_semanal,
    serializar_relatorio_csv,
    serializar_relatorio_json,
    simular_vitoria_adicional,
)
from src.scrim_roster import (
    carregar_estatisticas_scrim,
    carregar_time_ficticio,
    salvar_estatisticas_scrim,
    salvar_time_ficticio,
)
from src.transform import (
    CAMINHO_BANCO_PADRAO,
    atualizar_resumos_sqlite,
    calcular_i07_aproveitamento_contra_superior,
    carregar_jogadores,
    funcao_indica_comissao,
    obter_origens,
    persistir_jogadores,
    preparar_scrims,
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
    "resumo_i07",
    "resumo_i08",
    "resumo_i09",
    "resumo_i10",
    "resumo_i11",
)
TOP_JOGADORES = 10
ROUNDS_MINIMOS_TOP = 200
MAX_PAGINAS_HISTORICO_JOGADOR = 100
MAPAS_DISPONIVEIS = (
    "Ascent",
    "Bind",
    "Breeze",
    "Fracture",
    "Haven",
    "Icebox",
    "Lotus",
    "Pearl",
    "Split",
    "Sunset",
    "Abyss",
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


def salvar_snapshot_segmentos(
    nome: str,
    segmentos: list[dict],
    pasta_raw: str | Path | None = None,
) -> Path:
    """Acrescenta um snapshot normalizado sem alterar arquivos brutos existentes."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", nome):
        raise ValueError("Nome inválido para o snapshot.")
    destino = (
        Path(pasta_raw)
        if pasta_raw is not None
        else DIRETORIO_DADOS / "raw"
    )
    destino.mkdir(parents=True, exist_ok=True)
    momento = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    caminho = destino / f"{nome}_{momento}.json"
    caminho.write_text(
        json.dumps(
            {"status": "success", "data": {"segments": segmentos}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return caminho


def carregar_snapshot_segmentos(
    nome: str,
    pasta_raw: str | Path | None = None,
) -> list[dict]:
    """Lê o snapshot mais recente de um conjunto de segmentos da API."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", nome):
        raise ValueError("Nome inválido para o snapshot.")
    diretorio = (
        Path(pasta_raw)
        if pasta_raw is not None
        else DIRETORIO_DADOS / "raw"
    )
    arquivos = sorted(diretorio.glob(f"{nome}_*.json"))
    if not arquivos:
        raise FileNotFoundError(f"Nenhum snapshot encontrado para '{nome}'.")
    try:
        conteudo = json.loads(arquivos[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as erro:
        raise ValueError(f"O snapshot '{arquivos[-1].name}' não é válido.") from erro
    return extrair_segmentos(conteudo)


def requisitar_segmentos_com_snapshot(
    base_url: str,
    rota: str,
    nome_snapshot: str,
    parametros: tuple[tuple[str, str], ...] = (),
    pasta_raw: str | Path | None = None,
) -> tuple[list[dict], bool]:
    """Usa a API e, em falha, recorre ao último snapshot disponível."""
    try:
        segmentos = requisitar_segmentos(base_url, rota, parametros)
    except (requests.RequestException, ValueError) as erro_api:
        try:
            segmentos = carregar_snapshot_segmentos(nome_snapshot, pasta_raw)
        except (OSError, ValueError) as erro_snapshot:
            raise RuntimeError(
                f"Falha na API ({erro_api}) e não há snapshot utilizável "
                f"para '{nome_snapshot}' ({erro_snapshot})."
            ) from erro_api
        return segmentos, True
    salvar_snapshot_segmentos(nome_snapshot, segmentos, pasta_raw)
    return segmentos, False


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


def url_agente(
    agente: object, catalogo: list[dict] | None = None
) -> str | None:
    """Localiza o PNG do agente no catálogo oficial do Valorant."""
    nome = str(agente or "").strip().casefold()
    if not nome or not isinstance(catalogo, list):
        return None
    for item in catalogo:
        if (
            isinstance(item, dict)
            and str(item.get("nome") or "").strip().casefold() == nome
        ):
            return link_http_valido(item.get("imagem"))
    return None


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
        resumos = {
            tabela: pd.read_sql_query(f'SELECT * FROM "{tabela}"', conexao)
            for tabela in TABELAS_RESUMO
            if tabela in nomes_tabelas
        }
        if "auditoria_scrims" in nomes_tabelas:
            resumos["auditoria_scrims"] = pd.read_sql_query(
                "SELECT * FROM auditoria_scrims ORDER BY id_scrim",
                conexao,
            )
        return resumos


def carregar_equipe_referencia(
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> dict | None:
    """Lê a equipe salva para o indicador I07."""
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return None
    with sqlite3.connect(caminho) as conexao:
        tabela = conexao.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='sige_configuracoes'"
        ).fetchone()
        if tabela is None:
            return None
        registro = conexao.execute(
            "SELECT valor FROM sige_configuracoes WHERE chave='equipe_referencia'"
        ).fetchone()
    if registro is None:
        return None
    equipe = json.loads(registro[0])
    if (
        not isinstance(equipe, dict)
        or not str(equipe.get("id", "")).isdigit()
        or not str(equipe.get("name", "")).strip()
    ):
        raise ValueError("A configuração da equipe de referência está inválida.")
    return {"id": str(equipe["id"]), "name": str(equipe["name"]).strip()}


def salvar_equipe_referencia(
    equipe: dict,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> None:
    """Persiste a equipe escolhida para a comparação de ranking do I07."""
    team_id = str(equipe.get("id", "")).strip()
    team_name = str(equipe.get("name", "")).strip()
    if not team_id.isdigit() or not team_name:
        raise ValueError("Selecione uma equipe válida retornada pela API.")
    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        conexao.execute(
            "CREATE TABLE IF NOT EXISTS sige_configuracoes "
            "(chave TEXT PRIMARY KEY, valor TEXT NOT NULL)"
        )
        conexao.execute(
            "INSERT OR REPLACE INTO sige_configuracoes (chave, valor) "
            "VALUES ('equipe_referencia', ?)",
            (json.dumps({"id": team_id, "name": team_name}, ensure_ascii=False),),
        )
        conexao.execute("DROP TABLE IF EXISTS resumo_i07")


def carregar_minimo_amostra(
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> int:
    """Lê o mínimo configurável da amostra; o padrão de negócio é cinco."""
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return 5
    with sqlite3.connect(caminho) as conexao:
        existe = conexao.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='sige_configuracoes'"
        ).fetchone()
        if existe is None:
            return 5
        registro = conexao.execute(
            "SELECT valor FROM sige_configuracoes WHERE chave='minimo_amostra'"
        ).fetchone()
    if registro is None:
        return 5
    try:
        valor = int(registro[0])
    except (TypeError, ValueError) as erro:
        raise ValueError("O mínimo de amostra salvo não é um inteiro válido.") from erro
    if valor < 1:
        raise ValueError("O mínimo de amostra salvo precisa ser maior que zero.")
    return valor


def salvar_minimo_amostra(
    minimo: int,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> None:
    """Persiste o mínimo de amostra configurado pelo gerente."""
    if minimo < 1:
        raise ValueError("O mínimo de amostra precisa ser maior que zero.")
    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        conexao.execute(
            "CREATE TABLE IF NOT EXISTS sige_configuracoes "
            "(chave TEXT PRIMARY KEY, valor TEXT NOT NULL)"
        )
        conexao.execute(
            "INSERT OR REPLACE INTO sige_configuracoes (chave, valor) "
            "VALUES ('minimo_amostra', ?)",
            (str(minimo),),
        )


def carregar_metas_alertas(
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> dict[str, float | int | None]:
    """Lê metas opcionais; campos ausentes não recebem valores presumidos."""
    valores: dict[str, float | int | None] = {
        "meta_aproveitamento_pct": None,
        "minimo_sequencia_vitorias": None,
    }
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return valores
    with sqlite3.connect(caminho) as conexao:
        existe = conexao.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='sige_configuracoes'"
        ).fetchone()
        if existe is None:
            return valores
        registros = dict(
            conexao.execute(
                "SELECT chave, valor FROM sige_configuracoes "
                "WHERE chave IN ('meta_aproveitamento_pct', "
                "'minimo_sequencia_vitorias')"
            ).fetchall()
        )
    if "meta_aproveitamento_pct" in registros:
        try:
            meta = float(registros["meta_aproveitamento_pct"])
        except (TypeError, ValueError) as erro:
            raise ValueError("A meta de aproveitamento salva é inválida.") from erro
        if not 0 <= meta <= 100:
            raise ValueError("A meta de aproveitamento precisa estar entre 0 e 100.")
        valores["meta_aproveitamento_pct"] = meta
    if "minimo_sequencia_vitorias" in registros:
        try:
            sequencia = int(registros["minimo_sequencia_vitorias"])
        except (TypeError, ValueError) as erro:
            raise ValueError("A sequência mínima salva precisa ser um inteiro.") from erro
        if sequencia < 1:
            raise ValueError("A sequência mínima de vitórias precisa ser positiva.")
        valores["minimo_sequencia_vitorias"] = sequencia
    return valores


def salvar_metas_alertas(
    meta_aproveitamento_pct: float | None,
    minimo_sequencia_vitorias: int | None,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> None:
    """Salva os limites configuráveis sem definir metas como padrão."""
    if meta_aproveitamento_pct is not None and not 0 <= meta_aproveitamento_pct <= 100:
        raise ValueError("A meta de aproveitamento precisa estar entre 0 e 100.")
    if minimo_sequencia_vitorias is not None and minimo_sequencia_vitorias < 1:
        raise ValueError("A sequência mínima de vitórias precisa ser positiva.")
    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        conexao.execute(
            "CREATE TABLE IF NOT EXISTS sige_configuracoes "
            "(chave TEXT PRIMARY KEY, valor TEXT NOT NULL)"
        )
        for chave, valor in (
            ("meta_aproveitamento_pct", meta_aproveitamento_pct),
            ("minimo_sequencia_vitorias", minimo_sequencia_vitorias),
        ):
            if valor is None:
                conexao.execute(
                    "DELETE FROM sige_configuracoes WHERE chave=?",
                    (chave,),
                )
            else:
                conexao.execute(
                    "INSERT OR REPLACE INTO sige_configuracoes (chave, valor) "
                    "VALUES (?, ?)",
                    (chave, str(valor)),
                )


def carregar_mapeamentos_adversarios(
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> dict[str, dict[str, str]]:
    """Lê os vínculos explícitos entre nomes de scrim e IDs oficiais VLR.gg."""
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return {}
    with sqlite3.connect(caminho) as conexao:
        existe = conexao.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='sige_mapeamentos_adversarios'"
        ).fetchone()
        if existe is None:
            return {}
        linhas = conexao.execute(
            "SELECT adversario, team_id, team_name "
            "FROM sige_mapeamentos_adversarios"
        ).fetchall()
    return {
        adversario: {"id": team_id, "name": team_name}
        for adversario, team_id, team_name in linhas
    }


def salvar_mapeamento_adversario(
    adversario: str,
    equipe: dict,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> None:
    """Salva o ID escolhido pelo usuário; não associa nomes automaticamente."""
    nome = str(adversario).strip()
    team_id = str(equipe.get("id", "")).strip()
    team_name = str(equipe.get("name", "")).strip()
    if not nome or not team_id.isdigit() or not team_name:
        raise ValueError("Informe o adversário e selecione uma equipe válida da API.")
    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        conexao.execute(
            "CREATE TABLE IF NOT EXISTS sige_mapeamentos_adversarios "
            "(adversario TEXT PRIMARY KEY, team_id TEXT NOT NULL, "
            "team_name TEXT NOT NULL)"
        )
        conexao.execute(
            "INSERT OR REPLACE INTO sige_mapeamentos_adversarios "
            "(adversario, team_id, team_name) VALUES (?, ?, ?)",
            (nome, team_id, team_name),
        )


def _coletar_dados_adversarios(
    scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
) -> tuple[dict[str, pd.DataFrame], dict[str, tuple[str, pd.DataFrame]], list[str]]:
    """Busca o histórico recente e estatísticas oficiais dos adversários mapeados."""
    preparadas = preparar_scrims(scrims, apelidos)
    elegiveis = preparadas.loc[
        preparadas["placar_valido"] & ~preparadas["duplicado"]
    ]
    nomes = list(elegiveis["adversario_padronizado"].dropna().unique())
    mapeamentos = carregar_mapeamentos_adversarios()
    historicos = {}
    estatisticas = {}
    sem_mapeamento = []
    for adversario in nomes:
        equipe = mapeamentos.get(adversario)
        if equipe is None:
            sem_mapeamento.append(adversario)
            continue
        historico, usou_snapshot = requisitar_segmentos_com_snapshot(
            API_BASE_URL,
            f"/v2/team/{equipe['id']}/matches",
            f"oponente_partidas_{equipe['id']}",
            (("page", "1"),),
        )
        if usou_snapshot:
            st.warning(f"Usando histórico salvo da API para {adversario}.")
        mapas, usou_snapshot = requisitar_segmentos_com_snapshot(
            API_BASE_URL,
            f"/v2/team/{equipe['id']}/stats",
            f"oponente_stats_{equipe['id']}",
        )
        if usou_snapshot:
            st.warning(f"Usando estatísticas salvas da API para {adversario}.")
        historicos[adversario] = pd.DataFrame(
            historico, columns=None if historico else ["match_id", "date", "result"]
        )
        estatisticas[adversario] = (
            equipe["id"],
            pd.DataFrame(mapas, columns=None if mapas else ["map", "games"]),
        )
    return historicos, estatisticas, sem_mapeamento


def _atualizar_resumos_scrims(
    scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
) -> dict[str, pd.DataFrame]:
    minimo_amostra = carregar_minimo_amostra()
    historicos, estatisticas, sem_mapeamento = _coletar_dados_adversarios(
        scrims, apelidos
    )
    if sem_mapeamento:
        st.warning(
            "I08/I09 não foram calculados para adversários sem vínculo com uma "
            "equipe VLR.gg: " + ", ".join(sem_mapeamento)
        )
    adversarios = (
        preparar_scrims(scrims, apelidos)
        .loc[lambda dados: dados["placar_valido"] & ~dados["duplicado"]]
        ["adversario_padronizado"]
        .dropna()
        .astype(str)
        .drop_duplicates()
        .tolist()
    )
    noticias_adversarios = None
    if adversarios:
        try:
            noticias_api, usou_snapshot = requisitar_segmentos_com_snapshot(
                API_BASE_URL,
                "/v2/news",
                "noticias",
            )
            if usou_snapshot:
                st.warning("API de notícias indisponível; usando o snapshot salvo.")
        except (requests.RequestException, ValueError, RuntimeError) as erro:
            st.warning(f"I11 não foi atualizado porque notícias estão indisponíveis: {erro}")
        else:
            noticias_adversarios = {
                adversario: pd.DataFrame(
                    noticias_api,
                    columns=(
                        None
                        if noticias_api
                        else ["title", "description", "date", "url_path"]
                    ),
                )
                for adversario in adversarios
            }
    equipe = carregar_equipe_referencia()
    if equipe is None:
        rankings = None
    else:
        ranking_dados, usou_snapshot = requisitar_segmentos_com_snapshot(
            API_BASE_URL,
            "/v2/rankings",
            "rankings_br",
            (("region", "br"),),
        )
        if usou_snapshot:
            st.warning("API de rankings indisponível; usando o snapshot salvo.")
        rankings = pd.DataFrame(ranking_dados)
    return atualizar_resumos_sqlite(
        scrims,
        apelidos,
        minimo_amostra=minimo_amostra,
        rankings=rankings,
        equipe_referencia=equipe["name"] if equipe else None,
        historicos_adversarios=historicos,
        estatisticas_adversarios=estatisticas,
        noticias_adversarios=noticias_adversarios,
    )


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
    if coluna_ids not in resumo.columns:
        return
    if "origens_json" in resumo.columns:
        escolhas_api: dict[str, int] = {}
        for indice, linha in resumo.iterrows():
            dimensoes = [
                str(linha[coluna])
                for coluna in ("adversario", "mapa")
                if coluna in linha.index and pd.notna(linha[coluna])
            ]
            rotulo = " · ".join(dimensoes) or f"Registro {indice + 1}"
            if rotulo in escolhas_api:
                rotulo = f"{rotulo} ({indice + 1})"
            escolhas_api[rotulo] = indice
        if not escolhas_api:
            return
        selecionado = st.selectbox(
            f"Ver dados oficiais de origem — {titulo}",
            options=list(escolhas_api),
            key=f"origens-api-{titulo}",
        )
        valor = resumo.loc[escolhas_api[selecionado], "origens_json"]
        try:
            dados_origem = json.loads(valor) if isinstance(valor, str) else valor
        except json.JSONDecodeError as erro:
            raise ValueError("Os dados oficiais de origem não são JSON válido.") from erro
        st.json(dados_origem)
        return
    if scrims is None or scrims.empty:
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
        colunas_ids = [
            coluna
            for coluna in resumo
            if coluna.startswith("ids_") or coluna == "origens_json"
        ]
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
                "forma_pct": "Forma recente (%)",
                "eventos": "Eventos",
                "partidas_consideradas": "Partidas consideradas",
                "partidas": "Partidas",
                "noticias_7_dias": "Notícias nos últimos 7 dias",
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


def importar_scrims_csv(
    conteudo: bytes,
    caminho: str | Path = CAMINHO_SCRIMS,
    caminho_apelidos: str | Path = CAMINHO_APELIDOS,
) -> pd.DataFrame:
    """Valida e incorpora scrims de um CSV sem sobrescrever IDs existentes."""
    novos = pd.read_csv(io.BytesIO(conteudo))
    apelidos = (
        pd.read_csv(caminho_apelidos)
        if Path(caminho_apelidos).is_file()
        else None
    )
    preparar_scrims(novos, apelidos)

    destino = Path(caminho)
    if destino.is_file():
        existentes = pd.read_csv(destino)
        preparar_scrims(existentes, apelidos)
        ids_existentes = set(existentes["id_scrim"].astype(str))
        ids_novos = set(novos["id_scrim"].astype(str))
        conflitos = sorted(ids_existentes.intersection(ids_novos))
        if conflitos:
            raise ValueError(
                "O CSV contém IDs de scrim já cadastrados: "
                + ", ".join(conflitos)
            )
        combinados = pd.concat([existentes, novos], ignore_index=True, sort=False)
    else:
        combinados = novos

    destino.parent.mkdir(parents=True, exist_ok=True)
    combinados.to_csv(destino, index=False, encoding="utf-8")
    return combinados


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
    base_url: str, player_id: str, limite: int | None
) -> list[dict]:
    """Busca detalhes recentes ou todo o histórico paginado do jogador."""
    if limite is not None and limite < 1:
        raise ValueError("O limite de partidas deve ser positivo.")

    ids: list[str] = []
    vistos: set[str] = set()
    for pagina in range(1, MAX_PAGINAS_HISTORICO_JOGADOR + 1):
        partidas = _requisitar_com_retentativa_limite(
            base_url,
            f"/v2/player/{player_id}/matches",
            (("page", str(pagina)),),
        )
        if not partidas:
            break
        for partida in partidas:
            match_id = str(partida.get("match_id") or "").strip()
            if match_id.isdigit() and match_id not in vistos:
                vistos.add(match_id)
                ids.append(match_id)
                if limite is not None and len(ids) >= limite:
                    break
        if limite is not None and len(ids) >= limite:
            break
    if not ids:
        return []

    detalhes = []
    for match_id in ids:
        registros = _requisitar_com_retentativa_limite(
            base_url,
            f"/v2/match/{match_id}/details",
            (("include", "maps,teams"),),
        )
        if registros:
            detalhes.append(registros[0])
    return detalhes


def carregar_hs_total_jogador(base_url: str, player_id: str) -> float | None:
    """Busca o HS% agregado direto da tabela oficial de estatísticas."""
    segmentos = _requisitar_com_retentativa_limite(
        base_url,
        "/v2/stats",
        (
            ("region", "all"),
            ("timespan", "all"),
            ("min_rounds", "0"),
            ("min_rating", "0"),
        ),
    )
    jogador = next(
        (
            registro
            for registro in segmentos
            if str(registro.get("player_id") or "").strip() == player_id
        ),
        None,
    )
    return _numero(jogador.get("headshot_percentage")) if jogador else None


def carregar_logs_detalhes_partidas(
    base_url: str,
    detalhes: list[dict],
) -> list[dict]:
    """Busca os logs de cada mapa incluído na amostra de partidas analisada."""
    logs: list[dict] = []
    for detalhe in detalhes:
        match_id = str(detalhe.get("match_id") or "").strip()
        mapas = detalhe.get("maps")
        if not isinstance(mapas, list) or not mapas:
            continue
        if not match_id:
            raise ValueError("A API não retornou o ID da partida para consultar os logs.")
        for mapa in mapas:
            if not isinstance(mapa, dict):
                raise ValueError("A API retornou um mapa em formato inválido.")
            game_id = str(mapa.get("game_id") or "").strip()
            if not game_id:
                raise ValueError(
                    "A API não retornou o ID do mapa; atualize a vlrggapi "
                    "para consultar estatísticas por arma."
                )
            logs.extend(
                _requisitar_com_retentativa_limite(
                    base_url,
                    f"/v2/match/{match_id}/logs",
                    (("game_id", game_id),),
                )
            )
    return logs


def preparar_estatisticas_armas(logs: object, apelido: object) -> pd.DataFrame:
    """Conta abates e mortes por fonte de eliminação nos logs oficiais."""
    colunas = ["Arma/fonte", "Abates", "Mortes"]
    if not isinstance(logs, list):
        raise ValueError("A API não retornou logs de partidas válidos.")
    nome = str(apelido or "").strip().casefold()
    if not nome:
        return pd.DataFrame(columns=colunas)

    acumulado: dict[str, dict[str, int]] = {}
    for segmento in logs:
        if not isinstance(segmento, dict):
            continue
        rounds = segmento.get("rounds")
        if not isinstance(rounds, list):
            continue
        for round_data in rounds:
            if not isinstance(round_data, dict):
                continue
            eventos = round_data.get("events")
            if not isinstance(eventos, list):
                continue
            for evento in eventos:
                if not isinstance(evento, dict) or evento.get("type") != "kill":
                    continue
                fonte = str(evento.get("source") or "").strip()
                if not fonte:
                    continue
                linha = acumulado.setdefault(fonte, {"Abates": 0, "Mortes": 0})
                if str(evento.get("player") or "").strip().casefold() == nome:
                    linha["Abates"] += 1
                if str(evento.get("victim") or "").strip().casefold() == nome:
                    linha["Mortes"] += 1

    linhas = [
        {"Arma/fonte": fonte, **valores}
        for fonte, valores in acumulado.items()
    ]
    linhas.sort(key=lambda linha: (-linha["Abates"], -linha["Mortes"], linha["Arma/fonte"]))
    return pd.DataFrame(linhas, columns=colunas)


def _requisitar_com_retentativa_limite(
    base_url: str,
    rota: str,
    parametros: tuple[tuple[str, str], ...] = (),
) -> list[dict]:
    """Espera o Retry-After da API quando o limite de chamadas é atingido."""
    while True:
        try:
            return requisitar_segmentos(base_url, rota, parametros)
        except requests.HTTPError as erro:
            resposta = erro.response
            if resposta is None or resposta.status_code != 429:
                raise
            try:
                espera = int(resposta.headers.get("Retry-After", "60"))
            except ValueError:
                espera = 60
            time.sleep(max(espera, 1))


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
    """Ao alternar a navegação principal, encerra a ficha aberta."""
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
    try:
        hs_total = carregar_hs_total_jogador(API_BASE_URL, player_id)
    except (requests.RequestException, ValueError) as erro:
        hs_total = None
        st.warning(f"Não foi possível carregar o HS% total do jogador: {erro}")
    metricas = st.columns(6)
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
    metricas[5].metric(
        "HS total",
        f"{hs_total:.1f}%" if hs_total is not None else "—",
    )

    agentes = perfil.get("agent_stats")
    agentes = agentes if isinstance(agentes, list) else []
    try:
        catalogo_agentes = carregar_agentes_valorant() if agentes else []
    except (requests.RequestException, ValueError) as erro:
        st.warning(f"Não foi possível carregar as imagens dos agentes: {erro}")
        catalogo_agentes = []

    if resumo["top_agentes"]:
        st.markdown("**Agentes mais jogados**")
        colunas = st.columns(len(resumo["top_agentes"]))
        for coluna, agente in zip(colunas, resumo["top_agentes"]):
            foto = url_agente(agente["agente"], catalogo_agentes)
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
        options=[5, 10, 20, 50, "Todas"],
        index=0,
        key=f"amostra-mapas-{player_id}",
    )
    limite = None if amostra == "Todas" else int(amostra)
    if limite is None:
        st.caption(
            "Inclui todo o histórico disponível, até o limite de 100 páginas da API. "
            "A análise pode demorar para jogadores com muitas partidas."
        )
    detalhes: list[dict] = []
    try:
        texto_carregamento = (
            "Analisando todas as partidas..."
            if limite is None
            else f"Analisando as últimas {limite} partidas..."
        )
        with st.spinner(texto_carregamento):
            detalhes = carregar_detalhes_partidas(
                API_BASE_URL, player_id, limite
            )
            tabela_mapas = preparar_desempenho_mapas(detalhes, nome)
    except (requests.RequestException, ValueError) as erro:
        st.error(f"Não foi possível analisar os mapas: {erro}")
        tabela_mapas = pd.DataFrame()
    else:
        if limite is not None and detalhes and len(detalhes) < limite:
            st.caption(
                f"Amostra parcial: {len(detalhes)} de {limite} "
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

    st.subheader("Estatísticas por arma")
    st.caption(
        "Abates e mortes agrupados pela arma ou habilidade registrada como fonte "
        "de eliminação nos logs das partidas analisadas acima. A comparação usa "
        "o apelido atual do jogador."
    )
    chave_armas = f"estatisticas-armas-{player_id}-{amostra}"
    if st.button(
        "Carregar estatísticas por arma",
        key=f"carregar-armas-{player_id}-{amostra}",
        disabled=not detalhes,
    ):
        st.session_state.pop(chave_armas, None)
        try:
            with st.spinner("Consultando os logs das partidas analisadas..."):
                logs = carregar_logs_detalhes_partidas(API_BASE_URL, detalhes)
                tabela_armas = preparar_estatisticas_armas(logs, nome)
        except (requests.RequestException, ValueError) as erro:
            st.error(f"Não foi possível carregar as estatísticas por arma: {erro}")
        else:
            st.session_state[chave_armas] = tabela_armas.to_dict("records")

    registros_armas = st.session_state.get(chave_armas)
    if registros_armas is not None:
        tabela_armas = pd.DataFrame(
            registros_armas,
            columns=["Arma/fonte", "Abates", "Mortes"],
        )
        if tabela_armas.empty:
            st.info("Os logs consultados não trouxeram abates com fonte identificada.")
        else:
            st.dataframe(tabela_armas, use_container_width=True, hide_index=True)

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
                0,
                "Foto",
                tabela_agentes["Agente"].map(
                    lambda nome_agente: url_agente(nome_agente, catalogo_agentes)
                ),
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


def _aplicar_filtros_resumo(
    tabela: pd.DataFrame,
    filtros: dict[str, object],
) -> pd.DataFrame:
    """Aplica dimensões disponíveis sem inventar colunas nos resumos."""
    resultado = tabela.copy()
    for chave, coluna in (
        ("mapa", "mapa"),
        ("adversario", "adversario"),
        ("agente", "agente"),
    ):
        valor = filtros.get(chave)
        if valor and coluna in resultado.columns:
            resultado = resultado.loc[
                resultado[coluna].astype(str).str.strip().str.casefold()
                == str(valor).strip().casefold()
            ]
    lado = filtros.get("lado_inicial")
    if lado and "lado_inicial" in resultado.columns:
        resultado = resultado.loc[
            resultado["lado_inicial"].astype(str).str.strip().str.casefold()
            == str(lado).strip().casefold()
        ]

    inicio = pd.Timestamp(filtros["data_inicio"])
    fim = pd.Timestamp(filtros["data_fim"]) + pd.Timedelta(days=1)
    if {"periodo_inicio", "periodo_fim"}.issubset(resultado.columns):
        data_inicio = pd.to_datetime(resultado["periodo_inicio"], errors="coerce")
        data_fim = pd.to_datetime(resultado["periodo_fim"], errors="coerce")
        resultado = resultado.loc[(data_inicio < fim) & (data_fim >= inicio)]
    return resultado.copy()


@st.cache_data(ttl=300, show_spinner=False)
def _calcular_resumos_filtrados_cache(
    scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
    data_inicio: date,
    data_fim: date,
    minimo_amostra: int,
    mapa: str | None,
    adversario: str | None,
    agente: str | None,
    lado_inicial: str | None,
) -> dict[str, pd.DataFrame]:
    """Evita recalcular filtros idênticos a cada rerun do Streamlit."""
    return calcular_resumos_filtrados(
        scrims,
        apelidos,
        data_inicio,
        data_fim,
        minimo_amostra,
        mapa,
        adversario,
        agente,
        lado_inicial,
    )


def _renderizar_filtros_combinados(
    scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
    resumos: dict[str, pd.DataFrame],
    minimo_amostra: int,
) -> tuple[dict[str, pd.DataFrame], dict[str, object]]:
    """Filtra os KPIs por período e dimensões com origem nos scrims reais."""
    hoje = date.today()
    padrao = {
        "data_inicio": hoje - timedelta(days=29),
        "data_fim": hoje,
        "mapa": None,
        "adversario": None,
        "agente": None,
        "lado_inicial": None,
    }
    filtros = st.session_state.get("filtros-combinados-scrims", padrao)
    preparados = preparar_scrims(scrims, apelidos)
    mapas = sorted(preparados["mapa"].dropna().astype(str).unique())
    adversarios = sorted(
        preparados["adversario_padronizado"].dropna().astype(str).unique()
    )
    agentes = sorted(
        {
            agente.strip()
            for lista in preparados["agentes"].astype("string").fillna("")
            for agente in lista.split(";")
            if agente.strip()
        }
    )
    lados = sorted(
        preparados["lado_inicial"].dropna().astype(str).unique()
    )
    with st.expander("Filtros combinados"):
        with st.form("form-filtros-combinados-scrims"):
            periodo = st.date_input(
                "Período",
                value=(filtros["data_inicio"], filtros["data_fim"]),
                key="periodo-filtro-combinado-scrims",
            )
            colunas = st.columns(4)
            opcoes = (
                ("mapa", "Mapa", mapas),
                ("adversario", "Adversário", adversarios),
                ("agente", "Agente", agentes),
                ("lado_inicial", "Lado inicial", lados),
            )
            escolhas = {}
            for coluna, (chave, rotulo, valores) in zip(colunas, opcoes):
                valores_opcao = ["Todos", *valores]
                atual = filtros.get(chave)
                indice = valores_opcao.index(atual) if atual in valores_opcao else 0
                escolhas[chave] = coluna.selectbox(
                    rotulo,
                    valores_opcao,
                    index=indice,
                    key=f"filtro-combinado-{chave}",
                )
            aplicar = st.form_submit_button("Aplicar filtros")
        if aplicar:
            if not isinstance(periodo, (tuple, list)) or len(periodo) != 2:
                st.error("Selecione uma data inicial e final para o período.")
                return resumos, filtros
            if periodo[0] > periodo[1]:
                st.error("A data inicial precisa ser anterior ou igual à final.")
                return resumos, filtros
            st.session_state["filtros-combinados-scrims"] = {
                "data_inicio": periodo[0],
                "data_fim": periodo[1],
                **{
                    chave: None if valor == "Todos" else valor
                    for chave, valor in escolhas.items()
                },
            }
            st.rerun()

    filtros = st.session_state.get("filtros-combinados-scrims", padrao)
    padrao_ativo = (
        filtros["data_inicio"] == padrao["data_inicio"]
        and filtros["data_fim"] == padrao["data_fim"]
        and all(filtros.get(chave) is None for chave in ("mapa", "adversario", "agente", "lado_inicial"))
    )
    resumos_filtrados = dict(resumos)
    if not padrao_ativo:
        try:
            resumos_filtrados.update(
                _calcular_resumos_filtrados_cache(
                    scrims,
                    apelidos,
                    filtros["data_inicio"],
                    filtros["data_fim"],
                    minimo_amostra,
                    mapa=filtros.get("mapa"),
                    adversario=filtros.get("adversario"),
                    agente=filtros.get("agente"),
                    lado_inicial=filtros.get("lado_inicial"),
                )
            )
        except (KeyError, TypeError, ValueError) as erro:
            st.error(f"Não foi possível aplicar os filtros locais: {erro}")
            return resumos, filtros

        try:
            equipe_referencia = carregar_equipe_referencia()
            if equipe_referencia:
                rankings = pd.DataFrame(carregar_snapshot_segmentos("rankings_br"))
                fim_exclusivo = (
                    pd.Timestamp(filtros["data_fim"]) + pd.Timedelta(days=1)
                )
                dados_ate_fim = preparados.loc[
                    preparados["data_hora"] < fim_exclusivo, scrims.columns
                ]
                dias = (
                    pd.Timestamp(filtros["data_fim"])
                    - pd.Timestamp(filtros["data_inicio"])
                ).days + 1
                resumos_filtrados["resumo_i07"] = (
                    calcular_i07_aproveitamento_contra_superior(
                        dados_ate_fim,
                        rankings,
                        equipe_referencia["name"],
                        periodo_dias=dias,
                        minimo_amostra=minimo_amostra,
                        data_fim=fim_exclusivo,
                        apelidos=apelidos,
                    )
                )
        except (OSError, sqlite3.Error, ValueError) as erro:
            resumos_filtrados["resumo_i07"] = pd.DataFrame()
            st.warning(
                "I07 não pôde ser recalculado para esse período; "
                f"verifique a equipe e o snapshot de ranking ({erro})."
            )

    for nome, tabela in tuple(resumos_filtrados.items()):
        if nome.startswith("resumo_i"):
            resumos_filtrados[nome] = _aplicar_filtros_resumo(tabela, filtros)
    return resumos_filtrados, filtros


def _renderizar_downloads_relatorio(
    identificador: str,
    relatorio: dict[str, pd.DataFrame],
) -> None:
    colunas = st.columns(2)
    colunas[0].download_button(
        "Baixar CSV",
        data=serializar_relatorio_csv(relatorio),
        file_name=f"{identificador}.csv",
        mime="text/csv",
        key=f"baixar-{identificador}-csv",
    )
    colunas[1].download_button(
        "Baixar JSON",
        data=serializar_relatorio_json(relatorio),
        file_name=f"{identificador}.json",
        mime="application/json",
        key=f"baixar-{identificador}-json",
    )


def _renderizar_relatorios(
    resumos: dict[str, pd.DataFrame],
    scrims: pd.DataFrame,
    apelidos: pd.DataFrame | None,
    meta_aproveitamento_pct: float | None,
    minimo_amostra: int,
) -> None:
    """Exibe R1–R3, as exportações abertas e a simulação de uma vitória."""
    aba_r1, aba_r2, aba_r3 = st.tabs(
        ["R1 · Semanal", "R2 · Adversário", "R3 · Pré-campeonato"]
    )
    with aba_r1:
        relatorio = gerar_relatorio_semanal(
            resumos,
            meta_aproveitamento_pct,
            minimo_amostra,
        )
        for secao, tabela in relatorio.items():
            st.caption(secao.replace("_", " ").capitalize())
            st.dataframe(tabela, use_container_width=True, hide_index=True)
        _renderizar_downloads_relatorio("relatorio_semanal_r1", relatorio)
    adversarios = []
    if not scrims.empty and "adversario" in scrims.columns:
        adversarios = sorted(
                preparar_scrims(scrims, apelidos)["adversario_padronizado"]
                .dropna()
                .astype(str)
                .str.strip()
                .unique()
        )
    if not adversarios:
        adversarios = sorted(
            {
                str(adversario)
                for nome in ("resumo_i08", "resumo_i09", "resumo_i11")
                for adversario in resumos.get(nome, pd.DataFrame())
                .get("adversario", pd.Series(dtype=str))
                .dropna()
                .tolist()
            }
        )
    with aba_r2:
        if not adversarios:
            st.info("Cadastre ou vincule um adversário para gerar a ficha R2.")
        else:
            selecionado = st.selectbox(
                "Adversário",
                adversarios,
                key="adversario-relatorio-r2",
            )
            nome_oficial = None
            ranking_dados = pd.DataFrame(columns=["rank", "team"])
            try:
                mapeamento = carregar_mapeamentos_adversarios().get(selecionado)
                nome_oficial = mapeamento["name"] if mapeamento else None
                ranking_dados = pd.DataFrame(
                    carregar_snapshot_segmentos("rankings_br")
                )
            except (OSError, sqlite3.Error, ValueError) as erro:
                st.warning(f"Ranking indisponível para a ficha do adversário: {erro}")
            relatorio = gerar_ficha_adversario(
                selecionado,
                resumos,
                scrims,
                ranking_dados,
                nome_oficial,
                apelidos,
            )
            if relatorio["ranking_oficial"].empty:
                st.info("Não há posição desse adversário no snapshot de ranking salvo.")
            for secao, tabela in relatorio.items():
                st.caption(secao.replace("_", " ").capitalize())
                st.dataframe(tabela, use_container_width=True, hide_index=True)
            _renderizar_downloads_relatorio("ficha_adversario_r2", relatorio)

    with aba_r3:
        if not adversarios:
            st.info("Cadastre ou vincule um adversário para gerar o relatório R3.")
        else:
            selecionado = st.selectbox(
                "Adversário do campeonato",
                adversarios,
                key="adversario-relatorio-r3",
            )
            tabela_r3 = gerar_relatorio_pre_campeonato(selecionado, resumos)
            st.dataframe(tabela_r3, use_container_width=True, hide_index=True)
            relatorio = {"mapas_recomendados": tabela_r3}
            _renderizar_downloads_relatorio("relatorio_pre_campeonato_r3", relatorio)
            if not tabela_r3.empty:
                mapas = tabela_r3["mapa"].astype(str).tolist()
                mapa = st.selectbox("Simular uma vitória em", mapas, key="mapa-simulacao")
                linha = tabela_r3.loc[tabela_r3["mapa"].astype(str).eq(mapa)].iloc[0]
                simulacao = simular_vitoria_adicional(
                    int(linha.get("scrims", 0)),
                    int(linha.get("vitorias", 0)),
                )
                colunas = st.columns(3)
                colunas[0].metric(
                    "Aproveitamento atual",
                    f"{simulacao['aproveitamento_atual_pct']:.1f}%",
                )
                colunas[1].metric(
                    "Após mais uma vitória",
                    f"{simulacao['aproveitamento_projetado_pct']:.1f}%",
                )
                colunas[2].metric(
                    "Variação projetada",
                    f"{simulacao['variacao_pp']:+.1f} p.p.",
                )


def _renderizar_scrims() -> None:
    st.header("Scrims")
    st.caption("Cadastre treinos e consulte os indicadores sem precisar selecionar uma equipe.")
    try:
        time_ficticio = carregar_time_ficticio()
    except (OSError, sqlite3.Error) as erro:
        time_ficticio = {"nome": "", "jogadores": []}
        st.error(f"Não foi possível carregar o time fictício: {erro}")

    with st.expander("Criar time fictício e cadastrar jogadores"):
        with st.form("form-time-ficticio"):
            nome_time = st.text_input(
                "Nome do time fictício",
                value=time_ficticio["nome"],
                key="nome-time-ficticio",
            )
            texto_jogadores = st.text_area(
                "Jogadores do elenco (um nome por linha)",
                value="\n".join(time_ficticio["jogadores"]),
                key="jogadores-time-ficticio",
            )
            salvar_time = st.form_submit_button("Salvar time e elenco")
        if salvar_time:
            try:
                salvar_time_ficticio(
                    nome_time,
                    texto_jogadores.splitlines(),
                )
            except (OSError, sqlite3.Error, ValueError) as erro:
                st.error(f"Não foi possível salvar o time fictício: {erro}")
            else:
                st.success("Time fictício e elenco salvos.")
                st.rerun()
        if time_ficticio["nome"]:
            st.caption(
                f"Elenco ativo: {time_ficticio['nome']} · "
                f"{len(time_ficticio['jogadores'])} jogador(es)."
            )

    with st.expander("Equipe de referência para o indicador I07"):
        try:
            equipe_referencia = carregar_equipe_referencia()
        except (OSError, sqlite3.Error, ValueError) as erro:
            equipe_referencia = None
            st.error(f"Não foi possível ler a equipe de referência: {erro}")
        if equipe_referencia:
            st.caption(
                f"Equipe atual: {equipe_referencia['name']} "
                f"(ID VLR.gg {equipe_referencia['id']})."
            )
        consulta_equipe = st.text_input(
            "Buscar equipe no VLR.gg",
            key="consulta-equipe-referencia-i07",
        )
        if st.button(
            "Buscar equipe de referência",
            key="buscar-equipe-referencia-i07",
            disabled=len(consulta_equipe.strip()) < 2,
        ):
            try:
                st.session_state["equipes-referencia-i07"] = buscar_equipes(
                    API_BASE_URL, consulta_equipe
                )
            except (requests.RequestException, ValueError) as erro:
                st.error(f"Não foi possível buscar a equipe: {erro}")
        equipes_referencia = st.session_state.get("equipes-referencia-i07", [])
        if equipes_referencia:
            escolhida = st.selectbox(
                "Selecione a equipe correta",
                equipes_referencia,
                format_func=formatar_identidade_equipe,
                key="selecionar-equipe-referencia-i07",
            )
            if st.button("Salvar como equipe de referência", key="salvar-equipe-referencia-i07"):
                try:
                    salvar_equipe_referencia(escolhida)
                except (OSError, sqlite3.Error, ValueError) as erro:
                    st.error(f"Não foi possível salvar a equipe: {erro}")
                else:
                    st.success("Equipe de referência salva.")
                    st.rerun()

    minimo_salvo = 5
    try:
        minimo_salvo = carregar_minimo_amostra()
    except (OSError, sqlite3.Error, ValueError) as erro:
        st.error(f"Não foi possível carregar o mínimo de amostra: {erro}")
    with st.expander("Configuração do mínimo de amostra"):
        minimo_novo = st.number_input(
            "Scrims mínimos para sinalizar amostra suficiente",
            min_value=1,
            value=minimo_salvo,
            step=1,
            key="minimo-amostra-scrims",
        )
        if st.button("Salvar mínimo de amostra", key="salvar-minimo-amostra"):
            try:
                salvar_minimo_amostra(int(minimo_novo))
            except (OSError, sqlite3.Error, ValueError) as erro:
                st.error(f"Não foi possível salvar o mínimo: {erro}")
            else:
                st.success("Mínimo de amostra atualizado.")

    metas_alertas: dict[str, float | int | None] = {
        "meta_aproveitamento_pct": None,
        "minimo_sequencia_vitorias": None,
    }
    try:
        metas_alertas = carregar_metas_alertas()
    except (OSError, sqlite3.Error, ValueError) as erro:
        st.error(f"Não foi possível carregar as metas de alertas: {erro}")
    with st.expander("Metas e limites dos alertas"):
        st.caption(
            "As metas ficam vazias até serem definidas. A1 usa a meta de "
            "aproveitamento e o mínimo de amostra; A3 usa o limite configurado."
        )
        meta_atual = metas_alertas["meta_aproveitamento_pct"]
        sequencia_atual = metas_alertas["minimo_sequencia_vitorias"]
        meta_texto = st.text_input(
            "Meta de aproveitamento por mapa (%)",
            value="" if meta_atual is None else str(meta_atual),
            key="meta-aproveitamento-configuravel",
        )
        sequencia_texto = st.text_input(
            "Vitórias consecutivas para alertar (A3)",
            value="" if sequencia_atual is None else str(sequencia_atual),
            key="sequencia-alerta-configuravel",
        )
        if st.button("Salvar metas e limites", key="salvar-metas-alertas"):
            try:
                meta_nova = float(meta_texto) if meta_texto.strip() else None
                sequencia_nova = (
                    int(sequencia_texto) if sequencia_texto.strip() else None
                )
                salvar_metas_alertas(meta_nova, sequencia_nova)
            except (OSError, sqlite3.Error, ValueError) as erro:
                st.error(f"Não foi possível salvar as metas: {erro}")
            else:
                st.success("Metas e limites dos alertas atualizados.")
                st.rerun()

    st.subheader("Cadastrar scrim")
    st.caption(
        "Registre aqui o resultado do treino por mapa. O SIGE salva os dados em "
        "data/raw/scrims.csv e atualiza os indicadores locais."
    )
    with st.expander("Importar scrims de um CSV"):
        arquivo_scrims = st.file_uploader(
            "Selecione um CSV com os campos do modelo de scrims",
            type=["csv"],
            key="importar-scrims-csv",
        )
        if arquivo_scrims and st.button(
            "Validar e importar", key="confirmar-importacao-scrims"
        ):
            try:
                combinados = importar_scrims_csv(arquivo_scrims.getvalue())
                apelidos_importacao = (
                    pd.read_csv(CAMINHO_APELIDOS)
                    if CAMINHO_APELIDOS.is_file()
                    else None
                )
                _atualizar_resumos_scrims(combinados, apelidos_importacao)
            except (
                OSError,
                UnicodeDecodeError,
                pd.errors.EmptyDataError,
                pd.errors.ParserError,
                requests.RequestException,
                RuntimeError,
                sqlite3.Error,
                ValueError,
            ) as erro:
                st.error(f"Não foi possível importar o CSV: {erro}")
            else:
                st.success(
                    f"{len(combinados)} scrim(ns) salvas; auditoria e indicadores atualizados."
                )
                st.rerun()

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
            mapa_scrim = st.selectbox("Mapa", MAPAS_DISPONIVEIS)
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
        estatisticas_jogadores = []
        if time_ficticio["jogadores"]:
            st.markdown("### Estatísticas individuais do nosso time (por mapa)")
            for jogador in time_ficticio["jogadores"]:
                chave_jogador = hashlib.sha1(
                    jogador.encode("utf-8")
                ).hexdigest()[:10]
                st.caption(f"**{jogador}**")
                abates_col, mortes_col, hs_col = st.columns(3)
                estatisticas_jogadores.append(
                    {
                        "jogador": jogador,
                        "abates": abates_col.number_input(
                            f"Abates · {jogador}",
                            min_value=0,
                            value=0,
                            step=1,
                            key=f"scrim-abates-{chave_jogador}",
                        ),
                        "mortes": mortes_col.number_input(
                            f"Mortes · {jogador}",
                            min_value=0,
                            value=0,
                            step=1,
                            key=f"scrim-mortes-{chave_jogador}",
                        ),
                        "hs_pct": hs_col.number_input(
                            f"HS% · {jogador}",
                            min_value=0.0,
                            max_value=100.0,
                            value=0.0,
                            step=0.1,
                            key=f"scrim-hs-{chave_jogador}",
                        ),
                    }
                )
        else:
            st.info("Cadastre o time fictício e o elenco para registrar estatísticas individuais.")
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
                if estatisticas_jogadores:
                    salvar_estatisticas_scrim(
                        registro["id_scrim"],
                        estatisticas_jogadores,
                    )
                apelidos_salvos = pd.read_csv(CAMINHO_APELIDOS) if CAMINHO_APELIDOS.is_file() else None
                _atualizar_resumos_scrims(scrims_salvas, apelidos_salvos)
            except (OSError, UnicodeDecodeError, pd.errors.ParserError, requests.RequestException, RuntimeError, sqlite3.Error, ValueError) as erro:
                st.error(f"Não foi possível salvar a scrim: {erro}")
            else:
                st.success("Scrim salva no CSV e indicadores atualizados.")
                st.rerun()

    st.divider()
    st.subheader("Desempenho em scrims")
    st.caption(
        f"Últimos 30 dias · amostra suficiente a partir de {minimo_salvo} scrims."
    )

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

    if scrims is not None and not scrims.empty:
        with st.expander("Consultar estatísticas individuais do time fictício"):
            registros_scrim = scrims.sort_values(
                "data_hora", ascending=False
            ).to_dict("records")
            opcoes_scrim = {
                str(registro["id_scrim"]): (
                    f"{registro['data_hora']} · {registro['mapa']} · "
                    f"{registro['adversario']}"
                )
                for registro in registros_scrim
            }
            id_escolhido = st.selectbox(
                "Scrim/mapa",
                list(opcoes_scrim),
                format_func=opcoes_scrim.get,
                key="consultar-estatisticas-jogador-scrim",
            )
            try:
                estatisticas_salvas = carregar_estatisticas_scrim(id_escolhido)
            except (OSError, sqlite3.Error) as erro:
                st.error(f"Não foi possível carregar as estatísticas individuais: {erro}")
            else:
                if estatisticas_salvas:
                    st.dataframe(
                        pd.DataFrame(estatisticas_salvas),
                        use_container_width=True,
                        hide_index=True,
                        column_config={
                            "HS (%)": st.column_config.NumberColumn(format="%.1f%%")
                        },
                    )
                else:
                    st.info("Ainda não há estatísticas individuais salvas para este mapa.")

    if scrims is not None and not scrims.empty:
        try:
            adversarios = (
                preparar_scrims(scrims, apelidos)["adversario_padronizado"]
                .dropna()
                .astype(str)
                .drop_duplicates()
                .tolist()
            )
            mapeamentos = carregar_mapeamentos_adversarios()
        except (OSError, sqlite3.Error, ValueError) as erro:
            adversarios = []
            mapeamentos = {}
            st.error(f"Não foi possível carregar os vínculos de adversários: {erro}")
        with st.expander("Vincular adversários aos times oficiais da API"):
            st.caption(
                "Escolha o resultado correto do VLR.gg para cada adversário. "
                "O SIGE não associa nomes automaticamente."
            )
            for adversario_oficial in adversarios:
                chave = hashlib.sha1(adversario_oficial.encode()).hexdigest()[:10]
                equipe_vinculada = mapeamentos.get(adversario_oficial)
                with st.expander(adversario_oficial):
                    if equipe_vinculada:
                        st.caption(
                            f"Vinculado a {equipe_vinculada['name']} "
                            f"(ID {equipe_vinculada['id']})."
                        )
                    consulta = st.text_input(
                        "Buscar no VLR.gg",
                        value=adversario_oficial,
                        key=f"busca-adversario-{chave}",
                    )
                    if st.button(
                        "Buscar correspondências",
                        key=f"buscar-adversario-{chave}",
                        disabled=len(consulta.strip()) < 2,
                    ):
                        try:
                            st.session_state[f"resultados-adversario-{chave}"] = (
                                buscar_equipes(API_BASE_URL, consulta)
                            )
                        except (requests.RequestException, ValueError) as erro:
                            st.error(f"Falha ao buscar {adversario_oficial}: {erro}")
                    resultados = st.session_state.get(
                        f"resultados-adversario-{chave}", []
                    )
                    if resultados:
                        escolhida = st.selectbox(
                            "Selecione o time correspondente",
                            resultados,
                            format_func=formatar_identidade_equipe,
                            key=f"selecionar-adversario-{chave}",
                        )
                        if st.button(
                            "Salvar vínculo",
                            key=f"salvar-adversario-{chave}",
                        ):
                            try:
                                salvar_mapeamento_adversario(
                                    adversario_oficial, escolhida
                                )
                            except (OSError, sqlite3.Error, ValueError) as erro:
                                st.error(
                                    f"Não foi possível salvar o vínculo: {erro}"
                                )
                            else:
                                st.success(
                                    f"{adversario_oficial} vinculado a "
                                    f"{formatar_identidade_equipe(escolhida)}."
                                )
                                st.rerun()

    if scrims is not None and scrims.empty:
        st.info("O CSV de scrims ainda não tem registros.")
    botao_desabilitado = scrims is None or scrims.empty
    if st.button(
        "Atualizar indicadores de scrims",
        disabled=botao_desabilitado,
        key="atualizar-indicadores-scrims",
    ):
        try:
            _atualizar_resumos_scrims(scrims, apelidos)
        except (OSError, requests.RequestException, RuntimeError, sqlite3.Error, ValueError) as erro:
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

    filtros = {
        "data_inicio": date.today() - timedelta(days=29),
        "data_fim": date.today(),
        "mapa": None,
        "adversario": None,
        "agente": None,
        "lado_inicial": None,
    }
    if scrims is not None and not scrims.empty:
        try:
            resumos, filtros = _renderizar_filtros_combinados(
                scrims,
                apelidos,
                resumos,
                minimo_salvo,
            )
        except (KeyError, TypeError, ValueError) as erro:
            st.error(f"Não foi possível preparar os filtros combinados: {erro}")
        else:
            st.caption(
                f"Período dos indicadores: {filtros['data_inicio']} a "
                f"{filtros['data_fim']}."
            )

    auditoria = resumos.get("auditoria_scrims", pd.DataFrame())
    with st.expander("Auditoria de qualidade dos scrims"):
        if auditoria.empty:
            st.info("A auditoria será gerada ao atualizar os indicadores.")
        else:
            st.dataframe(
                auditoria.drop(columns=["origem_json"], errors="ignore"),
                use_container_width=True,
                hide_index=True,
            )
            st.caption(
                "A trilha mantém o registro original em origem_json para "
                "rastreabilidade dos dados usados."
            )

    try:
        alertas = gerar_alertas(
            resumos,
            minimo_amostra=minimo_salvo,
            meta_aproveitamento_pct=metas_alertas["meta_aproveitamento_pct"],
            minimo_sequencia_vitorias=metas_alertas[
                "minimo_sequencia_vitorias"
            ],
            mapas_disponiveis=MAPAS_DISPONIVEIS,
        )
    except (TypeError, ValueError) as erro:
        st.error(f"Não foi possível calcular os alertas: {erro}")
    else:
        with st.expander("Alertas A1–A4"):
            if alertas.empty:
                st.info(
                    "Nenhum alerta ativo. A1 e A3 dependem de metas configuradas."
                )
            else:
                st.dataframe(alertas, use_container_width=True, hide_index=True)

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
        ("resumo_i07", "Aproveitamento contra equipes de ranking superior", "ids_origem"),
        ("resumo_i08", "Forma recente do adversário", "ids_origem"),
        ("resumo_i09", "Mapas mais jogados pelo adversário", "ids_origem"),
        ("resumo_i10", "Cobertura de treino por mapa", "ids_mapa"),
        ("resumo_i11", "Notícias recentes do adversário", "ids_origem"),
    ):
        _renderizar_tabela_resumo(
            titulo,
            resumos.get(tabela, pd.DataFrame()),
            scrims,
            coluna_ids,
        )
    with st.expander("Relatórios e simulação"):
        _renderizar_relatorios(
            resumos,
            scrims if scrims is not None else pd.DataFrame(),
            apelidos,
            metas_alertas["meta_aproveitamento_pct"],
            minimo_salvo,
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
        ["Equipes", "Jogadores", "Scrims"],
        horizontal=True,
        label_visibility="collapsed",
        key="modo-navegacao",
        on_change=_trocar_modo_navegacao,
    )
    if modo == "Jogadores":
        _renderizar_jogadores_global()
        return
    if modo == "Scrims":
        _renderizar_scrims()
        return

    secao = st.radio(
        "Seção do SIGE",
        [
            "Visão geral",
            "Elenco",
            "Estatísticas",
            "Partidas",
            "Transferências",
        ],
        horizontal=True,
        label_visibility="collapsed",
        key="secao-equipe",
    )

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
