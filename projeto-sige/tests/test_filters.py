import pandas as pd
from src.filters import calcular_resumos_filtrados


def test_filtros_combinados_aplicam_periodo_mapa_adversario_agente_e_lado():
    # Cinco Bind contra PRX: três vitórias; os demais filtros excluem outra equipe e mapa.
    scrims = pd.DataFrame(
        [
            {
                "id_scrim": f"s{i}",
                "data_hora": f"2026-12-0{i} 12:00",
                "adversario": "PRX",
                "mapa": "Bind",
                "placar_nosso": 13 if i < 4 else 8,
                "placar_adv": 8 if i < 4 else 13,
                "lado_inicial": "Ataque",
                "agentes": "Jett;Sova",
            }
            for i in range(1, 6)
        ]
        + [
            {
                "id_scrim": "s6",
                "data_hora": "2026-12-06 12:00",
                "adversario": "LOUD",
                "mapa": "Ascent",
                "placar_nosso": 13,
                "placar_adv": 9,
                "lado_inicial": "Defesa",
                "agentes": "Raze",
            }
        ]
    )
    apelidos = pd.DataFrame(
        [{"apelido": "PRX", "nome_padronizado": "Paper Rex"}]
    )

    resumos = calcular_resumos_filtrados(
        scrims,
        apelidos,
        "2026-12-01",
        "2026-12-05",
        minimo_amostra=5,
        mapa="Bind",
        adversario="Paper Rex",
        agente="Jett",
        lado_inicial="Ataque",
    )

    i01 = resumos["resumo_i01"].iloc[0]
    assert i01["scrims"] == 5
    assert i01["vitorias"] == 3
    assert i01["adversario"] == "Paper Rex"
    assert i01["ids_origem"] == ["s1", "s2", "s3", "s4", "s5"]
    assert resumos["resumo_i04"]["agente"].tolist() == ["Jett"]
    assert resumos["resumo_i05"].iloc[0]["scrims_periodo"] == 5
