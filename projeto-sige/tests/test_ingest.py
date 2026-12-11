import json

from src import ingest


class RespostaSimulada:
    def __init__(self, dados):
        self.dados = dados

    def raise_for_status(self):
        return None

    def json(self):
        return self.dados


def test_coletar_dados_salva_snapshots_de_todos_os_endpoints(monkeypatch, tmp_path):
    chamadas = []

    def get_simulado(url, params, timeout):
        chamadas.append((url, params, timeout))
        return RespostaSimulada({"data": {"endpoint": url}})

    monkeypatch.setattr(ingest.requests, "get", get_simulado)

    arquivos = ingest.coletar_dados("http://api.test/", tmp_path)

    assert len(arquivos) == len(ingest.ENDPOINTS)
    assert {c[0].removeprefix("http://api.test") for c in chamadas} == {
        rota for rota, _ in ingest.ENDPOINTS.values()
    }
    assert any(url == "http://api.test/v2/events" for url, _, _ in chamadas)
    assert all(json.loads(arquivo.read_text(encoding="utf-8"))["data"] for arquivo in arquivos)


def test_coletar_dados_sinaliza_falha_de_endpoint(monkeypatch, tmp_path):
    def get_falha(*args, **kwargs):
        raise ingest.requests.ConnectionError("API indisponível")

    monkeypatch.setattr(ingest.requests, "get", get_falha)

    try:
        ingest.coletar_dados("http://api.test", tmp_path)
    except RuntimeError as erro:
        assert "coleta terminou com falhas" in str(erro)
    else:
        raise AssertionError("A coleta deve falhar quando um endpoint está indisponível")
