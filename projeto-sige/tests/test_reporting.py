import json

import pandas as pd
import pytest
from src.reporting import (
    gerar_alertas,
    gerar_ficha_adversario,
    gerar_relatorio_pre_campeonato,
    gerar_relatorio_semanal,
    serializar_relatorio_csv,
    serializar_relatorio_json,
    simular_vitoria_adicional,
)


def test_relatorio_semanal_compara_aproveitamento_ponderado_com_meta():
    # Bind: (4 vitórias + 1 vitória) / (5 + 5 scrims) = 50%; meta 55%.
    resumos = {
        "resumo_i01": pd.DataFrame(
            [
                {
                    "mapa": "Bind",
                    "scrims": 5,
                    "vitorias": 4,
                    "ids_origem": ["s1", "s2", "s3", "s4", "s5"],
                },
                {
                    "mapa": "Bind",
                    "scrims": 5,
                    "vitorias": 1,
                    "ids_origem": ["s6", "s7", "s8", "s9", "s10"],
                },
            ]
        )
    }

    resultado = gerar_relatorio_semanal(resumos, 55)

    assert resultado["i01_aproveitamento_por_mapa"].iloc[0][
        "aproveitamento_pct"
    ] == 50
    assert resultado["i01_aproveitamento_por_mapa"].iloc[0]["status_amostra"] == (
        "suficiente"
    )
    assert resultado["i01_aproveitamento_por_mapa"].iloc[0]["ids_origem"] == [
        "s1",
        "s2",
        "s3",
        "s4",
        "s5",
        "s6",
        "s7",
        "s8",
        "s9",
        "s10",
    ]
    assert not resultado["i01_aproveitamento_por_mapa"].iloc[0]["atingiu_meta"]
    assert (
        gerar_relatorio_semanal(resumos)["i01_aproveitamento_por_mapa"]
        .iloc[0]["atingiu_meta"]
        == "meta não configurada"
    )


def test_ficha_adversario_filtra_resumos_e_scrims_sem_misturar_equipes():
    # A ficha da PRX conserva um scrim e uma notícia, ignorando os dados da LOUD.
    resumos = {
        "resumo_i11": pd.DataFrame(
            [
                {"adversario": "Paper Rex", "noticias_7_dias": 1},
                {"adversario": "LOUD", "noticias_7_dias": 2},
            ]
        )
    }
    scrims = pd.DataFrame(
        [
            {"id_scrim": "s1", "adversario": "Paper Rex", "mapa": "Bind"},
            {"id_scrim": "s2", "adversario": "LOUD", "mapa": "Ascent"},
        ]
    )

    ficha = gerar_ficha_adversario(
        "Paper Rex",
        resumos,
        scrims,
        rankings=pd.DataFrame([{"rank": "#3", "team": "PRX"}]),
        nome_equipe_oficial="PRX",
    )

    assert ficha["ranking_oficial"]["rank"].tolist() == ["#3"]
    assert ficha["noticias_recentes_i11"]["noticias_7_dias"].tolist() == [1]
    assert ficha["historico_de_scrims"]["id_scrim"].tolist() == ["s1"]


def test_ficha_adversario_aplica_tabela_de_apelidos_ao_historico():
    scrims = pd.DataFrame(
        [
            {
                "id_scrim": "s1",
                "data_hora": "2026-12-01",
                "adversario": "PRX",
                "mapa": "Bind",
                "placar_nosso": 13,
                "placar_adv": 8,
                "lado_inicial": "Ataque",
                "agentes": "Jett",
            }
        ]
    )
    apelidos = pd.DataFrame(
        [{"apelido": "PRX", "nome_padronizado": "Paper Rex"}]
    )

    ficha = gerar_ficha_adversario(
        "Paper Rex",
        {},
        scrims,
        apelidos=apelidos,
    )

    assert ficha["historico_de_scrims"]["id_scrim"].tolist() == ["s1"]


def test_relatorio_pre_campeonato_cruza_mapa_e_agente_com_mapas_do_rival():
    resumos = {
        "resumo_i01": pd.DataFrame(
            [
                {
                    "mapa": "Bind",
                    "scrims": 5,
                    "vitorias": 4,
                    "ids_origem": ["s1", "s2"],
                },
                {
                    "mapa": "Ascent",
                    "scrims": 4,
                    "vitorias": 1,
                    "ids_origem": ["s3"],
                },
            ]
        ),
        "resumo_i04": pd.DataFrame(
            [
                {
                    "mapa": "Bind",
                    "agente": "Jett",
                    "aproveitamento_pct": 80,
                    "ids_origem": ["s1", "s2"],
                }
            ]
        ),
        "resumo_i09": pd.DataFrame(
            [
                {
                    "adversario": "Rival",
                    "mapa": "Bind",
                    "partidas": 12,
                    "ids_origem": ["m1"],
                }
            ]
        ),
    }

    relatorio = gerar_relatorio_pre_campeonato("Rival", resumos)
    bind = relatorio.loc[relatorio["mapa"].eq("Bind")].iloc[0]

    assert bind["aproveitamento_pct"] == 80
    assert bind["agente_recomendado"] == "Jett"
    assert bind["partidas_adversario"] == 12
    assert bind["ids_origem"] == ["s1", "s2"]
    assert bind["ids_origem_i04"] == ["s1", "s2"]
    assert bind["ids_origem_i09"] == ["m1"]


def test_simular_vitoria_adicional_e_serializar_relatorio():
    # Com 2 vitórias em 4 scrims, a quinta partida vencida leva o aproveitamento a 60%.
    simulado = simular_vitoria_adicional(4, 2)
    assert simulado == {
        "aproveitamento_atual_pct": 50,
        "aproveitamento_projetado_pct": 60,
        "variacao_pp": 10,
    }
    relatorio = {"i01": pd.DataFrame([simulado])}

    assert json.loads(serializar_relatorio_json(relatorio))["i01"][0][
        "aproveitamento_projetado_pct"
    ] == 60
    assert "i01" in serializar_relatorio_csv(relatorio)
    csv_seguro = serializar_relatorio_csv(
        {"texto": pd.DataFrame([{"adversario": "=HYPERLINK()"}])}
    )
    assert "'=HYPERLINK()" in csv_seguro
    with pytest.raises(ValueError):
        simular_vitoria_adicional(2, 3)


def test_alertas_respeitam_meta_amostra_e_configuracao_de_sequencia():
    resumos = {
        "resumo_i01": pd.DataFrame(
            [
                {
                    "mapa": "Bind",
                    "scrims": 5,
                    "vitorias": 1,
                    "ids_origem": ["s1", "s2", "s3", "s4", "s5"],
                },
                {
                    "mapa": "Ascent",
                    "scrims": 2,
                    "vitorias": 0,
                    "ids_origem": ["s6", "s7"],
                },
            ]
        ),
        "resumo_i10": pd.DataFrame(
            [
                {
                    "mapa": "Bind",
                    "scrims_mapa": 5,
                    "ids_mapa": ["s1", "s2", "s3", "s4", "s5"],
                }
            ]
        ),
        "resumo_i08": pd.DataFrame(
            [
                {
                    "adversario": "Rival",
                    "sequencia_vitorias": 3,
                    "ids_origem": ["m1", "m2", "m3"],
                }
            ]
        ),
        "resumo_i11": pd.DataFrame(
            [
                {
                    "adversario": "Rival",
                    "noticias_7_dias": 1,
                    "ids_origem": ["/news/1"],
                }
            ]
        ),
    }

    alertas = gerar_alertas(
        resumos,
        minimo_amostra=5,
        meta_aproveitamento_pct=50,
        minimo_sequencia_vitorias=3,
        mapas_disponiveis=("Bind", "Ascent", "Haven"),
    )

    assert set(alertas["alerta"]) == {"A1", "A2", "A3", "A4"}
    assert alertas.loc[alertas["alerta"].eq("A1"), "ids_origem"].iloc[0] == [
        "s1",
        "s2",
        "s3",
        "s4",
        "s5",
    ]
    assert "Ascent" not in alertas.loc[alertas["alerta"].eq("A1"), "mapa"].tolist()
    assert "Haven" in alertas.loc[alertas["alerta"].eq("A2"), "mapa"].tolist()
    assert gerar_alertas(resumos, 5)["alerta"].tolist() == ["A4"]
