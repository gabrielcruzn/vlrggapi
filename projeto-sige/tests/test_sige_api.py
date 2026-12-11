import sqlite3

import pytest
from fastapi import HTTPException
from src import sige_api


def test_endpoint_kpis_devolve_resumos_json_sem_credenciais(tmp_path, monkeypatch):
    banco = tmp_path / "sige.sqlite"
    monkeypatch.setattr(sige_api, "CAMINHO_BANCO_PADRAO", banco)
    with sqlite3.connect(banco) as conexao:
        conexao.execute("CREATE TABLE resumo_i01 (mapa TEXT, scrims INTEGER)")
        conexao.execute("INSERT INTO resumo_i01 VALUES ('Bind', 5)")

    resposta = sige_api.consultar_kpis()

    assert resposta["schema_version"] == "1.0"
    assert resposta["kpis"]["resumo_i01"] == [{"mapa": "Bind", "scrims": 5}]


def test_endpoint_kpis_sem_banco_retorna_indisponivel(tmp_path, monkeypatch):
    monkeypatch.setattr(sige_api, "CAMINHO_BANCO_PADRAO", tmp_path / "ausente.sqlite")

    with pytest.raises(HTTPException) as erro:
        sige_api.consultar_kpis()

    assert erro.value.status_code == 503


def test_endpoint_documenta_o_esquema_sem_autenticacao():
    operacao = sige_api.app.openapi()["paths"]["/api/v1/kpis"]["get"]

    assert "security" not in operacao
    assert "200" in operacao["responses"]
