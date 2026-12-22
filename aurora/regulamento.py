"""Consulta ao regulamento por trechos (Garantia 4).

O texto completo nunca entra em instruções nem no histórico: ele é dividido em
artigos na carga e a tool devolve apenas os poucos artigos mais relevantes
para a pergunta (busca lexical TF-IDF, sem dependências externas).
"""

import math
import re
import unicodedata
from collections import Counter
from functools import lru_cache

from .config import DADOS_DIR

_STOP = set(
    "a o as os um uma de do da dos das em no na nos nas por para com sem que e ou se ao aos "
    "qual quais quando como onde ate horas hora funciona funcionam sao ser tem ha mais muito "
    "posso pode podem meu minha ja nao sim eh sobre".split()
)


def _norm(txt: str) -> str:
    txt = unicodedata.normalize("NFD", txt.lower())
    return "".join(c for c in txt if unicodedata.category(c) != "Mn")


def _tokens(txt: str) -> list[str]:
    out = []
    for t in re.findall(r"[a-z0-9]+", _norm(txt)):
        if t in _STOP or len(t) < 2:
            continue
        if len(t) > 4 and t.endswith("s"):  # plural simples
            t = t[:-1]
        out.append(t)
    return out


@lru_cache(maxsize=1)
def _artigos() -> list[dict]:
    """Divide dados/regulamento.md em artigos, cada um com o título do capítulo."""
    texto = (DADOS_DIR / "regulamento.md").read_text(encoding="utf-8")
    capitulo, atual, itens = "", None, []
    for bloco in re.split(r"\n\s*\n", texto):
        bloco = bloco.strip()
        if bloco.startswith("## "):
            capitulo = bloco[3:].strip()
            atual = None
        elif bloco.startswith("**Art."):
            atual = {"capitulo": capitulo, "texto": bloco}
            itens.append(atual)
        elif bloco and atual is not None:  # incisos/parágrafos continuam o artigo
            atual["texto"] += "\n" + bloco
    for it in itens:
        it["tokens"] = Counter(_tokens(it["capitulo"] + " " + it["texto"]))
        it["tokens_cap"] = set(_tokens(it["capitulo"]))
    return itens


def buscar(pergunta: str, maximo: int = 3) -> list[dict]:
    artigos = _artigos()
    consulta = set(_tokens(pergunta))
    if not consulta:
        return []
    n = len(artigos)
    df = Counter(t for a in artigos for t in a["tokens"])
    pontuados = []
    for a in artigos:
        score = 0.0
        for t in consulta:
            if t in a["tokens"]:
                score += (1 + math.log(a["tokens"][t])) * math.log(1 + n / df[t])
            if t in a["tokens_cap"]:  # o assunto do capítulo pesa mais
                score += 2 * math.log(1 + n / max(df[t], 1))
        if score:
            pontuados.append((score, a))
    pontuados.sort(key=lambda x: -x[0])
    if not pontuados:
        return []
    # Só o capítulo do melhor resultado: nada de trechos de outros assuntos.
    capitulo = pontuados[0][1]["capitulo"]
    mesmos = [a for _, a in pontuados if a["capitulo"] == capitulo]
    return [{"capitulo": a["capitulo"], "artigo": a["texto"]} for a in mesmos[:maximo]]
