import sqlite3
from pathlib import Path

import pandas as pd
import pytest
from src.app import (
    carregar_resumos_sqlite,
    extrair_equipes_busca,
    extrair_ids_origem,
    extrair_segmentos,
    formatar_data,
    formatar_identidade_equipe,
    link_http_valido,
    obter_nome_equipe,
    obter_placar_mapa,
    preparar_estatisticas_mapa,
    preparar_tabela_elenco,
)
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

    resumos = carregar_resumos_sqlite(caminho)

    assert list(resumos) == ["resumo_i01"]
    assert resumos["resumo_i01"].iloc[0]["mapa"] == "Bind"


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
    caminho_app = Path(__file__).resolve().parents[1] / "src" / "app.py"
    app = AppTest.from_file(str(caminho_app)).run()

    app.radio(key="secao-equipe").set_value("Scrims").run()

    assert not app.exception
    assert any("Cadastrar scrim" in item.value for item in app.subheader)
    assert not any(
        item.label == "Nome da equipe no VLR.gg" for item in app.text_input
    )
