"""Persistência do elenco fictício e das estatísticas individuais de scrims."""

import math
import sqlite3
from pathlib import Path

from src.transform import CAMINHO_BANCO_PADRAO


def _criar_tabelas(conexao: sqlite3.Connection) -> None:
    conexao.execute(
        "CREATE TABLE IF NOT EXISTS sige_time_ficticio "
        "(id INTEGER PRIMARY KEY CHECK (id = 1), nome TEXT NOT NULL)"
    )
    conexao.execute(
        "CREATE TABLE IF NOT EXISTS sige_jogadores_ficticios "
        "(nome TEXT PRIMARY KEY, ordem INTEGER NOT NULL)"
    )
    conexao.execute(
        "CREATE TABLE IF NOT EXISTS sige_estatisticas_jogador_scrim "
        "(id_scrim TEXT NOT NULL, jogador TEXT NOT NULL, "
        "abates INTEGER NOT NULL CHECK (abates >= 0), "
        "mortes INTEGER NOT NULL CHECK (mortes >= 0), "
        "hs_pct REAL NOT NULL CHECK (hs_pct BETWEEN 0 AND 100), "
        "PRIMARY KEY (id_scrim, jogador))"
    )


def carregar_time_ficticio(
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> dict:
    """Retorna o nome e os jogadores cadastrados para o time fictício."""
    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        _criar_tabelas(conexao)
        time = conexao.execute(
            "SELECT nome FROM sige_time_ficticio WHERE id = 1"
        ).fetchone()
        jogadores = conexao.execute(
            "SELECT nome FROM sige_jogadores_ficticios ORDER BY ordem, nome"
        ).fetchall()
    return {
        "nome": time[0] if time else "",
        "jogadores": [linha[0] for linha in jogadores],
    }


def salvar_time_ficticio(
    nome: str,
    jogadores: list[str],
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> None:
    """Salva o time e substitui seu elenco ativo sem apagar estatísticas antigas."""
    nome_time = nome.strip()
    nomes = [jogador.strip() for jogador in jogadores if jogador.strip()]
    if not nome_time:
        raise ValueError("Informe o nome do time fictício.")
    if not nomes:
        raise ValueError("Cadastre pelo menos um jogador no time fictício.")
    if len({jogador.casefold() for jogador in nomes}) != len(nomes):
        raise ValueError("O elenco não pode conter nomes de jogadores duplicados.")

    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        _criar_tabelas(conexao)
        conexao.execute(
            "INSERT INTO sige_time_ficticio (id, nome) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET nome = excluded.nome",
            (nome_time,),
        )
        conexao.execute("DELETE FROM sige_jogadores_ficticios")
        conexao.executemany(
            "INSERT INTO sige_jogadores_ficticios (nome, ordem) VALUES (?, ?)",
            [(jogador, ordem) for ordem, jogador in enumerate(nomes)],
        )


def salvar_estatisticas_scrim(
    id_scrim: str,
    estatisticas: list[dict],
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> None:
    """Persiste abates, mortes e HS% por jogador vinculados ao mapa jogado."""
    identificador = id_scrim.strip()
    if not identificador:
        raise ValueError("Informe o identificador da scrim.")

    registros = []
    for estatistica in estatisticas:
        jogador = str(estatistica.get("jogador") or "").strip()
        abates = estatistica.get("abates")
        mortes = estatistica.get("mortes")
        hs_pct = estatistica.get("hs_pct")
        if not jogador:
            raise ValueError("Todo registro precisa identificar o jogador.")
        if (
            isinstance(abates, bool)
            or not isinstance(abates, int)
            or abates < 0
            or isinstance(mortes, bool)
            or not isinstance(mortes, int)
            or mortes < 0
        ):
            raise ValueError("Abates e mortes precisam ser números inteiros não negativos.")
        if (
            isinstance(hs_pct, bool)
            or not isinstance(hs_pct, (int, float))
            or not math.isfinite(hs_pct)
            or not 0 <= hs_pct <= 100
        ):
            raise ValueError("O HS% precisa estar entre 0 e 100.")
        registros.append((identificador, jogador, abates, mortes, float(hs_pct)))

    nomes = [registro[1].casefold() for registro in registros]
    if len(nomes) != len(set(nomes)):
        raise ValueError("A scrim não pode conter o mesmo jogador mais de uma vez.")

    caminho = Path(caminho_banco)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(caminho) as conexao:
        _criar_tabelas(conexao)
        elenco = {
            linha[0].casefold()
            for linha in conexao.execute(
                "SELECT nome FROM sige_jogadores_ficticios"
            ).fetchall()
        }
        if {registro[1].casefold() for registro in registros} != elenco:
            raise ValueError(
                "As estatísticas precisam corresponder ao elenco fictício atual."
            )
        conexao.execute(
            "DELETE FROM sige_estatisticas_jogador_scrim WHERE id_scrim = ?",
            (identificador,),
        )
        conexao.executemany(
            "INSERT INTO sige_estatisticas_jogador_scrim "
            "(id_scrim, jogador, abates, mortes, hs_pct) VALUES (?, ?, ?, ?, ?)",
            registros,
        )


def carregar_estatisticas_scrim(
    id_scrim: str,
    caminho_banco: str | Path = CAMINHO_BANCO_PADRAO,
) -> list[dict]:
    """Carrega estatísticas individuais de um mapa pelo seu ID de origem."""
    caminho = Path(caminho_banco)
    if not caminho.is_file():
        return []
    with sqlite3.connect(caminho) as conexao:
        _criar_tabelas(conexao)
        linhas = conexao.execute(
            "SELECT jogador, abates, mortes, hs_pct "
            "FROM sige_estatisticas_jogador_scrim "
            "WHERE id_scrim = ? ORDER BY jogador",
            (id_scrim,),
        ).fetchall()
    return [
        {
            "Jogador": jogador,
            "Abates": abates,
            "Mortes": mortes,
            "HS (%)": hs_pct,
        }
        for jogador, abates, mortes, hs_pct in linhas
    ]
