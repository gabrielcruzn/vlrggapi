"""Interface Streamlit para consultar o histórico de partidas de uma equipe."""

from __future__ import annotations

import os
from datetime import datetime
from html import escape
from urllib.parse import urlparse

import requests
import streamlit as st

API_BASE_URL = os.getenv("VLRGGAPI_BASE_URL", "http://127.0.0.1:3001").rstrip("/")
TIMEOUT_SECONDS = 30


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


def main() -> None:
    st.set_page_config(
        page_title="Histórico de partidas · SIGE",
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
    st.title("Histórico de partidas")
    st.caption("Dados consultados na API vlrggapi a partir do VLR.gg.")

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
        partidas = _carregar_partidas(team_id, status, int(pagina))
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

    st.markdown(
        "<div style='padding:.6rem 0 1rem;color:#8f9baa'>"
        "Visão geral　　Estatísticas　　"
        "<span style='background:#293441;padding:.45rem .8rem;border-radius:.5rem;"
        "color:#e8edf2'>Partidas</span>　　Notícias　　Transferências"
        "</div>",
        unsafe_allow_html=True,
    )
    st.subheader("Partidas")

    if not partidas:
        st.info("Nenhuma partida encontrada para os filtros selecionados.")
        return
    for indice, partida in enumerate(partidas):
        _renderizar_partida(partida, indice, team_id)


if __name__ == "__main__":
    main()
