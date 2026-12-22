"""Configuração central: caminhos, nomes e modelos."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

DADOS_DIR = RAIZ / "dados"
VAR_DIR = RAIZ / "var"  # estado em runtime (ignorado pelo git)
VAR_DIR.mkdir(exist_ok=True)

DB_CONDOMINIO = VAR_DIR / "condominio.sqlite"  # reservas e visitantes
DB_SESSOES = VAR_DIR / "sessoes.sqlite"  # sessões/eventos do ADK

APP_NAME = "residencial_aurora"

# Cada agente tem seu modelo, todos configuráveis por .env. Os padrões espalham
# os agentes por modelos diferentes porque o plano gratuito do AI Studio limita
# as requisições por minuto POR MODELO (ver README).
MODELO_PRINCIPAL = os.environ.get("AURORA_MODELO_PRINCIPAL", "gemini-2.5-flash")
MODELO_RESERVAS = os.environ.get("AURORA_MODELO_RESERVAS", "gemini-3-flash-preview")
MODELO_VISITANTES = os.environ.get("AURORA_MODELO_VISITANTES", "gemini-3.5-flash-lite")
MODELO_REGULAMENTO = os.environ.get("AURORA_MODELO_REGULAMENTO", "gemini-2.5-flash-lite")
