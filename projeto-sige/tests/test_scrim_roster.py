import pytest
from src.scrim_roster import (
    carregar_estatisticas_scrim,
    carregar_time_ficticio,
    salvar_estatisticas_scrim,
    salvar_time_ficticio,
)


def test_time_ficticio_persiste_elenco_e_estatisticas_por_scrim(tmp_path):
    banco = tmp_path / "sige.sqlite"
    salvar_time_ficticio("Time IFAL", ["Jogador A", "Jogador B"], banco)
    salvar_estatisticas_scrim(
        "scrim-1",
        [
            {"jogador": "Jogador A", "abates": 18, "mortes": 12, "hs_pct": 24.5},
            {"jogador": "Jogador B", "abates": 14, "mortes": 15, "hs_pct": 19.0},
        ],
        banco,
    )

    assert carregar_time_ficticio(banco) == {
        "nome": "Time IFAL",
        "jogadores": ["Jogador A", "Jogador B"],
    }
    assert carregar_estatisticas_scrim("scrim-1", banco) == [
        {
            "Jogador": "Jogador A",
            "Abates": 18,
            "Mortes": 12,
            "HS (%)": 24.5,
        },
        {
            "Jogador": "Jogador B",
            "Abates": 14,
            "Mortes": 15,
            "HS (%)": 19.0,
        },
    ]


def test_alterar_elenco_nao_apaga_historico_e_valida_hs(tmp_path):
    banco = tmp_path / "sige.sqlite"
    salvar_time_ficticio("Time IFAL", ["Jogador A"], banco)
    salvar_estatisticas_scrim(
        "scrim-1",
        [{"jogador": "Jogador A", "abates": 10, "mortes": 8, "hs_pct": 20}],
        banco,
    )

    salvar_time_ficticio("Time IFAL Academy", ["Jogador B"], banco)

    assert carregar_estatisticas_scrim("scrim-1", banco)[0]["Jogador"] == "Jogador A"
    with pytest.raises(ValueError, match="HS%"):
        salvar_estatisticas_scrim(
            "scrim-2",
            [{"jogador": "Jogador B", "abates": 10, "mortes": 8, "hs_pct": 101}],
            banco,
        )
    assert carregar_estatisticas_scrim("scrim-2", banco) == []


@pytest.mark.parametrize(
    "nome,jogadores",
    [
        ("", ["Jogador A"]),
        ("Time IFAL", []),
        ("Time IFAL", ["Jogador A", " jogadoR a "]),
    ],
)
def test_time_ficticio_rejeita_nome_elenco_vazio_ou_duplicado(
    tmp_path, nome, jogadores
):
    with pytest.raises(ValueError):
        salvar_time_ficticio(nome, jogadores, tmp_path / "sige.sqlite")
