import sqlite3
from pathlib import Path

import pandas as pd
import pytest
import requests
from src.app import (
    _atualizar_resumos_scrims,
    bandeira_pais,
    calcular_resumo_jogador,
    carregar_detalhes_partidas,
    carregar_equipe_referencia,
    carregar_mapeamentos_adversarios,
    carregar_metas_alertas,
    carregar_minimo_amostra,
    carregar_resumos_sqlite,
    carregar_snapshot_segmentos,
    destacar_mapas,
    extrair_equipes_busca,
    extrair_ids_origem,
    extrair_jogadores_busca,
    extrair_segmentos,
    formatar_data,
    formatar_identidade_equipe,
    formatar_identidade_jogador,
    importar_scrims_csv,
    jogador_clicado,
    link_http_valido,
    obter_hora_partida,
    obter_nome_equipe,
    obter_placar_mapa,
    preparar_desempenho_mapas,
    preparar_estatisticas_mapa,
    preparar_jogadores_elenco,
    preparar_tabela_agentes,
    preparar_tabela_busca_jogadores,
    preparar_tabela_colocacoes,
    preparar_tabela_elenco,
    preparar_tabela_times_anteriores,
    preparar_tabela_top_jogadores,
    requisitar_segmentos,
    requisitar_segmentos_com_snapshot,
    salvar_equipe_referencia,
    salvar_mapeamento_adversario,
    salvar_metas_alertas,
    salvar_minimo_amostra,
    salvar_snapshot_segmentos,
    url_agente,
)
from src.transform import atualizar_resumos_sqlite as persistir_resumos_sqlite
from streamlit.testing.v1 import AppTest


def test_extrair_segmentos_valida_envelope_v2():
    resposta = {
        "status": "success",
        "data": {"segments": [{"match_id": "123"}]},
    }

    assert extrair_segmentos(resposta) == [{"match_id": "123"}]


@pytest.mark.parametrize(
    "resposta",
    [
        None,
        {"status": "error", "message": "Falha"},
        {"status": "success", "data": {"segments": "inválido"}},
        {"status": "success", "data": {"segments": [None]}},
    ],
)
def test_extrair_segmentos_rejeita_resposta_invalida(resposta):
    with pytest.raises(ValueError):
        extrair_segmentos(resposta)


def test_extrair_equipes_busca_lida_com_resultado_categorizado():
    resposta = {
        "status": "success",
        "data": {
            "segments": {
                "query": "LOUD",
                "results": {
                    "teams": [
                        {"id": "123", "name": "LOUD", "tag": "LOUD"},
                        {"id": "", "name": "Sem identificador"},
                    ],
                    "players": [],
                    "events": [],
                },
            }
        },
    }

    assert extrair_equipes_busca(resposta) == [
        {"id": "123", "name": "LOUD", "tag": "LOUD"}
    ]


def test_extrair_equipes_busca_rejeita_formato_invalido():
    with pytest.raises(ValueError):
        extrair_equipes_busca({"status": "success", "data": {"segments": []}})


def test_preparar_estatisticas_mapa_seleciona_campos_reais_da_api():
    resultado = preparar_estatisticas_mapa(
        [
            {
                "map": "Bind",
                "games": 30,
                "wins": 15,
                "losses": 15,
                "win_pct": "50%",
                "atk_rwin_pct": "54%",
                "def_rwin_pct": "45%",
            }
        ]
    )

    assert resultado.iloc[0]["Mapa"] == "Bind"
    assert resultado.iloc[0]["Jogos"] == 30
    assert resultado.iloc[0]["Aproveitamento"] == "50%"
    assert resultado.iloc[0]["Rounds vencidos no ataque"] == "54%"


def test_preparar_estatisticas_mapa_explicita_campo_ausente():
    with pytest.raises(ValueError, match="win_pct"):
        preparar_estatisticas_mapa([{"map": "Bind"}])


def test_preparar_tabela_elenco_usa_campos_reais_e_preserva_funcoes():
    resultado = preparar_tabela_elenco(
        [
            {
                "alias": "Mazino",
                "real_name": "Roberto Rivas",
                "role": "Inactive",
                "country": "cl",
            },
            {"alias": "Happy", "role": "assistant coach", "country": "fr"},
        ]
    )

    assert resultado.to_dict("records") == [
        {
            "Jogador": "Mazino",
            "Nome real": "Roberto Rivas",
            "Função": "Inactive",
            "País": "cl",
        },
        {
            "Jogador": "Happy",
            "Nome real": "",
            "Função": "assistant coach",
            "País": "fr",
        },
    ]


def test_preparar_tabela_elenco_trata_lista_vazia_e_rejeita_formato_invalido():
    assert preparar_tabela_elenco([]).empty
    with pytest.raises(ValueError, match="lista de elenco"):
        preparar_tabela_elenco(None)
    with pytest.raises(ValueError, match="integrante inválido"):
        preparar_tabela_elenco([None])


def test_extrair_ids_origem_lê_json_persistido():
    assert extrair_ids_origem('["s1", "s2"]') == ["s1", "s2"]
    assert extrair_ids_origem(None) == []
    with pytest.raises(ValueError):
        extrair_ids_origem("inválido")


def test_carregar_resumos_sqlite_lê_tabelas_existentes(tmp_path):
    caminho = tmp_path / "sige.sqlite"
    with sqlite3.connect(caminho) as conexao:
        pd.DataFrame([{"mapa": "Bind"}]).to_sql(
            "resumo_i01",
            conexao,
            index=False,
        )
        pd.DataFrame([{"id_scrim": "s1", "status": "válido"}]).to_sql(
            "auditoria_scrims",
            conexao,
            index=False,
        )

    resumos = carregar_resumos_sqlite(caminho)

    assert list(resumos) == ["resumo_i01", "auditoria_scrims"]
    assert resumos["resumo_i01"].iloc[0]["mapa"] == "Bind"
    assert resumos["auditoria_scrims"].iloc[0]["id_scrim"] == "s1"


def test_salvar_e_carregar_equipe_referencia(tmp_path):
    caminho = tmp_path / "sige.sqlite"
    equipe = {"id": "123", "name": "LOUD"}
    with sqlite3.connect(caminho) as conexao:
        pd.DataFrame([{"adversario": "Team A"}]).to_sql(
            "resumo_i07", conexao, index=False
        )

    salvar_equipe_referencia(equipe, caminho)

    assert carregar_equipe_referencia(caminho) == equipe
    with sqlite3.connect(caminho) as conexao:
        resumo_removido = conexao.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='resumo_i07'"
        ).fetchone()
    assert resumo_removido is None


def test_minimo_amostra_usa_padrao_e_persiste_configuracao(tmp_path):
    caminho = tmp_path / "sige.sqlite"

    assert carregar_minimo_amostra(caminho) == 5
    salvar_minimo_amostra(7, caminho)

    assert carregar_minimo_amostra(caminho) == 7
    with pytest.raises(ValueError, match="maior que zero"):
        salvar_minimo_amostra(0, caminho)


def test_metas_alertas_sao_opcionais_validas_e_persistidas(tmp_path):
    caminho = tmp_path / "sige.sqlite"

    assert carregar_metas_alertas(caminho) == {
        "meta_aproveitamento_pct": None,
        "minimo_sequencia_vitorias": None,
    }
    salvar_metas_alertas(55.5, 3, caminho)
    assert carregar_metas_alertas(caminho) == {
        "meta_aproveitamento_pct": 55.5,
        "minimo_sequencia_vitorias": 3,
    }
    salvar_metas_alertas(None, None, caminho)
    assert carregar_metas_alertas(caminho) == {
        "meta_aproveitamento_pct": None,
        "minimo_sequencia_vitorias": None,
    }
    with pytest.raises(ValueError, match="entre 0 e 100"):
        salvar_metas_alertas(101, 2, caminho)
    with pytest.raises(ValueError, match="positiva"):
        salvar_metas_alertas(None, 0, caminho)


def test_snapshot_de_api_e_usado_quando_a_requisicao_falha(tmp_path, monkeypatch):
    segmentos = [{"title": "Notícia", "url_path": "/news/1"}]
    salvar_snapshot_segmentos("noticias", segmentos, tmp_path)

    def api_offline(*_args, **_kwargs):
        raise requests.ConnectionError("API indisponível")

    monkeypatch.setattr("src.app.requisitar_segmentos", api_offline)
    resultado, usou_snapshot = requisitar_segmentos_com_snapshot(
        "http://api",
        "/v2/news",
        "noticias",
        pasta_raw=tmp_path,
    )

    assert usou_snapshot is True
    assert resultado == segmentos
    assert carregar_snapshot_segmentos("noticias", tmp_path) == segmentos


def test_snapshot_ausente_retorna_erro_com_causa_da_api(tmp_path, monkeypatch):
    def api_offline(*_args, **_kwargs):
        raise requests.ConnectionError("API indisponível")

    monkeypatch.setattr("src.app.requisitar_segmentos", api_offline)

    with pytest.raises(RuntimeError, match="API indisponível"):
        requisitar_segmentos_com_snapshot(
            "http://api",
            "/v2/news",
            "noticias",
            pasta_raw=tmp_path,
        )


def test_salvar_e_carregar_mapeamento_de_adversario(tmp_path):
    caminho = tmp_path / "sige.sqlite"

    salvar_mapeamento_adversario(
        "Paper Rex",
        {"id": "123", "name": "Paper Rex", "tag": "PRX"},
        caminho,
    )

    assert carregar_mapeamentos_adversarios(caminho) == {
        "Paper Rex": {"id": "123", "name": "Paper Rex"}
    }


def test_atualizar_resumos_scrims_consulta_ranking_da_equipe_salva(monkeypatch):
    chamadas = {}

    monkeypatch.setattr(
        "src.app.carregar_equipe_referencia",
        lambda: {"id": "123", "name": "LOUD"},
    )
    monkeypatch.setattr(
        "src.app.requisitar_segmentos_com_snapshot",
        lambda *args: ([
            {"rank": "1", "team": "LOUD"},
            {"rank": "2", "team": "Paper Rex"},
        ], False),
    )

    def capturar_atualizacao(*args, **kwargs):
        chamadas["args"] = args
        chamadas["kwargs"] = kwargs
        return {}

    monkeypatch.setattr("src.app.atualizar_resumos_sqlite", capturar_atualizacao)
    _atualizar_resumos_scrims(
        pd.DataFrame(
            columns=[
                "id_scrim",
                "data_hora",
                "adversario",
                "mapa",
                "placar_nosso",
                "placar_adv",
                "lado_inicial",
                "agentes",
            ]
        ),
        None,
    )

    assert chamadas["args"][0].empty
    assert chamadas["kwargs"]["equipe_referencia"] == "LOUD"
    assert chamadas["kwargs"]["rankings"]["team"].tolist() == ["LOUD", "Paper Rex"]


def test_atualizar_resumos_scrims_usa_historico_e_stats_mapeados(
    monkeypatch, tmp_path
):
    scrims = pd.DataFrame(
        [
            {
                "id_scrim": "s1",
                "data_hora": "2026-12-01",
                "adversario": "Team A",
                "mapa": "Ascent",
                "placar_nosso": 13,
                "placar_adv": 8,
                "lado_inicial": "Ataque",
                "agentes": "Jett",
            }
        ]
    )
    partidas = [
        {"match_id": f"m{i}", "date": f"2026/12/0{i}", "result": "win"}
        for i in range(1, 6)
    ]
    estatisticas = [
        {"map": "Ascent", "games": 4},
        {"map": "Bind", "games": 2},
    ]
    monkeypatch.setattr(
        "src.app.carregar_mapeamentos_adversarios",
        lambda: {"Team A": {"id": "123", "name": "Team A"}},
    )
    monkeypatch.setattr("src.app.carregar_equipe_referencia", lambda: None)
    monkeypatch.setattr(
        "src.app.requisitar_segmentos_com_snapshot",
        lambda _base, rota, _snapshot, _params=(): (
            (
                partidas
                if rota.endswith("/matches")
                else estatisticas
                if rota.endswith("/stats")
                else [
                {
                    "title": "Team A news",
                    "description": "",
                    "date": "2 days ago",
                    "url_path": "https://vlr.gg/news/1",
                }
                ]
            ),
            False,
        ),
    )
    monkeypatch.setattr(
        "src.app.atualizar_resumos_sqlite",
        lambda *args, **kwargs: persistir_resumos_sqlite(
            *args, caminho_banco=tmp_path / "sige.sqlite", **kwargs
        ),
    )

    resumos = _atualizar_resumos_scrims(scrims, None)

    assert resumos["resumo_i08"].iloc[0]["forma_pct"] == 100
    assert resumos["resumo_i08"].iloc[0]["ids_origem"] == [
        "m5",
        "m4",
        "m3",
        "m2",
        "m1",
    ]
    assert resumos["resumo_i09"].set_index("mapa")["partidas"].to_dict() == {
        "Ascent": 4,
        "Bind": 2,
    }
    assert resumos["resumo_i09"].iloc[0]["ids_origem"] == ["team:123"]
    assert resumos["resumo_i09"].iloc[0]["fonte_origem"] == "/v2/team/123/stats"
    assert resumos["resumo_i11"].iloc[0]["noticias_7_dias"] == 1


def test_importar_scrims_csv_valida_e_impede_ids_existentes(tmp_path):
    caminho = tmp_path / "scrims.csv"
    dados = pd.DataFrame(
        [
            {
                "id_scrim": "s1",
                "data_hora": "2026-12-01",
                "adversario": "Equipe A",
                "mapa": "Ascent",
                "placar_nosso": 13,
                "placar_adv": 8,
                "lado_inicial": "Ataque",
                "agentes": "Jett;Sova",
            }
        ]
    )

    importados = importar_scrims_csv(
        dados.to_csv(index=False).encode("utf-8"),
        caminho,
    )

    assert importados["id_scrim"].tolist() == ["s1"]
    with pytest.raises(ValueError, match="IDs de scrim já cadastrados"):
        importar_scrims_csv(dados.to_csv(index=False).encode("utf-8"), caminho)
    assert pd.read_csv(caminho)["id_scrim"].tolist() == ["s1"]


def test_formatadores_usam_campos_disponiveis_sem_inventar_dados():
    assert formatar_data("2026/11/22") == "22/11/2026"
    assert formatar_data("") == "Data não disponível"
    assert obter_nome_equipe({"name": "Alagoas Valiosos Bulls"}) == "Alagoas Valiosos Bulls"
    assert obter_placar_mapa({"score": {"team1": 13, "team2": 4}}) == "13 – 4"
    assert obter_placar_mapa({"score": None}) == "Placar indisponível"


def test_identidade_nao_duplica_tag_igual_ao_nome():
    assert formatar_identidade_equipe({"name": "LOUD", "tag": "LOUD"}) == "LOUD"
    assert (
        formatar_identidade_equipe({"name": "Paper Rex", "tag": "PRX"})
        == "Paper Rex · PRX"
    )


def test_links_de_partida_e_vod_so_aceitam_http():
    assert link_http_valido("https://www.vlr.gg/123") == "https://www.vlr.gg/123"
    assert link_http_valido("javascript:alert(1)") is None
    assert link_http_valido(None) is None


def test_tela_scrims_abre_sem_buscar_equipe(monkeypatch):
    class RespostaAgentes:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": []}

    monkeypatch.setattr(
        "requests.get",
        lambda *args, **kwargs: RespostaAgentes(),
    )
    monkeypatch.setattr(
        "src.scrim_roster.carregar_time_ficticio",
        lambda: {"nome": "Time de teste", "jogadores": ["Jogador A"]},
    )
    caminho_app = Path(__file__).resolve().parents[1] / "src" / "app.py"
    app = AppTest.from_file(str(caminho_app))
    app.run()

    app.radio(key="modo-navegacao").set_value("Scrims").run()

    assert not app.exception
    assert app.radio(key="modo-navegacao").options == [
        "Equipes",
        "Jogadores",
        "Scrims",
    ]
    assert any("Cadastrar scrim" in item.value for item in app.subheader)
    assert any(item.label == "Criar time" for item in app.expander)
    assert any(item.label == "Equipe de referência" for item in app.expander)
    assert "Nome do time" in [item.label for item in app.text_input]
    assert not any("fictício" in item.label.lower() for item in app.expander)
    assert not any("fictício" in item.label.lower() for item in app.text_input)
    assert any(item.label == "Abates · Jogador A" for item in app.number_input)
    assert any(item.label == "HS% · Jogador A" for item in app.number_input)
    assert not any(
        item.label == "Nome da equipe no VLR.gg" for item in app.text_input
    )


def test_scrims_e_controles_abrem_sem_login(monkeypatch):
    class RespostaAgentes:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": []}

    monkeypatch.setattr("requests.get", lambda *args, **kwargs: RespostaAgentes())
    caminho_app = Path(__file__).resolve().parents[1] / "src" / "app.py"
    app = AppTest.from_file(str(caminho_app))
    app.run()
    app.radio(key="modo-navegacao").set_value("Scrims").run()

    assert not app.exception
    assert "Scrims mínimos para sinalizar amostra suficiente" in [
        item.label for item in app.number_input
    ]
    assert "Meta de aproveitamento por mapa (%)" in [
        item.label for item in app.text_input
    ]
    assert any(item.label == "Relatórios e simulação" for item in app.expander)
    assert any(item.label == "Alertas" for item in app.expander)


def test_tela_ficha_jogador_oferece_50_e_todas_as_partidas(monkeypatch):
    class RespostaJogador:
        def __init__(self, dados):
            self.dados = dados

        def raise_for_status(self):
            pass

        def json(self):
            return self.dados

    def requisicao(url, *args, **kwargs):
        if url.endswith("/v2/player/123"):
            dados = {
                "status": "success",
                "data": {"segments": [{"name": "Demo", "agent_stats": []}]},
            }
        elif url.endswith("/v2/player/123/matches"):
            dados = {"status": "success", "data": {"segments": []}}
        elif url.endswith("/v2/stats"):
            dados = {"status": "success", "data": {"segments": []}}
        else:
            raise AssertionError(f"Requisição inesperada: {url}")
        return RespostaJogador(dados)

    monkeypatch.setattr("requests.get", requisicao)
    requisitar_segmentos.clear()
    carregar_detalhes_partidas.clear()
    try:
        caminho_app = Path(__file__).resolve().parents[1] / "src" / "app.py"
        app = AppTest.from_file(str(caminho_app))
        app.session_state["modo-navegacao"] = "Jogadores"
        app.session_state["ficha-jogador-id"] = "123"
        app.session_state["ficha-jogador-origem"] = "global-top"
        app.run()
    finally:
        requisitar_segmentos.clear()
        carregar_detalhes_partidas.clear()

    assert not app.exception
    assert list(app.selectbox(key="amostra-mapas-123").options) == [
        "5",
        "10",
        "20",
        "50",
        "Todas",
    ]
AGENTE_API = {
    "agent": "omen",
    "usage_count": "237",
    "usage_pct": "60%",
    "rounds": "4940",
    "rating": "1.03",
    "acs": "202.3",
    "kd": "1.05",
    "kast": "74%",
    "adr": "129.3",
    "kpr": "0.73",
    "apr": "0.39",
    "fk_fd": "0.99",
    "kills": "3583",
    "deaths": "3414",
    "assists": "1907",
    "fk": "412",
    "fd": "417",
}


def test_preparar_tabela_agentes_renomeia_as_metricas_do_perfil():
    resultado = preparar_tabela_agentes([AGENTE_API])

    assert resultado.iloc[0]["Agente"] == "omen"
    assert resultado.iloc[0]["ACS"] == "202.3"
    assert resultado.iloc[0]["K/D"] == "1.05"
    assert resultado.iloc[0]["FK/FD"] == "0.99"
    assert resultado.iloc[0]["Abates"] == "3583"
    assert preparar_tabela_agentes([]).empty


def test_preparar_tabela_agentes_rejeita_formato_invalido():
    with pytest.raises(ValueError, match="lista de agentes"):
        preparar_tabela_agentes(None)
    with pytest.raises(ValueError, match="agente inválido"):
        preparar_tabela_agentes([None])
    with pytest.raises(ValueError, match="rating"):
        preparar_tabela_agentes([{"agent": "omen"}])


def test_preparar_tabela_times_anteriores_usa_campos_reais():
    resultado = preparar_tabela_times_anteriores(
        [
            {
                "name": "GIANTX GC",
                "tag": "GX",
                "dates": "January 2025 – August 2025",
                "logo": "https://owcdn.net/img/gx.png",
            }
        ]
    )

    assert resultado.to_dict("records") == [
        {
            "Logo": "https://owcdn.net/img/gx.png",
            "Time": "GIANTX GC",
            "Sigla": "GX",
            "Período": "January 2025 – August 2025",
        }
    ]
    assert preparar_tabela_times_anteriores([]).empty
    with pytest.raises(ValueError, match="lista de times"):
        preparar_tabela_times_anteriores(None)
    with pytest.raises(ValueError, match="time anterior inválido"):
        preparar_tabela_times_anteriores([None])


def test_preparar_tabela_colocacoes_usa_campos_reais():
    resultado = preparar_tabela_colocacoes(
        [
            {
                "event": "Game Changers 2026",
                "series": "Playoffs",
                "placement": "2nd",
                "prize": "$1,760",
                "team": "Gentle Mates GC",
                "date": "2026",
                "url": "https://www.vlr.gg/event/3134/gc",
            }
        ]
    )

    assert resultado.to_dict("records") == [
        {
            "Evento": "Game Changers 2026",
            "Série": "Playoffs",
            "Colocação": "2nd",
            "Prêmio": "$1,760",
            "Time": "Gentle Mates GC",
            "Data": "2026",
            "Link": "https://www.vlr.gg/event/3134/gc",
        }
    ]
    assert preparar_tabela_colocacoes([]).empty
    with pytest.raises(ValueError, match="lista de colocações"):
        preparar_tabela_colocacoes(None)
    with pytest.raises(ValueError, match="colocação inválida"):
        preparar_tabela_colocacoes([None])


def test_preparar_jogadores_elenco_ignora_comissao_e_ids_invalidos():
    elenco = [
        {"id": "30186", "alias": "Nami", "real_name": "Iman Nagaaoui"},
        {"id": "30186", "alias": "Duplicado"},
        {"id": "", "alias": "Sem ID"},
        {"id": "999", "alias": "Coach", "is_staff": True},
    ]

    resultado = preparar_jogadores_elenco(elenco)

    assert [jogador["id"] for jogador in resultado] == ["30186"]
    assert resultado[0]["alias"] == "Nami"
    with pytest.raises(ValueError, match="lista de elenco"):
        preparar_jogadores_elenco(None)
    with pytest.raises(ValueError, match="integrante inválido"):
        preparar_jogadores_elenco([None])


def test_formatar_identidade_jogador_nao_repete_nome_igual():
    assert formatar_identidade_jogador({"alias": "Nami"}) == "Nami"
    assert formatar_identidade_jogador({"alias": "Nami", "real_name": "nami"}) == "Nami"
    assert (
        formatar_identidade_jogador(
            {"alias": "Nami", "real_name": "Iman Nagaaoui"}
        )
        == "Nami · Iman Nagaaoui"
    )


def test_formatar_identidade_jogador_marca_inativo():
    jogador = {"alias": "Mazino", "role": "Inactive"}

    assert formatar_identidade_jogador(jogador) == "Mazino (inativo)"


def test_formatar_data_aceita_data_e_hora_concatenadas():
    assert formatar_data("2026/11/013:00 pm") == "01/11/2026"
    assert formatar_data("2026/11/21") == "21/11/2026"
    assert formatar_data("") == "Data não disponível"


def test_obter_hora_partida_separa_hora_concatenada():
    assert obter_hora_partida({"date": "2026/11/013:00 pm"}) == "3:00 pm"
    assert obter_hora_partida({"date": "2026/11/21", "time": "7:00 pm"}) == "7:00 pm"
    assert obter_hora_partida({"date": "2026/11/21"}) == ""


def test_preparar_jogadores_elenco_ignora_comissao_por_funcao():
    elenco = [
        {"id": "30186", "alias": "Nami", "role": "", "is_staff": False},
        {"id": "999", "alias": "Coach", "role": "head coach", "is_staff": False},
        {"id": "998", "alias": "Manager", "role": "manager", "is_staff": False},
    ]

    resultado = preparar_jogadores_elenco(elenco)

    assert [jogador["id"] for jogador in resultado] == ["30186"]


def _segmento_top(posicao, player_id=None, org="N/A", country="br"):
    return {
        "player_id": f"{player_id or posicao}",
        "player": f"Jogador {posicao}",
        "org": org,
        "country": country,
        "agents": ["jett", "omen"],
        "rounds_played": "504",
        "rating": "1.98",
        "average_combat_score": "228",
        "kill_deaths": "1.11",
    }


def test_preparar_tabela_top_jogadores_limita_a_dez_e_rotula_sem_equipe():
    segmentos = [
        _segmento_top(posicao, country="un" if posicao == 2 else "br")
        for posicao in range(1, 13)
    ]

    tabela = preparar_tabela_top_jogadores(segmentos)

    assert len(tabela) == 10
    assert tabela["Posição"].tolist() == list(range(1, 11))
    assert tabela["Time"].tolist() == ["Sem equipe"] * 10
    assert tabela["País"].tolist()[1] == "—"
    assert tabela.loc[0, "Rounds"] == 504
    assert tabela.loc[0, "Rating"] == pytest.approx(1.98)
    assert tabela.loc[0, "Agentes"] == "jett, omen"


def test_preparar_tabela_top_jogadores_rejeita_formato_invalido():
    with pytest.raises(ValueError, match="lista de jogadores"):
        preparar_tabela_top_jogadores(None)
    with pytest.raises(ValueError, match="jogador inválido"):
        preparar_tabela_top_jogadores([None])
    with pytest.raises(ValueError, match="campos esperados"):
        preparar_tabela_top_jogadores([{"player": "Sem métricas"}])


def test_extrair_jogadores_busca_lida_com_resultado_categorizado():
    resposta = {
        "status": "success",
        "data": {
            "segments": {
                "results": {
                    "players": [
                        {"id": "30186", "name": "Nami", "img": "", "description": ""},
                        {"id": "inválido", "name": "Ignorado"},
                    ],
                    "teams": [],
                }
            }
        },
    }

    jogadores = extrair_jogadores_busca(resposta)

    assert [jogador["id"] for jogador in jogadores] == ["30186"]
    with pytest.raises(ValueError, match="busca válida"):
        extrair_jogadores_busca(None)
    with pytest.raises(ValueError, match="lista de jogadores"):
        extrair_jogadores_busca({"status": "success", "data": {"segments": {}}})


def test_preparar_tabela_busca_jogadores_normaliza_foto():
    jogadores = [
        {
            "id": "30186",
            "name": "Nami",
            "img": "//owcdn.net/img/nami.png",
            "description": "Iman Nagaaoui",
        },
        {"id": "", "name": "Sem ID"},
    ]

    tabela = preparar_tabela_busca_jogadores(jogadores)

    assert tabela["player_id"].tolist() == ["30186"]
    assert tabela.loc[0, "Foto"] == "https://owcdn.net/img/nami.png"
    assert tabela.loc[0, "Detalhe"] == "Iman Nagaaoui"



def test_bandeira_pais_gera_emoji_e_ignora_desconhecido():
    assert bandeira_pais("br") == "🇧🇷"
    assert bandeira_pais("EU") == "🇪🇺"
    assert bandeira_pais("un") == ""
    assert bandeira_pais("") == ""
    assert bandeira_pais("bra") == ""


def test_url_agente_usa_png_do_catalogo():
    catalogo = [
        {"nome": "Omen", "imagem": "https://media.valorant-api.com/omen.png"},
        {"nome": "Jett", "imagem": "javascript:alert(1)"},
    ]

    assert url_agente("Omen", catalogo) == "https://media.valorant-api.com/omen.png"
    assert url_agente("omen", catalogo) == "https://media.valorant-api.com/omen.png"
    assert url_agente("Jett", catalogo) is None
    assert url_agente("Omen", []) is None
    assert url_agente("") is None


def test_carregar_detalhes_partidas_pagina_todo_historico(monkeypatch):
    paginas = {
        1: [{"match_id": "101"}, {"match_id": "102"}],
        2: [{"match_id": "103"}],
        3: [],
    }
    paginas_consultadas = []
    ids_detalhes = []

    def requisitar(_base_url, rota, parametros=()):
        if rota.endswith("/matches"):
            pagina = int(dict(parametros)["page"])
            paginas_consultadas.append(pagina)
            return paginas[pagina]
        match_id = rota.split("/")[3]
        ids_detalhes.append(match_id)
        return [{"match_id": match_id, "maps": []}]

    monkeypatch.setattr("src.app.requisitar_segmentos", requisitar)
    carregar_detalhes_partidas.clear()
    try:
        detalhes = carregar_detalhes_partidas("http://api", "9", None)
    finally:
        carregar_detalhes_partidas.clear()

    assert paginas_consultadas == [1, 2, 3]
    assert ids_detalhes == ["101", "102", "103"]
    assert [partida["match_id"] for partida in detalhes] == ids_detalhes


def test_carregar_detalhes_partidas_limita_a_50_partidas(monkeypatch):
    paginas_consultadas = []
    ids_detalhes = []

    def requisitar(_base_url, rota, parametros=()):
        if rota.endswith("/matches"):
            pagina = int(dict(parametros)["page"])
            paginas_consultadas.append(pagina)
            inicio = (pagina - 1) * 10 + 1
            return [{"match_id": str(match_id)} for match_id in range(inicio, inicio + 10)]
        match_id = rota.split("/")[3]
        ids_detalhes.append(match_id)
        return [{"match_id": match_id, "maps": []}]

    monkeypatch.setattr("src.app.requisitar_segmentos", requisitar)
    carregar_detalhes_partidas.clear()
    try:
        detalhes = carregar_detalhes_partidas("http://api", "9", 50)
    finally:
        carregar_detalhes_partidas.clear()

    assert paginas_consultadas == [1, 2, 3, 4, 5]
    assert len(ids_detalhes) == len(detalhes) == 50
    assert ids_detalhes[0] == "1"
    assert ids_detalhes[-1] == "50"


def test_carregar_detalhes_partidas_respeita_retry_after(monkeypatch):
    chamadas = []
    esperas = []
    resposta = requests.Response()
    resposta.status_code = 429
    resposta.headers["Retry-After"] = "2"

    def requisitar(*_args, **_kwargs):
        chamadas.append(True)
        if len(chamadas) == 1:
            raise requests.HTTPError("limite de chamadas", response=resposta)
        return []

    monkeypatch.setattr("src.app.requisitar_segmentos", requisitar)
    monkeypatch.setattr("src.app.time.sleep", esperas.append)
    carregar_detalhes_partidas.clear()
    try:
        detalhes = carregar_detalhes_partidas("http://api", "9", None)
    finally:
        carregar_detalhes_partidas.clear()

    assert detalhes == []
    assert len(chamadas) == 2
    assert esperas == [2]


def test_calcular_resumo_jogador_pondera_por_rounds():
    perfil = {
        "agent_stats": [
            {
                "agent": "omen",
                "usage_count": "241",
                "usage_pct": "61%",
                "rounds": "100",
                "rating": "1.00",
                "acs": "200",
                "kast": "70%",
                "adr": "120",
                "kills": "70",
                "deaths": "60",
            },
            {
                "agent": "jett",
                "usage_count": "50",
                "usage_pct": "20%",
                "rounds": "300",
                "rating": "1.50",
                "acs": "300",
                "kast": "80%",
                "adr": "180",
                "kills": "230",
                "deaths": "140",
            },
        ]
    }

    resumo = calcular_resumo_jogador(perfil)

    assert resumo["rounds"] == 400
    assert resumo["rating"] == pytest.approx((1.00 * 100 + 1.50 * 300) / 400)
    assert resumo["acs"] == pytest.approx((200 * 100 + 300 * 300) / 400)
    assert resumo["kast"] == pytest.approx((70 * 100 + 80 * 300) / 400)
    assert resumo["kd"] == pytest.approx(300 / 200)
    assert [agente["agente"] for agente in resumo["top_agentes"]] == [
        "omen",
        "jett",
    ]


def test_calcular_resumo_jogador_lida_com_perfil_sem_agentes():
    resumo = calcular_resumo_jogador({})

    assert resumo["rounds"] == 0
    assert resumo["rating"] is None
    assert resumo["acs"] is None
    assert resumo["kd"] is None
    assert resumo["top_agentes"] == []


def _detalhe_mapa(
    nome_mapa,
    placar1,
    placar2,
    nome_jogador="Nami",
    lado="team1",
    rating="1.00",
):
    jogador = {
        "name": nome_jogador,
        "rating": rating,
        "acs": "200",
        "kills": "20",
        "deaths": "15",
        "kast": "70%",
        "adr": "140",
        "hs_pct": "25%",
    }
    jogadores = {"team1": [], "team2": []}
    jogadores[lado].append(jogador)
    return {
        "maps": [
            {
                "map_name": nome_mapa,
                "score": {"team1": placar1, "team2": placar2},
                "players": jogadores,
            }
        ]
    }


def test_preparar_desempenho_mapas_agrega_vitorias_e_medias():
    detalhes = [
        _detalhe_mapa("Haven", 13, 5, rating="1.20"),
        _detalhe_mapa("Haven", 7, 13, rating="0.80"),
        _detalhe_mapa("Ascent", 10, 13, lado="team2", rating="1.40"),
    ]

    tabela = preparar_desempenho_mapas(detalhes, "Nami")

    haven = tabela.set_index("Mapa").loc["Haven"]
    assert haven["Jogos"] == 2
    assert haven["Vitórias"] == 1
    assert haven["Derrotas"] == 1
    assert haven["Aproveitamento (%)"] == pytest.approx(50)
    assert haven["Rating"] == pytest.approx(1.00)
    assert haven["K/D"] == pytest.approx(40 / 30)
    ascent = tabela.set_index("Mapa").loc["Ascent"]
    assert ascent["Vitórias"] == 1
    assert list(tabela.columns) == [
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


def test_preparar_desempenho_mapas_sem_jogador_retorna_vazio():
    detalhes = [_detalhe_mapa("Haven", 13, 5, nome_jogador="Outro")]
    assert preparar_desempenho_mapas(detalhes, "Nami").empty
    with pytest.raises(ValueError, match="detalhes de partidas"):
        preparar_desempenho_mapas(None, "Nami")


def test_destacar_mapas_usa_rating_e_minimo_de_jogos():
    tabela = pd.DataFrame(
        [
            {"Mapa": "A", "Jogos": 3, "Rating": 1.3, "ACS": 200},
            {"Mapa": "B", "Jogos": 2, "Rating": 0.9, "ACS": 180},
            {"Mapa": "C", "Jogos": 1, "Rating": 1.9, "ACS": 260},
        ]
    )

    melhor, pior, metrica = destacar_mapas(tabela)

    assert metrica == "Rating"
    assert melhor["Mapa"] == "A"
    assert pior["Mapa"] == "B"

    pequena = pd.DataFrame([{"Mapa": "C", "Jogos": 1, "Rating": 1.9, "ACS": 260}])
    assert destacar_mapas(pequena) == (None, None, "")

    assert destacar_mapas(pd.DataFrame()) == (None, None, "")


def test_destacar_mapas_usa_acs_quando_rating_falta():
    tabela = pd.DataFrame(
        [
            {"Mapa": "A", "Jogos": 2, "Rating": None, "ACS": 220},
            {"Mapa": "B", "Jogos": 2, "Rating": None, "ACS": 180},
        ]
    )

    melhor, pior, metrica = destacar_mapas(tabela)

    assert metrica == "ACS"
    assert melhor["Mapa"] == "A"
    assert pior["Mapa"] == "B"


def test_jogador_clicado_mapeia_linha_para_id():
    ids = ["11", "22"]

    assert jogador_clicado({"row": 0, "label": "A"}, ids) == "11"
    assert jogador_clicado({"row": 1, "label": "B"}, ids) == "22"
    assert jogador_clicado({"row": 2, "label": "C"}, ids) is None
    assert jogador_clicado(None, ids) is None
    assert jogador_clicado({"row": "x", "label": "A"}, ids) is None
    assert jogador_clicado({"row": 0, "label": "A"}, None) is None
