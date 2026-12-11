import pytest

from src.app import (
    extrair_equipes_busca,
    extrair_segmentos,
    formatar_data,
    formatar_identidade_equipe,
    link_http_valido,
    obter_nome_equipe,
    obter_placar_mapa,
)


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
