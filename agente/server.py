"""Agente A2A 1.0 por fora; cliente MCP oficial por HTTP por dentro."""
import asyncio
import copy
import json
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import uuid4

import uvicorn
from mcp.client import Client
from mcp.types import ElicitResult, InputRequiredResult, PaginatedRequestParams
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

TERMINAL = {"TASK_STATE_COMPLETED", "TASK_STATE_CANCELED", "TASK_STATE_FAILED"}
RESERVE = re.compile(r"reservar sala=(\S+) inicio=(\S+) fim=(\S+) responsavel=(.+)")
TRACE = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
logger = logging.getLogger("ponte.agent")

class RPCError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message

@dataclass
class Task:
    public: dict
    traceparent: str
    arguments: dict = field(default_factory=dict)
    tool_name: str = ""
    policy_version: str = ""
    # Private bridge state is never included in public task serialization.
    request_state: str | None = None
    input_key: str | None = None
    alternatives: list[str] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def snapshot(self):
        return copy.deepcopy(self.public)

    def transition(self, state, text=None):
        status = {"state": "TASK_STATE_" + state}
        if text is not None:
            message = {"messageId": str(uuid4()), "role": "ROLE_AGENT",
                "taskId": self.public["id"], "contextId": self.public["contextId"],
                "parts": [{"text": text}]}
            status["message"] = message
            self.public["history"].append(message)
        self.public["status"] = status
        if status["state"] in TERMINAL:
            self.request_state, self.input_key = None, None
            self.alternatives = []

def task_trace(incoming):
    match = TRACE.fullmatch(incoming or "")
    if match and int(match[1], 16) and int(match[2], 16):
        return incoming
    return "00-" + uuid4().hex + "-" + uuid4().hex[:16] + "-01"

async def never_auto_answer(*_):
    raise RuntimeError("MRTR deve retornar ao cliente A2A, sem resposta automatica")

class Bridge:
    def __init__(self, client):
        self.client = client
        self.tasks: dict[str, Task] = {}

    async def discover(self, task):
        meta = {"traceparent": task.traceparent}
        tools, cursor = {}, None
        while True:
            found = await self.client.session.list_tools(
                params=PaginatedRequestParams(cursor=cursor, _meta=meta))
            tools.update({t.name: t for t in found.tools})
            cursor = found.next_cursor
            if not cursor:
                break
        # The fixed command maps to the named capability discovered at runtime.
        if "reservar_sala" not in tools:
            raise RuntimeError("Servidor nao oferece reservar_sala")
        task.tool_name = tools["reservar_sala"].name
        policy = await self.client.session.read_resource("politica://uso", meta=meta)
        text = "\n".join(getattr(c, "text", "") for c in policy.contents)
        version = re.search(r"^versao:\s*(\S+)", text, re.MULTILINE)
        if not version:
            raise RuntimeError("Resource sem versao da politica")
        task.policy_version = version[1]

    async def execute(self, task, response=None):
        # The SDK allocates a fresh JSON-RPC id on every call, including retries.
        result = await self.client.session.call_tool(task.tool_name, task.arguments,
            meta={"traceparent": task.traceparent}, allow_input_required=True,
            input_responses={task.input_key: response} if response else None,
            request_state=task.request_state if response else None)
        if isinstance(result, InputRequiredResult):
            requests = result.input_requests or {}
            if len(requests) != 1 or not result.request_state:
                raise RuntimeError("Contrato input_required invalido")
            key, question = next(iter(requests.items()))
            if question.method != "elicitation/create" or question.params.mode != "form":
                raise RuntimeError("Pergunta MCP nao suportada")
            prop = question.params.requested_schema["properties"]["sala"]
            alternatives = prop.get("enum") or ([prop["const"]] if "const" in prop else [])
            if not alternatives or not all(isinstance(s, str) for s in alternatives):
                raise RuntimeError("Schema sem alternativas")
            task.request_state = result.request_state  # Opaque: never decode or log.
            task.input_key = key
            task.alternatives = alternatives
            task.transition("INPUT_REQUIRED", "alternativas: " + ", ".join(alternatives))
            return
        if result.is_error:
            text = " ".join(getattr(c, "text", "") for c in result.content)
            task.transition("FAILED", text)
            return
        data = result.structured_content
        if not isinstance(data, dict) or not isinstance(data.get("reservado"), bool):
            raise RuntimeError("Resposta MCP sem reserva estruturada")
        if not data["reservado"]:
            task.transition("CANCELED", data.get("motivo") or "Reserva cancelada")
            return
        data = {**data, "politica": task.policy_version}
        task.public["artifacts"] = [{"artifactId": str(uuid4()), "name": "reserva",
            "parts": [{"text": json.dumps(data, ensure_ascii=False)}]}]
        task.transition("COMPLETED", "Reserva concluida")

    async def send_message(self, message, traceparent):
        if not isinstance(message, dict) or message.get("role") != "ROLE_USER":
            raise RPCError(-32602, "message deve conter role ROLE_USER")
        parts = message.get("parts")
        if (not isinstance(message.get("messageId"), str) or not message["messageId"]
                or not isinstance(parts, list) or len(parts) != 1
                or not isinstance(parts[0], dict) or not isinstance(parts[0].get("text"), str)):
            raise RPCError(-32602, "Informe messageId e uma parte de texto")
        text = parts[0]["text"].strip()
        task_id = message.get("taskId")
        if task_id:
            if not isinstance(task_id, str) or task_id not in self.tasks:
                raise RPCError(-32001, "Task inexistente")
            task = self.tasks[task_id]
            state = task.public["status"]["state"]
            if state in TERMINAL:
                raise RPCError(-32602, "Task terminal nao aceita continuacao")
            if task.lock.locked() or state != "TASK_STATE_INPUT_REQUIRED":
                raise RPCError(-32602, "Task em processamento")
            async with task.lock:
                task.public["history"].append(copy.deepcopy(message))
                chosen = text.removeprefix("escolha=") if text.startswith("escolha=") else ""
                if chosen != "recusar" and chosen not in task.alternatives:
                    task.transition("INPUT_REQUIRED", "alternativas: " + ", ".join(task.alternatives))
                    return task.snapshot()
                response = ElicitResult(action="decline") if chosen == "recusar" else ElicitResult(
                    action="accept", content={"sala": chosen})
                task.transition("WORKING")
                await self.safe_execute(task, response)
        else:
            match = RESERVE.fullmatch(text)
            if not match:
                raise RPCError(-32602, "Use reservar sala=<id> inicio=<iso> fim=<iso> responsavel=<nome>")
            task = Task(public={"id": str(uuid4()), "contextId": str(uuid4()),
                "status": {"state": "TASK_STATE_SUBMITTED"},
                "history": [copy.deepcopy(message)], "artifacts": []},
                traceparent=task_trace(traceparent),
                arguments=dict(zip(("sala", "inicio", "fim", "responsavel"), match.groups())))
            self.tasks[task.public["id"]] = task
            async with task.lock:
                task.transition("WORKING")
                await self.safe_execute(task)
        return task.snapshot()

    async def safe_execute(self, task, response=None):
        try:
            if response is None:
                await self.discover(task)
            await self.execute(task, response)
        except Exception as exc:
            # Do not serialize protocol exceptions: they can contain the opaque token.
            logger.error("Falha MCP: task=%s tipo=%s", task.public["id"], type(exc).__name__)
            task.transition("FAILED", "Falha na comunicacao ou no contrato MCP; consulte o stderr")

def create_app(mcp_url="http://127.0.0.1:7301/mcp"):
    @asynccontextmanager
    async def lifespan(app):
        async with Client(mcp_url, mode="2026-07-28", cache=None,
                          elicitation_callback=never_auto_answer, read_timeout_seconds=20) as client:
            app.state.bridge = Bridge(client)
            yield

    async def card(request):
        return JSONResponse({
            "name": "Central de Salas", "description": "Reserva salas da Hill Valley Tech.",
            "provider": {"organization": "Hill Valley Tech", "url": "https://hillvalley.example"},
            "version": "1.0.0",
            "supportedInterfaces": [{"url": "http://127.0.0.1:7300/a2a",
                "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
            "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
            "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
            "skills": [{"id": "reservar-sala", "name": "Reservar sala",
                "description": "Reserva salas e pergunta alternativas em caso de conflito",
                "tags": ["salas", "agenda"], "inputModes": ["text/plain"], "outputModes": ["text/plain"],
                "examples": ["reservar sala=sala-garagem inicio=2026-11-03T14:00:00-03:00 fim=2026-11-03T15:00:00-03:00 responsavel=Marty"]}]})

    async def rpc(request: Request):
        rpc_id = None
        try:
            try:
                body = await request.json()
            except (ValueError, UnicodeError):
                raise RPCError(-32700, "JSON invalido") from None
            if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
                raise RPCError(-32600, "Envelope JSON-RPC invalido")
            rpc_id = body.get("id")
            if isinstance(rpc_id, (dict, list, bool)) or "id" not in body:
                rpc_id = None
                raise RPCError(-32600, "Request requer id escalar")
            params = body.get("params", {})
            if not isinstance(params, dict):
                raise RPCError(-32602, "params deve ser objeto")
            bridge = request.app.state.bridge
            if body.get("method") == "SendMessage":
                task = await bridge.send_message(params.get("message"), request.headers.get("traceparent"))
            elif body.get("method") == "GetTask":
                task_id = params.get("id")
                if not isinstance(task_id, str) or task_id not in bridge.tasks:
                    raise RPCError(-32001, "Task inexistente")
                task = bridge.tasks[task_id].snapshot()
            else:
                raise RPCError(-32601, "Metodo nao encontrado")
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"task": task}})
        except RPCError as exc:
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id,
                "error": {"code": exc.code, "message": exc.message}})

    return Starlette(routes=[Route("/.well-known/agent-card.json", card),
        Route("/a2a", rpc, methods=["POST"])], lifespan=lifespan)

def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    uvicorn.run(create_app(), host="127.0.0.1", port=7300)

if __name__ == "__main__":
    main()
