"""Configuração local do MCP; nenhuma chave é gerada implicitamente."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def state_key() -> bytes:
    value = os.environ.get("REQUEST_STATE_SECRET")
    if value is None:
        path = ROOT / ".env"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith("REQUEST_STATE_SECRET="):
                    value = line.split("=", 1)[1].strip()
                    break
    try:
        key = bytes.fromhex(value or "")
    except ValueError:
        raise RuntimeError("REQUEST_STATE_SECRET deve conter 64 caracteres hexadecimais") from None
    if len(key) != 32:
        raise RuntimeError("Configure REQUEST_STATE_SECRET com 32 bytes aleatorios em hexadecimal")
    return key
