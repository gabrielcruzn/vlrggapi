import sqlite3

import pandas as pd
import pytest
from src.transform import (
    COLUNAS_JOGADOR,
    atualizar_resumos_sqlite,
    calcular_i01_aproveitamento_por_mapa,
    calcular_i02_saldo_medio_rounds,
    calcular_i03_rounds_por_lado,
    calcular_i04_aproveitamento_por_agente,
    calcular_i05_sequencia_atual,
    calcular_i06_variacao_aproveitamento,
    calcular_i10_cobertura_treino,
    carregar_jogadores,
    funcao_indica_comissao,
    obter_origens,
    persistir_jogadores,
    preparar_jogadores,
    preparar_scrims,
)

FIM = pd.Timestamp("2026-12-07 23:59:59")
APELIDOS = pd.DataFrame(
    [
        {"apelido": "PRX", "nome_padronizado": "Paper Rex"},
        {"apelido": "Paper Rex", "nome_padronizado": "Paper Rex"},
    ]
)


def scrim(
    id_scrim,
    data_hora,
    adversario,
    mapa,
    placar_nosso,
    placar_adv,
    lado_inicial="Atacante",
    agentes="Jett;Sova",
):
    return {
        "id_scrim": id_scrim,
        "data_hora": data_hora,
        "adversario": adversario,
        "mapa": mapa,
        "placar_nosso": placar_nosso,
        "placar_adv": placar_adv,
        "lado_inicial": lado_inicial,
        "agentes": agentes,
    }


def test_i01_aproveitamento_por_mapa_e_drill_down():
    df = pd.DataFrame(
        [
            scrim("s1", "2026-12-01", "PRX", "Ascent", 13, 7),
            scrim("s2", "2026-12-02", "Paper Rex", "Ascent", 10, 13),
            scrim("s3", "2026-12-03", "PRX", "Ascent", 14, 12),
            scrim("s4", "2026-12-04", "Paper Rex", "Ascent", 9, 13),
            scrim("s5", "2026-12-05", "PRX", "Ascent", 13, 11),
            scrim("s6", "2026-12-06", "PRX", "Haven", 13, 5, "Defensor"),
        ]
    )

    resultado = calcular_i01_aproveitamento_por_mapa(
        df, minimo_amostra=5, data_fim=FIM, apelidos=APELIDOS
    )
    ascent = resultado.loc[resultado["mapa"] == "Ascent"].iloc[0]

    # Ascent contra Paper Rex: 3 vitórias em 5 scrims = 60%.
    assert ascent["scrims"] == 5
    assert ascent["vitorias"] == 3
    assert ascent["aproveitamento_pct"] == 60
    assert ascent["status_amostra"] == "suficiente"
    assert obter_origens(df, ascent["ids_origem"])["id_scrim"].tolist() == [
        "s1",
        "s2",
        "s3",
        "s4",
        "s5",
    ]


def test_i02_saldo_medio_exclui_placar_invalido_e_duplicata():
    df = pd.DataFrame(
        [
            scrim("s1", "2026-12-01", "PRX", "Ascent", 13, 7),
            scrim("s2", "2026-12-02", "PRX", "Ascent", 10, 13),
            scrim("s3", "2026-12-03", "PRX", "Ascent", 14, 12),
            scrim("s4", "2026-12-04", "PRX", "Ascent", 9, 13),
            scrim("s5", "2026-12-05", "PRX", "Ascent", 13, 11),
            scrim("dup", "2026-12-05", "Paper Rex", "Ascent", 13, 11),
            scrim("invalido", "2026-12-06", "PRX", "Ascent", 13, 12),
        ]
    )

    resultado = calcular_i02_saldo_medio_rounds(
        df, minimo_amostra=5, data_fim=FIM, apelidos=APELIDOS
    )
    ascent = resultado.loc[resultado["mapa"] == "Ascent"].iloc[0]
    preparada = preparar_scrims(df, APELIDOS)

    # Saldos válidos e únicos: +6, -3, +2, -4, +2; média = 3/5 = 0,6.
    assert ascent["scrims"] == 5
    assert ascent["saldo_medio_rounds"] == 0.6
    assert ascent["status_amostra"] == "suficiente"
    assert not preparada.loc[preparada["id_scrim"] == "invalido", "placar_valido"].item()
    assert preparada.loc[preparada["id_scrim"] == "dup", "duplicado"].item()


def test_i03_aproveitamento_por_lado_exclui_invalidos_e_duplicatas():
    linhas = []
    for indice in range(1, 6):
        linhas.append(
            {
                **scrim(f"s{indice}", f"2026-12-0{indice}", "PRX", "Ascent", 13, 7),
                "rounds_ataque_nosso": 7,
                "rounds_defesa_nosso": 6,
                "rounds_ataque_adv": 2,
                "rounds_defesa_adv": 5,
            }
        )
    linhas.extend(
        [
            {
                **scrim("dup", "2026-12-05", "Paper Rex", "Ascent", 13, 7),
                "rounds_ataque_nosso": 7,
                "rounds_defesa_nosso": 6,
                "rounds_ataque_adv": 2,
                "rounds_defesa_adv": 5,
            },
            {
                **scrim("placar-invalido", "2026-12-06", "PRX", "Ascent", 13, 12),
                "rounds_ataque_nosso": 7,
                "rounds_defesa_nosso": 6,
                "rounds_ataque_adv": 6,
                "rounds_defesa_adv": 6,
            },
            {
                **scrim("rounds-incompativeis", "2026-12-07", "PRX", "Ascent", 13, 7),
                "rounds_ataque_nosso": 7,
                "rounds_defesa_nosso": 6,
                "rounds_ataque_adv": 2,
                "rounds_defesa_adv": 4,
            },
            {
                **scrim("ot-lados-incompativeis", "2026-12-07", "PRX", "Ascent", 14, 12),
                "rounds_ataque_nosso": 6,
                "rounds_defesa_nosso": 8,
                "rounds_ataque_adv": 6,
                "rounds_defesa_adv": 6,
            },
            {
                **scrim("amostra-baixa", "2026-12-06", "PRX", "Haven", 13, 7),
                "rounds_ataque_nosso": 7,
                "rounds_defesa_nosso": 6,
                "rounds_ataque_adv": 2,
                "rounds_defesa_adv": 5,
            },
        ]
    )
    df = pd.DataFrame(linhas)

    resultado = calcular_i03_rounds_por_lado(
        df, minimo_amostra=5, data_fim=FIM, apelidos=APELIDOS
    )
    ataque = resultado.loc[
        (resultado["mapa"] == "Ascent") & (resultado["lado"] == "Ataque")
    ].iloc[0]
    defesa = resultado.loc[
        (resultado["mapa"] == "Ascent") & (resultado["lado"] == "Defesa")
    ].iloc[0]
    haven = resultado.loc[
        (resultado["mapa"] == "Haven") & (resultado["lado"] == "Ataque")
    ].iloc[0]

    # Cinco scrims válidos: ataque 35/60 = 58,33%; defesa 30/40 = 75%.
    assert ataque["scrims"] == 5
    assert ataque["rounds_vencidos"] == 35
    assert ataque["rounds_jogados"] == 60
    assert ataque["aproveitamento_rounds_pct"] == 35 / 60 * 100
    assert defesa["rounds_vencidos"] == 30
    assert defesa["rounds_jogados"] == 40
    assert defesa["aproveitamento_rounds_pct"] == 75
    assert ataque["status_amostra"] == "suficiente"
    assert ataque["ids_origem"] == ["s1", "s2", "s3", "s4", "s5"]
    assert haven["scrims"] == 1
    assert haven["status_amostra"] == "amostra insuficiente"


def test_i03_retorna_vazio_sem_colunas_opcionais_e_exige_conjunto_completo():
    df = pd.DataFrame(
        [scrim("s1", "2026-12-01", "PRX", "Ascent", 13, 7)]
    )

    assert calcular_i03_rounds_por_lado(df, data_fim=FIM).empty

    df["rounds_ataque_nosso"] = 7
    with pytest.raises(ValueError, match="Colunas de rounds por lado incompletas"):
        calcular_i03_rounds_por_lado(df, data_fim=FIM)


def test_i04_aproveitamento_por_agente_e_amostra_insuficiente():
    df = pd.DataFrame(
        [
            scrim("s1", "2026-12-01", "PRX", "Ascent", 13, 7, agentes="Jett;Sova"),
            scrim("s2", "2026-12-02", "PRX", "Ascent", 10, 13, agentes="Sova;Jett"),
            scrim("s3", "2026-12-03", "PRX", "Ascent", 14, 12, agentes="Sova"),
            scrim("s4", "2026-12-04", "PRX", "Ascent", 9, 13, agentes="Sova"),
            scrim("s5", "2026-12-05", "PRX", "Ascent", 13, 11, agentes="Sova"),
            scrim("s6", "2026-12-06", "PRX", "Haven", 13, 5, agentes="Jett"),
        ]
    )

    resultado = calcular_i04_aproveitamento_por_agente(
        df, minimo_amostra=5, data_fim=FIM, apelidos=APELIDOS
    )
    sova = resultado.loc[
        (resultado["agente"] == "Sova") & (resultado["mapa"] == "Ascent")
    ].iloc[0]
    jett = resultado.loc[
        (resultado["agente"] == "Jett") & (resultado["mapa"] == "Haven")
    ].iloc[0]

    # Sova em Ascent: 3/5 vitórias = 60%; Jett em Haven: 1 scrim, amostra baixa.
    assert sova["scrims"] == 5
    assert sova["aproveitamento_pct"] == 60
    assert sova["status_amostra"] == "suficiente"
    assert jett["scrims"] == 1
    assert jett["status_amostra"] == "amostra insuficiente"


def test_i05_sequencia_mais_recente_positiva():
    df = pd.DataFrame(
        [
            scrim("s1", "2026-11-28 10:00", "A", "Ascent", 13, 8),
            scrim("s2", "2026-11-29 10:00", "B", "Bind", 8, 13),
            scrim("s3", "2026-11-30 10:00", "C", "Haven", 8, 13),
            scrim("s4", "2026-12-01 10:00", "D", "Lotus", 13, 8),
            scrim("s5", "2026-12-02 10:00", "E", "Ascent", 13, 8),
            scrim("s6", "2026-12-03 10:00", "F", "Bind", 13, 8),
        ]
    )

    resultado = calcular_i05_sequencia_atual(
        df, minimo_amostra=5, data_fim=FIM
    ).iloc[0]

    # A sequência cronológica termina em três vitórias consecutivas.
    assert resultado["sequencia_atual"] == 3
    assert resultado["resultado_mais_recente"] == "vitória"
    assert resultado["ids_origem"] == ["s6", "s5", "s4"]


def test_i05_sequencia_atual_negativa():
    df = pd.DataFrame(
        [
            scrim("s1", "2026-12-01 10:00", "A", "Ascent", 13, 8),
            scrim("s2", "2026-12-02 10:00", "B", "Bind", 13, 8),
            scrim("s3", "2026-12-03 10:00", "C", "Haven", 8, 13),
            scrim("s4", "2026-12-04 10:00", "D", "Lotus", 8, 13),
            scrim("s5", "2026-12-05 10:00", "E", "Ascent", 8, 13),
        ]
    )

    resultado = calcular_i05_sequencia_atual(
        df, minimo_amostra=5, data_fim=FIM
    ).iloc[0]

    # As três partidas mais recentes são derrotas; a sequência é -3.
    assert resultado["sequencia_atual"] == -3
    assert resultado["resultado_mais_recente"] == "derrota"
    assert resultado["ids_origem"] == ["s5", "s4", "s3"]


def test_i06_variacao_em_pontos_percentuais():
    df = pd.DataFrame(
        [
            scrim("a1", "2026-10-10", "A", "Ascent", 13, 8),
            scrim("a2", "2026-10-12", "B", "Bind", 8, 13),
            scrim("a3", "2026-10-15", "C", "Haven", 8, 13),
            scrim("a4", "2026-10-20", "D", "Lotus", 13, 8),
            scrim("a5", "2026-10-24", "E", "Ascent", 8, 13),
            scrim("c1", "2026-11-08", "A", "Ascent", 13, 8),
            scrim("c2", "2026-11-10", "B", "Bind", 8, 13),
            scrim("c3", "2026-11-11", "C", "Haven", 13, 8),
            scrim("c4", "2026-11-12", "D", "Lotus", 8, 13),
            scrim("c5", "2026-11-20", "E", "Ascent", 13, 8),
        ]
    )

    resultado = calcular_i06_variacao_aproveitamento(
        df, minimo_amostra=5, data_fim=FIM
    ).iloc[0]

    # Atual: 3/5 = 60%; anterior: 2/5 = 40%; variação = +20 p.p.
    assert resultado["aproveitamento_atual_pct"] == 60
    assert resultado["aproveitamento_anterior_pct"] == 40
    assert resultado["variacao_pp"] == 20
    assert resultado["status_amostra"] == "suficiente"
    assert len(resultado["ids_origem"]) == 10


def test_i10_cobertura_por_mapa_e_sem_scrims_no_periodo():
    df = pd.DataFrame(
        [
            scrim("s1", "2026-12-01", "A", "Ascent", 13, 8),
            scrim("s2", "2026-12-02", "B", "Ascent", 13, 8),
            scrim("s3", "2026-12-03", "C", "Ascent", 13, 8),
            scrim("s4", "2026-12-04", "D", "Haven", 13, 8),
            scrim("s5", "2026-12-05", "E", "Haven", 13, 8),
            scrim("s6", "2026-12-06", "F", "Lotus", 13, 8),
            scrim("s7", "2026-12-07 12:00", "G", "Lotus", 13, 8),
        ]
    )

    resultado = calcular_i10_cobertura_treino(
        df, minimo_amostra=5, data_fim=FIM
    )
    ascent = resultado.loc[resultado["mapa"] == "Ascent"].iloc[0]
    sem_scrims = calcular_i10_cobertura_treino(
        df,
        minimo_amostra=5,
        data_fim="2026-10-01",
    )

    # Ascent: 3 de 7 scrims = 42,857...%; período de outubro não tem registros.
    assert ascent["scrims_mapa"] == 3
    assert ascent["scrims_total"] == 7
    assert ascent["cobertura_pct"] == 3 / 7 * 100
    assert ascent["status_amostra"] == "suficiente"
    assert len(ascent["ids_origem"]) == 7
    assert sem_scrims.empty


def test_periodo_vazio_e_persistencia_dos_resumos(tmp_path):
    df = pd.DataFrame(
        [
            scrim("s1", "2026-10-01", "A", "Ascent", 13, 8),
            scrim("s2", "2026-10-02", "B", "Bind", 13, 8),
            scrim("s3", "2026-10-03", "C", "Haven", 13, 8),
            scrim("s4", "2026-10-04", "D", "Lotus", 13, 8),
            scrim("s5", "2026-10-05", "E", "Ascent", 8, 13),
        ]
    )
    banco = tmp_path / "resumos.sqlite"

    resumos = atualizar_resumos_sqlite(
        df,
        periodo_dias=30,
        minimo_amostra=5,
        data_fim=FIM,
        caminho_banco=banco,
    )
    sequencia = resumos["resumo_i05"].iloc[0]

    # Outubro está fora dos últimos 30 dias: não há amostra para os indicadores.
    assert resumos["resumo_i01"].empty
    assert resumos["resumo_i10"].empty
    assert pd.isna(resumos["resumo_i06"].iloc[0]["variacao_pp"])
    assert (
        resumos["resumo_i06"].iloc[0]["status_amostra"]
        == "amostra insuficiente"
    )
    assert sequencia["sequencia_atual"] == 0
    assert sequencia["status_amostra"] == "amostra insuficiente"
    with sqlite3.connect(banco) as conexao:
        tabelas = {
            linha[0]
            for linha in conexao.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        ids = conexao.execute(
            "SELECT ids_origem FROM resumo_i05"
        ).fetchone()[0]
    assert {
        "resumo_i01",
        "resumo_i02",
        "resumo_i03",
        "resumo_i04",
        "resumo_i05",
        "resumo_i06",
        "resumo_i10",
    }.issubset(tabelas)
    assert ids == "[]"


def test_preparar_jogadores_normaliza_elenco_e_ignora_sem_id():
    tabela = preparar_jogadores(
        [
            {
                "id": "9",
                "alias": "TenZ",
                "real_name": "Tyson Ngo",
                "country": "ca",
                "role": "Player",
                "is_captain": True,
                "is_staff": False,
                "url": "https://www.vlr.gg/player/9/tenz",
                "avatar": "https://owcdn.net/img/tenz.png",
            },
            {"id": "", "alias": "Sem ID"},
            {"id": "9", "alias": "Duplicado"},
        ],
        team_id="2",
        team_name="Sentinels",
        atualizado_em="2026-12-10T10:00:00-03:00",
    )

    assert list(tabela.columns) == list(COLUNAS_JOGADOR)
    assert tabela["id_jogador"].tolist() == ["9"]
    linha = tabela.iloc[0]
    assert linha["alias"] == "TenZ"
    assert linha["team_id"] == "2"
    assert bool(linha["capitao"]) is True
    assert bool(linha["comissao"]) is False
    assert linha["atualizado_em"] == "2026-12-10T10:00:00-03:00"


def test_preparar_jogadores_rejeita_elenco_invalido():
    with pytest.raises(ValueError, match="lista de elenco"):
        preparar_jogadores(None, "1", "Equipe")
    with pytest.raises(ValueError, match="integrante inválido"):
        preparar_jogadores([None], "1", "Equipe")


def test_funcao_indica_comissao_usa_cargo_quando_is_staff_falha():
    assert funcao_indica_comissao({"role": "head coach", "is_staff": False}) is True
    assert funcao_indica_comissao({"role": "manager", "is_staff": False}) is True
    assert funcao_indica_comissao({"role": "Inactive", "is_staff": False}) is False
    assert funcao_indica_comissao({"role": "", "is_staff": False}) is False


def test_preparar_jogadores_marca_comissao_pela_funcao():
    tabela = preparar_jogadores(
        [
            {"id": "1", "alias": "Coach", "role": "assistant coach", "is_staff": False},
            {"id": "2", "alias": "Jogador", "role": "", "is_staff": False},
        ],
        team_id="2",
        team_name="Equipe",
        atualizado_em="2026-12-10T10:00:00-03:00",
    )

    comissao = dict(zip(tabela["alias"], tabela["comissao"]))
    assert bool(comissao["Coach"]) is True
    assert bool(comissao["Jogador"]) is False


def test_persistir_e_carregar_jogadores_preserva_outras_equipes(tmp_path):
    banco = tmp_path / "sige.sqlite"
    persistir_jogadores(
        [{"id": "9", "alias": "TenZ"}],
        "1",
        "Sentinels",
        banco,
        atualizado_em="2026-12-10T10:00:00",
    )
    persistir_jogadores(
        [{"id": "2", "alias": "Aspas"}],
        "2",
        "LOUD",
        banco,
        atualizado_em="2026-12-10T10:00:00",
    )

    todos = carregar_jogadores(caminho_banco=banco)
    assert todos["id_jogador"].tolist() == ["9", "2"]
    assert carregar_jogadores(team_id="2", caminho_banco=banco)["alias"].tolist() == [
        "Aspas"
    ]

    # Reencontrar o mesmo jogador em outra equipe atualiza a linha, sem duplicar.
    persistir_jogadores(
        [{"id": "9", "alias": "TenZ"}],
        "3",
        "NRG",
        banco,
        atualizado_em="2026-12-11T10:00:00",
    )
    todos = carregar_jogadores(caminho_banco=banco)
    assert len(todos) == 2
    assert carregar_jogadores(team_id="3", caminho_banco=banco)["alias"].tolist() == [
        "TenZ"
    ]
    assert carregar_jogadores(team_id="1", caminho_banco=banco).empty


def test_carregar_jogadores_sem_banco_retorna_tabela_vazia(tmp_path):
    tabela = carregar_jogadores(caminho_banco=tmp_path / "nao-existe.sqlite")

    assert tabela.empty
    assert list(tabela.columns) == list(COLUNAS_JOGADOR)
