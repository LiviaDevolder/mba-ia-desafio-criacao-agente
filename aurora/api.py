"""API FastAPI do assistente (contrato do enunciado)."""

import asyncio
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from google.adk import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types
from pydantic import BaseModel

from . import db
from .agentes import app as adk_app
from .config import APP_NAME, DB_SESSOES

CONFIRMACAO = "adk_request_confirmation"  # nome da function_call de pedido de confirmação

servico_sessoes = SqliteSessionService(str(DB_SESSOES))  # persiste eventos e state (Garantia 3)
runner = Runner(app=adk_app, session_service=servico_sessoes)
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)  # uma execução por sessão


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.iniciar()  # cria tabelas se faltarem; NÃO apaga dados (reinício preserva tudo)
    yield


api = FastAPI(title="Assistente do Residencial Aurora", lifespan=lifespan)
# alias para `uvicorn aurora.api:app`
app = api


class NovaSessao(BaseModel):
    apartamento: str


class Mensagem(BaseModel):
    texto: str


class RespostaConfirmacao(BaseModel):
    id: str
    confirmado: bool


def _user_id(apartamento: str) -> str:
    return f"apto-{apartamento}"


async def _sessao(session_id: str):
    """Carrega a sessão do ADK ou responde 404."""
    apto = db.apartamento_da_sessao(session_id)
    sessao = None
    if apto:
        sessao = await servico_sessoes.get_session(
            app_name=APP_NAME, user_id=_user_id(apto), session_id=session_id
        )
    if sessao is None:
        raise HTTPException(404, "Sessão não encontrada")
    return apto, sessao


def pendentes(sessao) -> list[dict]:
    """Confirmações pendentes = pedidos de confirmação sem resposta, lidos dos eventos
    gravados (por isso sobrevivem a reinícios)."""
    respondidas = {
        fr.id
        for ev in sessao.events
        for fr in (ev.get_function_responses() or [])
        if fr.name == CONFIRMACAO
    }
    saida = []
    for ev in sessao.events:
        for fc in ev.get_function_calls() or []:
            if fc.name != CONFIRMACAO or fc.id in respondidas:
                continue
            original = (fc.args or {}).get("originalFunctionCall", {})
            detalhes = dict(original.get("args") or {})
            saida.append({"id": fc.id, "acao": original.get("name", ""), "detalhes": detalhes})
    return saida


def _texto_final(eventos) -> str:
    partes = []
    for ev in eventos:
        if ev.partial or ev.author == "user" or not ev.content or not ev.content.parts:
            continue
        if ev.get_function_calls() or ev.get_function_responses():
            continue
        partes += [p.text for p in ev.content.parts if p.text and not p.thought]
    texto = "\n".join(partes).strip()
    if texto:
        return texto
    # Se o modelo principal não escreveu o texto final, usa a resposta do especialista (AgentTool).
    for ev in reversed(eventos):
        for fr in ev.get_function_responses() or []:
            if fr.name == "especialista_regulamento":
                return str((fr.response or {}).get("result", "")).strip()
    return ""


async def _executar(session_id: str, apto: str, conteudo: types.Content) -> dict:
    eventos = []
    async for ev in runner.run_async(
        user_id=_user_id(apto), session_id=session_id, new_message=conteudo
    ):
        eventos.append(ev)
    sessao = await servico_sessoes.get_session(
        app_name=APP_NAME, user_id=_user_id(apto), session_id=session_id
    )
    return {"resposta": _texto_final(eventos), "confirmacoes_pendentes": pendentes(sessao)}


@api.post("/sessoes", status_code=201)
async def criar_sessao(corpo: NovaSessao):
    session_id = str(uuid.uuid4())
    # O apartamento entra no state UMA vez, aqui; nenhuma tool o escreve depois.
    await servico_sessoes.create_session(
        app_name=APP_NAME,
        user_id=_user_id(corpo.apartamento),
        session_id=session_id,
        state={"apartamento": corpo.apartamento},
    )
    db.registrar_sessao(session_id, corpo.apartamento)
    return {"session_id": session_id}


@api.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, corpo: Mensagem):
    apto, _ = await _sessao(session_id)
    async with _locks[session_id]:
        conteudo = types.Content(role="user", parts=[types.Part(text=corpo.texto)])
        return await _executar(session_id, apto, conteudo)


@api.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(session_id: str, corpo: RespostaConfirmacao):
    apto, _ = await _sessao(session_id)
    async with _locks[session_id]:
        # Relê dentro do lock: um reenvio da mesma resposta já a vê como respondida.
        _, sessao = await _sessao(session_id)
        if corpo.id not in {p["id"] for p in pendentes(sessao)}:
            raise HTTPException(409, "Não há confirmação pendente com esse id nesta sessão")
        resposta = types.Part(
            function_response=types.FunctionResponse(
                id=corpo.id, name=CONFIRMACAO, response={"confirmed": corpo.confirmado}
            )
        )
        return await _executar(session_id, apto, types.Content(role="user", parts=[resposta]))


@api.get("/sessoes/{session_id}/eventos")
async def eventos(session_id: str):
    _, sessao = await _sessao(session_id)
    return [ev.model_dump(mode="json", by_alias=True, exclude_none=True) for ev in sessao.events]


@api.get("/apartamentos/{numero}/reservas")
async def reservas(numero: str):
    return db.reservas_do_apartamento(numero)


@api.get("/apartamentos/{numero}/visitantes")
async def visitantes(numero: str):
    return db.visitantes_do_apartamento(numero)
