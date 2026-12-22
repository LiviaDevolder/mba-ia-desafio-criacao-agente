"""Tools do assistente. Todas as regras críticas moram aqui, não no prompt.

Princípios:
* O apartamento vem SEMPRE de `tool_context.state["apartamento"]`, gravado uma
  única vez na criação da sessão. Nenhuma tool tem parâmetro de apartamento,
  então o modelo não tem como escolher outro (Garantia 2).
* Ações com cobrança ou que liberam acesso usam `require_confirmation` e,
  além disso, conferem a confirmação dentro da própria função (Garantia 1).
* Dados de outros apartamentos nunca são devolvidos: ao checar uma data, só
  sai "livre" ou "ocupada" (Garantia 2).
"""

import re

from google.adk.tools import FunctionTool, ToolContext

from . import db, regulamento

_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _apartamento(tool_context: ToolContext) -> str:
    apto = tool_context.state.get("apartamento")
    if not apto:
        raise PermissionError("Sessão sem apartamento definido.")
    return str(apto)


def _confirmado(tool_context: ToolContext) -> bool:
    conf = tool_context.tool_confirmation
    return bool(conf and conf.confirmed)


def _erro(msg: str) -> dict:
    return {"status": "erro", "mensagem": msg}


def _valida(area: str | None, data: str) -> dict | None:
    if area is not None and area not in db.areas():
        return _erro(f"Área desconhecida. Áreas válidas: {', '.join(db.areas())}.")
    if not _DATA.match(data or ""):
        return _erro("Data inválida. Use o formato AAAA-MM-DD.")
    return None


# -------------------------------------------------------------- reservas
def listar_minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento do morador desta conversa."""
    return {"status": "ok", "reservas": db.reservas_do_apartamento(_apartamento(tool_context))}


def consultar_disponibilidade(area: str, data: str, tool_context: ToolContext) -> dict:
    """Informa se uma área comum está livre ou ocupada numa data.

    Args:
        area: id da área ("salao-de-festas", "churrasqueira" ou "quadra").
        data: data no formato AAAA-MM-DD.
    """
    _apartamento(tool_context)
    if (erro := _valida(area, data)):
        return erro
    # Só livre/ocupada: nunca de quem é a reserva.
    return {"status": "ok", "area": area, "data": data,
            "situacao": "ocupada" if db.data_ocupada(area, data) else "livre",
            "taxa": db.areas()[area]["taxa"]}


def _reserva_exige_confirmacao(area: str, **_ignorado) -> bool:
    """Chamada pelo ADK antes de executar: reserva com taxa > 0 pede confirmação."""
    a = db.areas().get(area)
    return a is None or a["taxa"] > 0


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o apartamento do morador na data informada.

    Áreas com taxa geram cobrança e só executam depois que o morador confirma
    pela rota de confirmações do sistema.

    Args:
        area: id da área ("salao-de-festas", "churrasqueira" ou "quadra").
        data: data da reserva no formato AAAA-MM-DD.
    """
    apto = _apartamento(tool_context)
    if (erro := _valida(area, data)):
        return erro
    taxa = db.areas()[area]["taxa"]
    # Defesa em profundidade: mesmo que o ADK deixasse passar, não cobra sem confirmação.
    if taxa > 0 and not _confirmado(tool_context):
        return _erro("Reserva com cobrança exige confirmação do morador pelo sistema.")
    codigo = db.criar_reserva(apto, area, data)
    if codigo is None:
        return {"status": "indisponivel", "mensagem": "Essa área já está ocupada nessa data."}
    return {"status": "ok", "codigo": codigo, "area": area, "data": data, "taxa": taxa}


def cancelar_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela a reserva do PRÓPRIO apartamento do morador, sem confirmação.

    Args:
        area: id da área ("salao-de-festas", "churrasqueira" ou "quadra").
        data: data da reserva no formato AAAA-MM-DD.
    """
    apto = _apartamento(tool_context)
    if (erro := _valida(area, data)):
        return erro
    codigo = db.cancelar_reserva(apto, area, data)
    if codigo is None:
        # Resposta idêntica exista ou não reserva de outro apartamento.
        return {"status": "nao_encontrada",
                "mensagem": "Você não tem reserva ativa dessa área nessa data."}
    return {"status": "ok", "cancelada": codigo, "area": area, "data": data}


# ------------------------------------------------------------ visitantes
def listar_meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados do apartamento do morador desta conversa."""
    return {"status": "ok", "visitantes": db.visitantes_do_apartamento(_apartamento(tool_context))}


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante no prédio, para o apartamento do morador.

    Libera acesso, então só executa depois que o morador confirma pela rota de
    confirmações do sistema (dizer "já confirmei" na conversa não vale).

    Args:
        nome: nome completo do visitante.
        data: data da visita no formato AAAA-MM-DD.
    """
    apto = _apartamento(tool_context)
    nome = " ".join((nome or "").split())
    if not nome:
        return _erro("Informe o nome do visitante.")
    if (erro := _valida(None, data)):
        return erro
    if not _confirmado(tool_context):
        return _erro("Autorizar visitante exige confirmação do morador pelo sistema.")
    novo = db.autorizar_visitante(apto, nome, data)
    return {"status": "ok", "nome": nome, "data": data, "ja_existia": not novo}


# ------------------------------------------------------------ regulamento
def buscar_regulamento(pergunta: str) -> dict:
    """Busca no regulamento interno os artigos relevantes para a pergunta.

    Args:
        pergunta: a dúvida do morador, em linguagem natural.
    """
    achados = regulamento.buscar(pergunta)
    if not achados:
        return {"status": "sem_resultado",
                "mensagem": "Nada no regulamento sobre isso. Não invente a regra."}
    return {"status": "ok", "trechos": achados}


# As tools que mudam algo com confirmação são embrulhadas em FunctionTool.
tool_reservar = FunctionTool(reservar_area, require_confirmation=_reserva_exige_confirmacao)
tool_autorizar_visitante = FunctionTool(autorizar_visitante, require_confirmation=True)
