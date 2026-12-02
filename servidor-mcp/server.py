"""Regras de salas e MRTR no SDK oficial MCP. Sem estado de perguntas em memória."""
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import uvicorn
from mcp import MCPError
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.request_state import RequestStateSecurity
from mcp.types import ElicitRequest, ElicitRequestFormParams, InputRequiredResult
from pydantic import BaseModel
from starlette.responses import JSONResponse

from servidor_mcp.config import ROOT, state_key

SP = timezone(timedelta(hours=-3))
QUESTION = "escolha_de_sala"
logger = logging.getLogger("ponte.mcp")

class Sala(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]

class Salas(BaseModel):
    salas: list[Sala]

class Conflito(BaseModel):
    id: str
    inicio: str
    fim: str
    responsavel: str

class Disponibilidade(BaseModel):
    sala: str
    livre: bool
    conflitos: list[Conflito]

class Reserva(BaseModel):
    reserva: str | None
    reservado: bool
    sala: str
    inicio: str
    fim: str
    responsavel: str
    politica: str
    motivo: str | None = None

class RequestLog:
    """Registra envelopes e impede downgrade por header divergente antes do SDK."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        chunks = []
        while True:
            event = await receive()
            chunks.append(event)
            if event["type"] != "http.request" or not event.get("more_body"):
                break
        try:
            body = json.loads(b"".join(e.get("body", b"") for e in chunks))
            if isinstance(body, dict):
                params = body.get("params") or {}
                logger.info(json.dumps({
                    "method": body.get("method"), "id": body.get("id"),
                    "traceparent": (params.get("_meta") or {}).get("traceparent"),
                    "name": params.get("name"),
                    "retry": "requestState" in params,
                }, ensure_ascii=True))
                # SDK 2.3.0 selects its legacy transport from this header before
                # comparing the modern _meta. Enforce the challenge's mirror rule.
                headers = dict(scope.get("headers", []))
                meta = params.get("_meta") or {}
                if any(k not in meta for k in ("io.modelcontextprotocol/protocolVersion",
                                               "io.modelcontextprotocol/clientCapabilities")):
                    response = JSONResponse({"jsonrpc": "2.0", "id": body.get("id"),
                        "error": {"code": -32602, "message": "_meta requer protocolVersion e clientCapabilities"}},
                        status_code=400)
                    return await response(scope, receive, send)
                version = meta.get("io.modelcontextprotocol/protocolVersion")
                header = headers.get(b"mcp-protocol-version")
                if header is not None and version is not None and header.decode() != version:
                    response = JSONResponse({"jsonrpc": "2.0", "id": body.get("id"),
                        "error": {"code": -32020, "message": "MCP-Protocol-Version diverge de _meta"}},
                        status_code=400)
                    return await response(scope, receive, send)
        except (ValueError, TypeError, AttributeError):
            pass
        index = 0
        async def replay():
            nonlocal index
            if index < len(chunks):
                result = chunks[index]
                index += 1
                return result
            return await receive()
        await self.app(scope, replay, send)

def create_app(*, key: bytes | None = None, ttl: float = 900):
    # TTL is injectable only for the expiry test; the executable always uses 900s.
    salas = json.loads((ROOT / "dados/salas.json").read_text(encoding="utf-8"))
    reservas = json.loads((ROOT / "dados/reservas.json").read_text(encoding="utf-8"))
    policy = (ROOT / "dados/politica-de-uso.md").read_text(encoding="utf-8")
    version = policy.splitlines()[0].split(":", 1)[1].strip()
    server = MCPServer("central-de-salas", version="1.0.0",
        request_state_security=RequestStateSecurity(keys=[key if key is not None else state_key()], ttl=ttl))

    def validate(sala, inicio, fim):
        room = next((r for r in salas if r["id"] == sala), None)
        if room is None:
            raise ToolError(f"Sala inexistente: {sala}")
        try:
            start, end = datetime.fromisoformat(inicio), datetime.fromisoformat(fim)
            if start.utcoffset() is None or end.utcoffset() is None:
                raise ValueError()
        except ValueError:
            raise ToolError("Data invalida: informe ISO 8601 com fuso horario") from None
        if end <= start:
            raise ToolError("Intervalo invalido: fim deve ser posterior a inicio")
        start, end = start.astimezone(SP), end.astimezone(SP)
        opening = start.replace(hour=8, minute=0, second=0, microsecond=0)
        closing = start.replace(hour=20, minute=0, second=0, microsecond=0)
        if start < opening or end > closing:
            raise ToolError("Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00")
        if end - start > timedelta(hours=2):
            raise ToolError("Duracao acima do limite: a politica permite no maximo 2 horas")
        return room, start, end

    def conflicts(sala, start, end):
        return [r for r in reservas if r["sala"] == sala
                and start < datetime.fromisoformat(r["fim"])
                and end > datetime.fromisoformat(r["inicio"])]

    @server.tool()
    def listar_salas() -> Salas:
        """Lista salas, capacidades e recursos disponíveis."""
        return Salas(salas=salas)

    @server.resource("politica://uso", mime_type="text/markdown")
    def politica() -> str:
        """Política de utilização das salas, incluindo sua versão."""
        return policy

    @server.tool()
    def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> Disponibilidade:
        """Consulta conflitos após validar a política para o intervalo informado."""
        _, start, end = validate(sala, inicio, fim)
        found = conflicts(sala, start, end)
        return Disponibilidade(sala=sala, livre=not found,
            conflitos=[Conflito(**r) for r in found])

    @server.tool()
    def reservar_sala(sala: str, inicio: str, fim: str, responsavel: str,
                      ctx: Context) -> Reserva | InputRequiredResult:
        """Reserva uma sala ou solicita ao cliente uma alternativa via MRTR."""
        args = dict(sala=sala, inicio=inicio, fim=fim, responsavel=responsavel)
        room, start, end = validate(sala, inicio, fim)
        if not responsavel.strip():
            raise ToolError("Responsavel obrigatorio")
        if ctx.request_state:
            # The SDK has authenticated/decrypted the token and checked expiry,
            # audience and request binding before this function sees the payload.
            sealed = json.loads(ctx.request_state)
            args = sealed["arguments"]
            responses = ctx.input_responses or {}
            response = responses.get(QUESTION)
            if response is None:
                raise MCPError(-32602, "Resposta ausente para escolha_de_sala")
            action = response.action
            if action in ("decline", "cancel"):
                return Reserva(**args, reserva=None, reservado=False,
                    politica=version, motivo="Escolha recusada pelo cliente")
            chosen = (response.content or {}).get("sala")
            if action != "accept" or chosen not in sealed["alternatives"]:
                raise MCPError(-32602, "Escolha fora das alternativas oferecidas")
            args = {**args, "sala": chosen}
            room, start, end = validate(args["sala"], args["inicio"], args["fim"])
        elif ctx.input_responses:
            raise MCPError(-32602, "inputResponses requer requestState")

        if conflicts(args["sala"], start, end):
            alternatives = [r["id"] for r in sorted(salas, key=lambda r: (r["capacidade"], r["id"]))
                if r["capacidade"] >= room["capacidade"] and not conflicts(r["id"], start, end)][:3]
            if not alternatives:
                raise ToolError("Sem alternativas disponiveis no intervalo")
            caps = ctx.client_capabilities
            if caps is None or caps.elicitation is None or caps.elicitation.form is None:
                raise MCPError(-32021, "Cliente nao declarou elicitation form",
                    {"requiredCapabilities": {"elicitation": {"form": {}}}})
            schema = {"type": "object", "properties": {
                "sala": {"type": "string", "enum": alternatives}}, "required": ["sala"]}
            return InputRequiredResult(input_requests={QUESTION: ElicitRequest(
                params=ElicitRequestFormParams(message="Escolha uma sala alternativa",
                    requested_schema=schema))},
                request_state=json.dumps({"arguments": args, "alternatives": alternatives}))
        reservation_id = "res-" + uuid4().hex
        reservas.append({"id": reservation_id, **args})
        return Reserva(**args, reserva=reservation_id, reservado=True, politica=version)

    return RequestLog(server.streamable_http_app(json_response=True, stateless_http=True))

def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    uvicorn.run(create_app(), host="127.0.0.1", port=7301)

if __name__ == "__main__":
    main()
