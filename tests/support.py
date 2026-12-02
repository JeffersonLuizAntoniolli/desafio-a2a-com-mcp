import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MCP = "http://127.0.0.1:7301/mcp"
A2A = "http://127.0.0.1:7300/a2a"
PROTOCOL = "2026-07-28"
CAPS = {"elicitation": {"form": {}}}

def post(url, body, headers=None):
    request = urllib.request.Request(url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
    try:
        response = urllib.request.urlopen(request, timeout=20)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, json.loads(response.read())

def mcp(method, params, *, headers=None, capabilities=None, trace=None):
    meta = {"io.modelcontextprotocol/protocolVersion": PROTOCOL,
        "io.modelcontextprotocol/clientCapabilities": CAPS if capabilities is None else capabilities}
    if trace:
        meta["traceparent"] = trace
    body = {"jsonrpc": "2.0", "id": secrets.token_hex(8), "method": method,
        "params": {**params, "_meta": meta}}
    mirrors = {"Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL, "Mcp-Method": method}
    name = params.get("name") if method == "tools/call" else params.get("uri")
    if name:
        mirrors["Mcp-Name"] = name
    return post(MCP, body, {**mirrors, **(headers or {})})

def args(sala="sala-garagem", start="14:00", end="15:00", person="Teste"):
    return {"sala": sala, "inicio": f"2026-11-03T{start}:00-03:00",
        "fim": f"2026-11-03T{end}:00-03:00", "responsavel": person}

def reserve(arguments, **extra):
    return mcp("tools/call", {"name": "reservar_sala", "arguments": arguments, **extra})

def continuation(arguments, paused, action="accept", sala="sala-fusca"):
    key = next(iter(paused["inputRequests"]))
    return reserve(arguments, requestState=paused["requestState"],
        inputResponses={key: {"action": action, **({"content": {"sala": sala}} if action == "accept" else {})}})

def send(text, task_id=None, trace=None):
    message = {"messageId": secrets.token_hex(8), "role": "ROLE_USER", "parts": [{"text": text}]}
    if task_id:
        message["taskId"] = task_id
    return post(A2A, {"jsonrpc": "2.0", "id": secrets.token_hex(8),
        "method": "SendMessage", "params": {"message": message}},
        {"traceparent": trace} if trace else {})[1]

def command(arguments):
    return "reservar " + " ".join(f"{k}={v}" for k, v in arguments.items())

class Processes:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.key = secrets.token_hex(32)
        self.processes = {}
        self.files = []
        self.ports = {}

    def start(self, name, *, ttl=900):
        port = 7301 if name == "mcp" else 7300
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"Porta {port} ocupada; encerre seus servidores antes do teste")
        log = self.directory / f"{name}.log"
        output = log.open("ab")
        self.files.append(output)
        if name == "mcp" and ttl != 900:
            cmd = [sys.executable, "-c",
                "import logging,uvicorn; from servidor_mcp.server import create_app; "
                "logging.basicConfig(level=logging.INFO,format='%(message)s'); "
                f"uvicorn.run(create_app(ttl={ttl}),host='127.0.0.1',port=7301)"]
        else:
            cmd = [sys.executable, "-m", "servidor_mcp.server" if name == "mcp" else "agente.server"]
        env = {**os.environ, "REQUEST_STATE_SECRET": self.key, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
        p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=output, stderr=output,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.processes[name] = p
        self.ports[name] = port
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if p.poll() is not None:
                raise RuntimeError(f"{name} encerrou durante inicializacao; veja {log}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    return
            except OSError:
                time.sleep(.05)
        raise TimeoutError(name)

    def stop(self, name):
        p = self.processes.pop(name, None)
        if p:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=5)
            # Windows can take a moment to release the terminated listener.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", self.ports[name])) != 0:
                        break
                time.sleep(.05)

    def close(self):
        for name in list(self.processes):
            self.stop(name)
        for f in self.files:
            f.close()
