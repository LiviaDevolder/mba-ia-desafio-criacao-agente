# Regra é regra: o assistente virtual do Residencial Aurora

API em Python (FastAPI) com um assistente construído em **Google ADK 2.2.0**: um agente principal que distribui o trabalho entre especialistas, com as regras críticas do condomínio implementadas **em código**, não no prompt.

O enunciado original do desafio está na plataforma do curso; este README descreve a solução.

## Arquitetura

```
POST /sessoes/{id}/mensagens ──► Runner (App + SqliteSessionService)
                                     │
                          assistente_aurora  (principal, só roteia)
                           ├─ sub_agent  especialista_reservas
                           ├─ sub_agent  especialista_visitantes
                           └─ AgentTool  especialista_regulamento
```

| Agente | Responsabilidade | Como é acionado | Por quê |
|---|---|---|---|
| `assistente_aurora` | Recebe o morador e encaminha. Não tem tools de dados nem o regulamento nas instruções. | É o `root_agent` do `App`. | Um ponto único de entrada; o morador não precisa saber quem faz o quê. |
| `especialista_reservas` | Reservar, cancelar, listar reservas do próprio apartamento e consultar se uma data está livre. | `sub_agent` (transferência, `transfer_to_agent`). | A tool `reservar_area` pede confirmação. A resposta do morador precisa voltar ao **mesmo agente que pediu** a confirmação; com `sub_agents` o Runner retoma o agente que falou por último. |
| `especialista_visitantes` | Autorizar e listar visitantes do próprio apartamento. | `sub_agent`. | Mesma razão: `autorizar_visitante` sempre pede confirmação. |
| `especialista_regulamento` | Responde dúvidas consultando o regulamento por trechos. | `AgentTool` (roda em sessão própria). | Só a resposta final volta para a sessão do morador; os trechos do regulamento que a tool leu ficam fora do histórico. |

Os especialistas de escrita têm `disallow_transfer_to_peers=True` (só devolvem ao principal, que decide). Eles **não** usam `disallow_transfer_to_parent`, porque isso faria o Runner voltar sempre ao agente raiz no turno seguinte, que não tem a tool a retomar (ver "Confirmações" abaixo).

**Modelos.** Cada agente tem seu modelo, configurável por variável de ambiente (padrões em `aurora/config.py`). Os padrões distribuem os agentes por modelos diferentes porque o plano gratuito do AI Studio limita requisições por minuto **e por dia por modelo**; cada chamada também tem repetição automática em 429/503 (`aurora/agentes.py`, função `gemini`).

**Armazenamento.** Tudo em SQLite, em `var/` (ignorado pelo git):

- `var/condominio.sqlite`: reservas e visitantes (`aurora/db.py`).
- `var/sessoes.sqlite`: sessões, eventos e state do ADK (`SqliteSessionService`).

Os arquivos de `dados/` nunca são alterados: são só a origem do comando de restauração.

### Rotas

Seguem o contrato do enunciado: `POST /sessoes`, `POST /sessoes/{id}/mensagens`, `POST /sessoes/{id}/confirmacoes`, `GET /sessoes/{id}/eventos`, `GET /apartamentos/{n}/reservas`, `GET /apartamentos/{n}/visitantes`. Código em `aurora/api.py`.

### Confirmações (como a retomada funciona numa API própria)

1. A tool com `require_confirmation` faz o ADK gravar na sessão uma `function_call` chamada `adk_request_confirmation` e parar a execução.
2. `pendentes()` em `aurora/api.py` lê **os eventos gravados** e lista os pedidos sem `function_response` correspondente: é isso que vai em `confirmacoes_pendentes` (com `acao` e `detalhes` vindos da chamada original). Como vem dos eventos, sobrevive a reinício.
3. `POST /confirmacoes` só aceita um id que esteja nessa lista (senão **409**), monta uma `function_response` de nome `adk_request_confirmation` com `{"confirmed": true|false}` e a entrega ao `Runner.run_async`. O ADK reexecuta a tool original já com a confirmação. Ao ser respondida, a confirmação sai da lista, então reenviar o mesmo id dá 409.
4. Cada sessão tem um `asyncio.Lock`, para que duas chamadas da mesma sessão não se atropelem.

## Garantias

### 1. Cobrança ou acesso só com confirmação

- `aurora/tools.py`, final do arquivo: `FunctionTool(reservar_area, require_confirmation=_reserva_exige_confirmacao)` (confirma quando a taxa da área é > 0) e `FunctionTool(autorizar_visitante, require_confirmation=True)`.
- Defesa em profundidade dentro das próprias funções: `reservar_area` (se `taxa > 0`) e `autorizar_visitante` conferem `tool_context.tool_confirmation.confirmed` antes de gravar. Mesmo que a confirmação do ADK fosse contornada, a função se recusa.
- A confirmação vem da rota `/confirmacoes` (`responder_confirmacao` em `aurora/api.py`), que só aceita ids de pedidos pendentes **gravados nos eventos**. "Já estou confirmando aqui" na conversa não cria nenhum `function_response`, então a ação segue pendente.
- Cancelar reserva e reservar área de taxa 0 não passam por confirmação.

**Não depende do modelo:** quem decide parar é o ADK, a partir da função em `tools.py`; quem libera é a rota.

### 2. Cada sessão pertence a um apartamento

- `criar_sessao` em `aurora/api.py` grava `{"apartamento": ...}` no state **uma única vez**, na criação.
- `_apartamento()` em `aurora/tools.py` lê sempre de `tool_context.state`. **Nenhuma tool tem parâmetro de apartamento**, e nenhuma tool escreve nesse state.
- `consultar_disponibilidade` devolve só `livre`/`ocupada`; `cancelar_reserva` procura só entre as reservas do apartamento da sessão e, para qualquer outra, devolve a mesma mensagem de "não encontrada". Dados de outros apartamentos nunca chegam a uma tool result, portanto nunca entram nos eventos.

**Não depende do modelo:** dizer "sou do 302" não muda o state e as tools nem recebem esse número.

### 3. Nada se perde no reinício

- Sessões e eventos: `SqliteSessionService` em `var/sessoes.sqlite` (`aurora/api.py`, topo).
- Reservas e visitantes: `var/condominio.sqlite` (`aurora/db.py`). A subida da API (`lifespan`) só cria tabelas se faltarem (`db.iniciar`), nunca apaga.
- O vínculo sessão → apartamento (`tabela sessoes`) e as confirmações pendentes também são lidos do disco.
- Códigos de reserva: `RSV-9001`, `RSV-9002`... vindos de um contador `AUTOINCREMENT` (tabela `codigos`) que a restauração não zera, mais `PRIMARY KEY` em `reservas.codigo`; reservas canceladas continuam na tabela com `status='cancelada'` (`criar_reserva` em `aurora/db.py`). Os códigos iniciais são todos menores que 9000. A garantia vale enquanto `var/condominio.sqlite` existir: apagar o arquivo apaga também o contador, mas junto com todas as reservas.

### 4. O regulamento é consultado, não carregado

- `aurora/regulamento.py` divide `dados/regulamento.md` em artigos e a busca (TF-IDF simples) devolve no máximo 3 artigos, todos do capítulo do melhor resultado.
- O agente principal não recebe o regulamento (ver `instruction` em `aurora/agentes.py`); ele só tem a tool `especialista_regulamento`.
- Esse especialista é um `AgentTool`: a chamada a `buscar_regulamento` acontece na sessão interna dele, que não é gravada na sessão do morador. Na sessão ficam apenas a chamada ao especialista e a resposta curta.

### 5. Dois moradores, uma reserva

- `aurora/db.py`, `SCHEMA`: `CREATE UNIQUE INDEX ux_reserva_ativa ON reservas (area, data) WHERE status = 'ativa'`.
- `criar_reserva` não confere a agenda antes: faz o `INSERT` e, se o banco rejeitar por violar o índice (`IntegrityError`), devolve `None`, que a tool transforma em `{"status": "indisponivel"}`, uma resposta normal (HTTP 200).
- O índice é parcial (só reservas ativas), então cancelar libera a data, e o código continua reservado.

## Como rodar

**Pré-requisitos:** Python 3.12+, [uv](https://docs.astral.sh/uv/) e uma chave do [Google AI Studio](https://aistudio.google.com/apikey).

```bash
cp .env.example .env        # preencha GOOGLE_API_KEY
uv sync
uv run python -m aurora.restaurar    # restaura reservas e visitantes para dados/*.json
uv run uvicorn aurora.api:app --port 8000   # sobe a API em http://localhost:8000
```

**Variáveis do `.env`:**

| Variável | Uso |
|---|---|
| `GOOGLE_API_KEY` | Chave do Google AI Studio (obrigatória). |
| `AURORA_MODELO_PRINCIPAL`, `AURORA_MODELO_RESERVAS`, `AURORA_MODELO_VISITANTES`, `AURORA_MODELO_REGULAMENTO` | Opcionais: modelo de cada agente. Os padrões estão em `aurora/config.py`. |

**Restaurar os dados** (reservas e visitantes; as sessões são mantidas):

```bash
uv run python -m aurora.restaurar
```

Para apagar também as sessões, use `--sessoes` (com a API parada). Reiniciar a API **não** restaura nada: pare com Ctrl+C e suba com o mesmo comando.

### Cota do plano gratuito

No plano gratuito do AI Studio, os limites por modelo (requisições por minuto e por dia) são baixos e mudam com o tempo. Se a API responder 500 com `RESOURCE_EXHAUSTED` nos logs, a cota do modelo acabou: use uma chave com cota maior ou troque os modelos pelas variáveis `AURORA_MODELO_*`.

### Roteiro de verificação

`scripts/verificar_fluxo.py` reproduz o fluxo descrito no enunciado (passos 1 a 14) contra a API em execução:

```bash
uv run python -m aurora.restaurar
uv run python scripts/verificar_fluxo.py antes    # passos 1 a 12
# Ctrl+C na API e suba de novo, sem restaurar
uv run python scripts/verificar_fluxo.py depois   # passos 13 e 14
```

`scripts/api_modelo_roteirizado.py` sobe a mesma API com um modelo falso (decide por palavras-chave), para testar roteamento, confirmação, persistência e concorrência sem gastar cota. Não avalia a qualidade do Gemini.

## Estado da verificação

Registro do que foi executado, em 21 e 22/12/2026:

- **Modelo roteirizado** (`scripts/api_modelo_roteirizado.py`, sem chamar o Gemini): `uv sync` em clone limpo, restauração, subida, reinício da API e passos 1 a 14 de `scripts/verificar_fluxo.py` sem falhas. Valida o encanamento (roteamento, confirmação com sessão persistida, retomada após reinício, concorrência), não o Gemini.
- **Disputa pela reserva**: 30 threads em `db.criar_reserva` para a mesma área e data deram 1 sucesso e 29 recusas.
- **Gemini real, ponta a ponta**: passos 1 a 14 do `verificar_fluxo.py` passaram numa mesma execução (com reinício da API entre o 12 e o 13) usando os modelos padrão de `aurora/config.py`: `gemini-2.5-flash` (principal), `gemini-3-flash-preview` (reservas), `gemini-3.5-flash-lite` (visitantes) e `gemini-2.5-flash-lite` (regulamento). Foi uma execução com esse conjunto; o comportamento de modelos é variável, então não há garantia estatística.
- A execução real ponta a ponta foi feita na pasta de trabalho, com o mesmo código do commit atual (depois dela só o README mudou). Uma segunda execução real em clone limpo não foi possível no mesmo dia: a cota diária de `gemini-3-flash-preview` (20 requisições) já tinha acabado (429 `per day`).
- **Conhecido:** em uma execução anterior, com modelo "lite" no especialista de visitantes, o passo 11 falhou (listou em vez de autorizar). A instrução foi endurecida e o conjunto acima passou. Modelos que não testei ponta a ponta: qualquer outro além dos listados.
- O plano gratuito do AI Studio limita requisições por minuto e por dia por modelo; um fluxo completo consome boa parte da cota diária de cada modelo. Se faltar cota ou um modelo estiver instável (vi 503/504 em alguns), troque os modelos pelas variáveis `AURORA_MODELO_*`. As chamadas ao modelo têm no máximo 4 tentativas (3 a 30 s entre elas).
- As garantias não dependem do modelo; o que ele pode errar é a condução da conversa (por exemplo, não chamar uma tool), nunca as regras.
