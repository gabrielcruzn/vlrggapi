import pytest
from src import app


def test_hs_total_usa_o_agregado_oficial_por_id(monkeypatch):
    chamadas = []

    def requisicao(base_url, rota, parametros):
        chamadas.append((base_url, rota, parametros))
        return [
            {"player_id": "123", "headshot_percentage": "31.5%"},
            {"player_id": "456", "headshot_percentage": "40%"},
        ]

    monkeypatch.setattr(app, "_requisitar_com_retentativa_limite", requisicao)

    resultado = app.carregar_hs_total_jogador("http://api.test", "123")

    assert resultado == 31.5
    assert chamadas == [
        (
            "http://api.test",
            "/v2/stats",
            (
                ("region", "all"),
                ("timespan", "all"),
                ("min_rounds", "0"),
                ("min_rating", "0"),
            ),
        )
    ]


def test_hs_total_fica_indisponivel_quando_a_api_nao_tem_o_jogador(monkeypatch):
    monkeypatch.setattr(
        app,
        "_requisitar_com_retentativa_limite",
        lambda *args: [{"player_id": "456", "headshot_percentage": "40%"}],
    )

    assert app.carregar_hs_total_jogador("http://api.test", "123") is None


def test_estatisticas_por_fonte_contam_abates_e_mortes():
    # O jogador faz um abate com Vandal, morre para Phantom e faz outro com Sheriff.
    logs = [
        {
            "rounds": [
                {
                    "events": [
                        {
                            "type": "kill",
                            "player": "Player One",
                            "victim": "Rival",
                            "source": "Vandal",
                        },
                        {
                            "type": "kill",
                            "player": "Rival",
                            "victim": "Player One",
                            "source": "Phantom",
                        },
                        {
                            "type": "kill",
                            "player": "Player One",
                            "victim": "Rival",
                            "source": "Sheriff",
                        },
                    ]
                }
            ]
        }
    ]

    resultado = app.preparar_estatisticas_armas(logs, "player one")

    assert resultado.to_dict("records") == [
        {"Arma/fonte": "Sheriff", "Abates": 1, "Mortes": 0},
        {"Arma/fonte": "Vandal", "Abates": 1, "Mortes": 0},
        {"Arma/fonte": "Phantom", "Abates": 0, "Mortes": 1},
    ]


def test_logs_por_arma_consultam_cada_mapa_da_amostra(monkeypatch):
    chamadas = []

    def requisicao(base_url, rota, parametros):
        chamadas.append((base_url, rota, parametros))
        return [{"match_id": rota.split("/")[3], "rounds": []}]

    monkeypatch.setattr(app, "_requisitar_com_retentativa_limite", requisicao)

    logs = app.carregar_logs_detalhes_partidas(
        "http://api.test",
        [
            {
                "match_id": "100",
                "maps": [{"game_id": "200"}, {"game_id": "201"}],
            }
        ],
    )

    assert len(logs) == 2
    assert [chamada[1:] for chamada in chamadas] == [
        ("/v2/match/100/logs", (("game_id", "200"),)),
        ("/v2/match/100/logs", (("game_id", "201"),)),
    ]


def test_logs_por_arma_rejeitam_mapa_sem_identificador():
    with pytest.raises(ValueError, match="ID do mapa"):
        app.carregar_logs_detalhes_partidas(
            "http://api.test",
            [{"match_id": "100", "maps": [{"map_name": "Ascent"}]}],
        )
