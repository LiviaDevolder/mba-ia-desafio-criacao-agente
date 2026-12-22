"""Restaura reservas e visitantes ao estado de dados/*.json.

Uso: uv run python -m aurora.restaurar            (mantém as sessões)
     uv run python -m aurora.restaurar --sessoes  (apaga também as sessões)
"""

import sys

from . import db
from .config import DB_SESSOES

if __name__ == "__main__":
    db.restaurar()
    if "--sessoes" in sys.argv:
        for sufixo in ("", "-wal", "-shm"):
            DB_SESSOES.with_name(DB_SESSOES.name + sufixo).unlink(missing_ok=True)
        with db.conexao() as con:
            con.execute("DELETE FROM sessoes")
    print("Dados restaurados.")
