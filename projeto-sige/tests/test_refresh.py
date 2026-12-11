import pandas as pd
import pytest
from src import refresh


def test_refresh_importa_fontes_e_recalcula_sem_editar_csv(tmp_path, monkeypatch, capsys):
    caminho_scrims = tmp_path / "scrims.csv"
    pd.DataFrame([{"id_scrim": "s1", "adversario": "Rival"}]).to_csv(
        caminho_scrims, index=False
    )
    caminho_apelidos = tmp_path / "apelidos.csv"
    pd.DataFrame(
        [{"apelido": "Rival", "nome_padronizado": "Rival"}]
    ).to_csv(caminho_apelidos, index=False)
    original = caminho_scrims.read_bytes()
    chamadas = []

    def falhar_coleta():
        raise RuntimeError("API indisponível")

    monkeypatch.setattr(refresh.app, "CAMINHO_SCRIMS", caminho_scrims)
    monkeypatch.setattr(refresh.app, "CAMINHO_APELIDOS", caminho_apelidos)
    monkeypatch.setattr(
        refresh,
        "coletar_dados",
        falhar_coleta,
    )
    monkeypatch.setattr(
        refresh.app,
        "_atualizar_resumos_scrims",
        lambda scrims, apelidos: chamadas.append((len(scrims), apelidos.iloc[0, 0]))
        or {"resumo_i01": pd.DataFrame()},
    )

    resultado = refresh.executar_atualizacao()

    assert resultado.keys() == {"resumo_i01"}
    assert chamadas == [(1, "Rival")]
    assert caminho_scrims.read_bytes() == original
    assert "API indisponível" in capsys.readouterr().out


def test_refresh_exige_arquivo_de_scrims(tmp_path, monkeypatch):
    monkeypatch.setattr(
        refresh.app,
        "CAMINHO_SCRIMS",
        tmp_path / "ausente.csv",
    )

    with pytest.raises(FileNotFoundError, match="ausente.csv"):
        refresh.executar_atualizacao()
