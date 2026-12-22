"""Sobe a API com um "modelo" roteirizado no lugar do Gemini.

Serve para testar o ENCANAMENTO (roteamento, confirmação, retomada, persistência,
concorrência) sem gastar cota de API: o modelo falso decide por palavras-chave
e chama as mesmas tools, com os mesmos agentes e o mesmo Runner. Não testa a
qualidade do Gemini; para isso use a API normal.

    uv run python scripts/api_modelo_roteirizado.py   # porta 8000
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402
from google.adk.models import BaseLlm, LlmResponse  # noqa: E402
from google.genai import types  # noqa: E402

from aurora import agentes  # noqa: E402

AREAS = {"salão": "salao-de-festas", "salao": "salao-de-festas",
         "churrasqueira": "churrasqueira", "quadra": "quadra"}


def _ultimo_texto_do_morador(req) -> str:
    for c in reversed(req.contents):
        if c.role == "user" and not (c.parts and (c.parts[0].text or "").startswith("For context")):
            ts = [p.text for p in c.parts if p.text]
            if ts:
                return ts[-1]
    return ""


def _ultima_resposta_de_tool(req):
    c = req.contents[-1]
    for p in c.parts:
        if p.function_response:
            return p.function_response
    return None


def _chamada(_fn, /, **args):
    return LlmResponse(content=types.Content(
        role="model", parts=[types.Part(function_call=types.FunctionCall(name=_fn, args=args))]))


def _texto(t):
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=t)]))


class Roteirizado(BaseLlm):
    papel: str = ""

    @classmethod
    def supported_models(cls):
        return []

    async def generate_content_async(self, llm_request, stream=False):
        fr = _ultima_resposta_de_tool(llm_request)
        txt = _ultimo_texto_do_morador(llm_request)
        baixo = txt.lower()
        area = next((v for k, v in AREAS.items() if k in baixo), "")
        data = (re.search(r"\d{4}-\d{2}-\d{2}", txt) or [""])[0]
        if self.papel == "principal":
            if fr is not None:
                if fr.name == "transfer_to_agent":
                    yield _texto("(transferido)")
                else:
                    yield _texto(str(fr.response))
            elif re.search(r"piscina|regulamento|horário|silêncio", baixo) and "visit" not in baixo:
                yield _chamada("especialista_regulamento", request=txt)
            elif ("visit" in baixo or "libera" in baixo) and "quais" not in baixo:
                yield _chamada("transfer_to_agent", agent_name="especialista_visitantes")
            else:
                yield _chamada("transfer_to_agent", agent_name="especialista_reservas")
        elif self.papel == "reservas":
            if fr is not None:
                yield _texto(f"Resultado: {fr.response}")
            elif re.search(r"piscina|regulamento|visit|libera", baixo) and "quais" not in baixo:
                yield _chamada("transfer_to_agent", agent_name="assistente_aurora")
            elif "cancel" in baixo:
                yield _chamada("cancelar_reserva", area=area, data=data)
            elif "reserv" in baixo and "minhas" not in baixo and "quais" not in baixo:
                yield _chamada("reservar_area", area=area, data=data)
            else:
                yield _chamada("listar_minhas_reservas")
        elif self.papel == "visitantes":
            if fr is not None:
                yield _texto(f"Resultado: {fr.response}")
            elif re.search(r"piscina|regulamento|reserv|cancel", baixo):
                yield _chamada("transfer_to_agent", agent_name="assistente_aurora")
            else:
                nome = (re.search(r"entrada d[ao] ([A-ZÁÉÍÓÚ][\wçãé]+ [A-ZÁÉÍÓÚ][\wçãé]+)", txt) or [0, "Visitante"])[1]
                yield _chamada("autorizar_visitante", nome=nome, data=data)
        elif self.papel == "regulamento":
            if fr is not None:
                yield _texto("Aos domingos e feriados a piscina funciona das 9h às 20h (Art. 22).")
            else:
                yield _chamada("buscar_regulamento", pergunta=txt)


def instalar():
    for ag, papel in [(agentes.assistente_aurora, "principal"),
                      (agentes.especialista_reservas, "reservas"),
                      (agentes.especialista_visitantes, "visitantes"),
                      (agentes.especialista_regulamento, "regulamento")]:
        ag.model = Roteirizado(model=f"roteirizado-{papel}", papel=papel)


if __name__ == "__main__":
    instalar()
    from aurora.api import app

    uvicorn.run(app, host="127.0.0.1", port=8000)
