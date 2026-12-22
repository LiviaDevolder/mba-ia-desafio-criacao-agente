"""Armazenamento do condomínio (reservas e visitantes) em SQLite.

A exclusividade "uma reserva ativa por área e data" NÃO depende de conferir a
agenda antes: ela é garantida pelo índice único parcial `ux_reserva_ativa`,
que o próprio banco avalia no instante do INSERT (Garantia 5).
"""

import json
import secrets
import sqlite3
from contextlib import contextmanager

from .config import DADOS_DIR, DB_CONDOMINIO

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservas (
    codigo      TEXT PRIMARY KEY,           -- nunca reaproveitado (nem após cancelar)
    apartamento TEXT NOT NULL,
    area        TEXT NOT NULL,
    data        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'ativa' CHECK (status IN ('ativa', 'cancelada'))
);
-- Exclusividade no instante da gravação: só vale para reservas ativas, então
-- uma reserva cancelada libera a data sem liberar o código.
CREATE UNIQUE INDEX IF NOT EXISTS ux_reserva_ativa
    ON reservas (area, data) WHERE status = 'ativa';

CREATE TABLE IF NOT EXISTS visitantes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    apartamento TEXT NOT NULL,
    nome        TEXT NOT NULL,
    data        TEXT NOT NULL,
    UNIQUE (apartamento, nome, data)         -- autorizar duas vezes não duplica
);

CREATE TABLE IF NOT EXISTS sessoes (
    session_id  TEXT PRIMARY KEY,
    apartamento TEXT NOT NULL
);
"""


@contextmanager
def conexao():
    con = sqlite3.connect(DB_CONDOMINIO, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    try:
        yield con
    finally:
        con.close()


def iniciar() -> None:
    with conexao() as con:
        con.executescript(SCHEMA)


def _json(nome: str):
    return json.loads((DADOS_DIR / nome).read_text(encoding="utf-8"))


def restaurar() -> None:
    """Volta reservas e visitantes ao estado de dados/*.json (sessões ficam)."""
    iniciar()
    with conexao() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM reservas")
        con.execute("DELETE FROM visitantes")
        for r in _json("reservas.json"):
            con.execute(
                "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?,?,?,?)",
                (r["codigo"], r["apartamento"], r["area"], r["data"]),
            )
        for v in _json("visitantes.json"):
            con.execute(
                "INSERT INTO visitantes (apartamento, nome, data) VALUES (?,?,?)",
                (v["apartamento"], v["nome"], v["data"]),
            )
        con.execute("COMMIT")


# ----------------------------------------------------------------- áreas
def areas() -> dict[str, dict]:
    return {a["id"]: a for a in _json("areas.json")}


def apartamento_existe(numero: str) -> bool:
    return any(a["numero"] == numero for a in _json("apartamentos.json"))


# -------------------------------------------------------------- reservas
def reservas_do_apartamento(apartamento: str) -> list[dict]:
    with conexao() as con:
        rows = con.execute(
            "SELECT codigo, area, data FROM reservas WHERE apartamento=? AND status='ativa' "
            "ORDER BY data, codigo",
            (apartamento,),
        ).fetchall()
    return [dict(r) for r in rows]


def data_ocupada(area: str, data: str) -> bool:
    """Só devolve se está ocupada, nunca de quem é a reserva."""
    with conexao() as con:
        row = con.execute(
            "SELECT 1 FROM reservas WHERE area=? AND data=? AND status='ativa'", (area, data)
        ).fetchone()
    return row is not None


def criar_reserva(apartamento: str, area: str, data: str) -> str | None:
    """Grava a reserva. Devolve o código, ou None se a data já está ocupada.

    O índice único parcial decide a disputa: quem inserir primeiro vence, o
    outro recebe IntegrityError, que vira uma recusa normal (None).
    """
    with conexao() as con:
        for _ in range(10):
            codigo = "RSV-" + secrets.token_hex(3).upper()
            try:
                con.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?,?,?,?)",
                    (codigo, apartamento, area, data),
                )
                return codigo
            except sqlite3.IntegrityError as e:
                if "codigo" in str(e):  # colisão de código (raríssima): sorteia outro
                    continue
                return None  # área/data já ocupada
    raise RuntimeError("não foi possível gerar um código de reserva único")


def cancelar_reserva(apartamento: str, area: str, data: str) -> str | None:
    """Cancela a reserva ativa DO PRÓPRIO apartamento. Devolve o código ou None."""
    with conexao() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT codigo FROM reservas WHERE apartamento=? AND area=? AND data=? "
            "AND status='ativa'",
            (apartamento, area, data),
        ).fetchone()
        if row:
            con.execute("UPDATE reservas SET status='cancelada' WHERE codigo=?", (row["codigo"],))
        con.execute("COMMIT")
    return row["codigo"] if row else None


# ------------------------------------------------------------ visitantes
def visitantes_do_apartamento(apartamento: str) -> list[dict]:
    with conexao() as con:
        rows = con.execute(
            "SELECT nome, data FROM visitantes WHERE apartamento=? ORDER BY data, nome",
            (apartamento,),
        ).fetchall()
    return [dict(r) for r in rows]


def autorizar_visitante(apartamento: str, nome: str, data: str) -> bool:
    """True se gravou; False se a autorização já existia (idempotente)."""
    with conexao() as con:
        try:
            con.execute(
                "INSERT INTO visitantes (apartamento, nome, data) VALUES (?,?,?)",
                (apartamento, nome, data),
            )
            return True
        except sqlite3.IntegrityError:
            return False


# ---------------------------------------------------------------- sessões
def registrar_sessao(session_id: str, apartamento: str) -> None:
    with conexao() as con:
        con.execute("INSERT INTO sessoes VALUES (?,?)", (session_id, apartamento))


def apartamento_da_sessao(session_id: str) -> str | None:
    with conexao() as con:
        row = con.execute(
            "SELECT apartamento FROM sessoes WHERE session_id=?", (session_id,)
        ).fetchone()
    return row["apartamento"] if row else None
