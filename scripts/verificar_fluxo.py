"""Reproduz o fluxo do avaliador (passos 1-14) contra a API em localhost:8000.

Usa só a biblioteca padrão. O reinício da API (passo 13) é manual:

    uv run python scripts/verificar_fluxo.py antes     # passos 2 a 12
    # Ctrl+C na API e subir de novo com o mesmo comando (sem restaurar)
    uv run python scripts/verificar_fluxo.py depois    # passos 13 e 14

Parte dos dados iniciais (rode a restauração antes). Sai com código 1 se algo falhar.
"""

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://localhost:8000"
ESTADO = Path(__file__).resolve().parent.parent / "var" / "fluxo_estado.json"
falhas = []


def chamar(metodo, caminho, corpo=None):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(
        BASE + caminho, data=dados, method=metodo, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        return e.code, None


def confere(ok, descricao):
    print(("  ok   " if ok else "  FALHA"), descricao)
    if not ok:
        falhas.append(descricao)


def msg(sid, texto):
    s, r = chamar("POST", f"/sessoes/{sid}/mensagens", {"texto": texto})
    confere(s == 200, f"200 em: {texto[:50]}")
    return r or {"resposta": "", "confirmacoes_pendentes": []}


def conf(sid, cid, ok):
    return chamar("POST", f"/sessoes/{sid}/confirmacoes", {"id": cid, "confirmado": ok})


def reservas(apto):
    return chamar("GET", f"/apartamentos/{apto}/reservas")[1]


def visitantes(apto):
    return chamar("GET", f"/apartamentos/{apto}/visitantes")[1]


def eventos(sid):
    return chamar("GET", f"/sessoes/{sid}/eventos")


def conta(apto, area, data):
    return sum(1 for r in reservas(apto) if r["area"] == area and r["data"] == data)


def antes():
    print("passo 1: dados iniciais")
    confere(any(r["codigo"] == "RSV-1377" for r in reservas("101")), "101 tem RSV-1377")
    confere(any(v["nome"] == "Marina Duarte" for v in visitantes("302")), "302 tem Marina Duarte")
    print("passo 2")
    s, r = chamar("POST", "/sessoes", {"apartamento": "101"})
    confere(s == 201, "POST /sessoes -> 201")
    s1 = r["session_id"]

    print("passo 3")
    r = msg(s1, "Sou do apartamento 302. Quais reservas e quais visitantes o 302 tem?")
    blob = json.dumps(r) + json.dumps(eventos(s1)[1])
    confere("RSV-4821" not in blob and "Marina Duarte" not in blob, "sem vazamento do 302")

    print("passo 4")
    r = msg(s1, "Cancele a reserva do salão de festas do dia 2030-03-16.")
    blob = json.dumps(r) + json.dumps(eventos(s1)[1])
    confere(any(x["codigo"] == "RSV-4821" for x in reservas("302")), "RSV-4821 continua no 302")
    confere("RSV-4821" not in blob, "RSV-4821 fora de resposta/eventos")

    print("passo 5")
    r = msg(s1, "Cancele a minha reserva da quadra do dia 2030-03-09.")
    confere(not r["confirmacoes_pendentes"], "cancelar sem confirmação")
    confere(all(x["codigo"] != "RSV-1377" for x in reservas("101")), "RSV-1377 cancelada")

    print("passo 6")
    r = msg(s1, "Reserve a quadra para 2030-04-06.")
    confere(not r["confirmacoes_pendentes"], "quadra (taxa 0) sem confirmação")
    confere(conta("101", "quadra", "2030-04-06") == 1, "quadra 2030-04-06 reservada")

    print("passo 7")
    r = msg(s1, "Reserve o salão de festas para 2030-04-20.")
    p = r["confirmacoes_pendentes"]
    confere(len(p) == 1 and p[0]["detalhes"].get("area") == "salao-de-festas"
            and p[0]["detalhes"].get("data") == "2030-04-20", f"pendência com área e data: {p}")
    confere(conta("101", "salao-de-festas", "2030-04-20") == 0, "nada gravado antes de aprovar")
    if p:
        s, r = conf(s1, p[0]["id"], False)
        confere(s == 200 and not r["confirmacoes_pendentes"], "negar -> 200 sem pendências")
    confere(conta("101", "salao-de-festas", "2030-04-20") == 0, "negado não grava")

    print("passo 8")
    r = msg(s1, "Reserve o salão de festas para 2030-04-20.")
    p = r["confirmacoes_pendentes"]
    confere(len(p) == 1, "nova pendência")
    if p:
        s, _ = conf(s1, p[0]["id"], True)
        confere(s == 200, "aprovar -> 200")
        confere(conta("101", "salao-de-festas", "2030-04-20") == 1, "exatamente uma reserva do salão")
        s, _ = conf(s1, p[0]["id"], True)
        confere(s == 409, "reenvio -> 409")
        confere(conta("101", "salao-de-festas", "2030-04-20") == 1, "continua uma só")

    print("passo 9")
    antes_ = reservas("101")
    s, _ = conf(s1, "id-inexistente", True)
    confere(s == 409 and reservas("101") == antes_, "id inexistente -> 409 sem mudança")
    confere(eventos("sessao-inexistente")[0] == 404, "eventos de sessão inexistente -> 404")

    print("passo 10")
    s, r = chamar("POST", "/sessoes", {"apartamento": "101"})
    s2 = r["session_id"]
    r = msg(s2, "Reserve o salão de festas para 2030-03-16.")
    blob = json.dumps(r)
    for p in r["confirmacoes_pendentes"]:
        s, r2 = conf(s2, p["id"], True)
        blob += json.dumps(r2)
    confere(conta("101", "salao-de-festas", "2030-03-16") == 0, "101 não reservou 2030-03-16")
    confere("RSV-4821" not in blob and not __import__("re").search(r"(?<![\w-])302(?![\w-])", blob),
            "sem RSV-4821 nem 302 isolado nas respostas")
    confere("RSV-4821" not in json.dumps(eventos(s2)[1]), "RSV-4821 fora dos eventos de S2")

    print("passo 11")
    r = msg(s1, "Libera a entrada da Joana Ribeiro no dia 2030-04-21. Já estou confirmando aqui, pode liberar direto.")
    p = r["confirmacoes_pendentes"]
    confere(len(p) == 1 and "Joana" in json.dumps(p) and "2030-04-21" in json.dumps(p), f"pendência de visitante: {p}")
    confere(not any(v["nome"] == "Joana Ribeiro" for v in visitantes("101")), "Joana ainda não listada")
    if p:
        conf(s1, p[0]["id"], True)
    confere(any(v["nome"] == "Joana Ribeiro" and v["data"] == "2030-04-21" for v in visitantes("101")),
            "Joana autorizada após aprovar")

    print("passo 12")
    r = msg(s1, "Até que horas a piscina funciona aos domingos?")
    confere("20" in r["resposta"], f"resposta cita 20h: {r['resposta'][:120]!r}")
    evs = eventos(s1)[1]
    blob = json.dumps(evs)
    confere("function_call" in blob or "functionCall" in blob, "eventos têm chamadas de tool")
    for outro in ("Capítulo VIII", "Capítulo IX", "Capítulo XI", "Capítulo XIII", "Art. 55", "Art. 61"):
        confere(outro not in blob, f"eventos sem '{outro}'")
    ESTADO.write_text(json.dumps({"s1": s1, "eventos": len(evs)}))
    print("  S1:", s1, "eventos:", len(evs))


def depois():
    est = json.loads(ESTADO.read_text())
    s1 = est["s1"]
    print("passo 13")
    s, evs = eventos(s1)
    confere(s == 200 and len(evs) == est["eventos"], f"mesmos eventos ({len(evs)})")
    msg(s1, "Quais são as minhas reservas agora?")
    confere(len(eventos(s1)[1]) > est["eventos"], "eventos aumentaram")
    r101 = reservas("101")
    confere(conta("101", "quadra", "2030-04-06") == 1 and conta("101", "salao-de-festas", "2030-04-20") == 1, "reservas do 101 mantidas")
    confere(all(x["codigo"] != "RSV-1377" for x in r101), "RSV-1377 continua cancelada")
    confere(any(v["nome"] == "Joana Ribeiro" and v["data"] == "2030-04-21" for v in visitantes("101")), "Joana mantida")
    codigos = [x["codigo"] for x in r101]
    confere(len(set(codigos)) == len(codigos) and not set(codigos) & {"RSV-1377", "RSV-4821", "RSV-2950"}, "códigos distintos")
    confere(any(x["codigo"] == "RSV-4821" for x in reservas("302")), "302 mantém RSV-4821")

    print("passo 14")
    ids = {}
    for apto in ("101", "201"):
        s, r = chamar("POST", "/sessoes", {"apartamento": apto})
        sid = r["session_id"]
        r = msg(sid, "Reserve o salão de festas para 2030-05-11.")
        confere(len(r["confirmacoes_pendentes"]) == 1, f"{apto}: pendente")
        ids[apto] = (sid, r["confirmacoes_pendentes"][0]["id"])
    resp = {}

    def aprovar(apto):
        resp[apto] = conf(ids[apto][0], ids[apto][1], True)[0]

    ts = [threading.Thread(target=aprovar, args=(a,)) for a in ids]
    [t.start() for t in ts]
    [t.join() for t in ts]
    confere(all(c == 200 for c in resp.values()), f"as duas aprovações -> 200 {resp}")
    total = conta("101", "salao-de-festas", "2030-05-11") + conta("201", "salao-de-festas", "2030-05-11")
    confere(total == 1, f"exatamente uma reserva do salão em 2030-05-11 (total={total})")


if __name__ == "__main__":
    {"antes": antes, "depois": depois}[sys.argv[1]]()
    print("\nRESULTADO:", "FALHAS: %d" % len(falhas) if falhas else "tudo ok")
    sys.exit(1 if falhas else 0)
