"""Testes adicionais reais via HTTP e processos separados. Portas 7300/7301 livres."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.support import *

class Acceptance(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.process = Processes(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.process.close)
        self.process.start("mcp")

    def test_01_official_validator_and_trace(self):
        self.process.start("agent")
        run = subprocess.run([sys.executable, "validador/validar.py", "--agente",
            "http://127.0.0.1:7300", "--mcp", "http://127.0.0.1:7301"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=90)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("36 passaram, 0 falharam", run.stdout)
        trace_id = run.stdout.splitlines()[0].split(": ", 1)[1]
        lines = (Path(self.temp.name) / "mcp.log").read_text(encoding="utf-8").splitlines()
        logs = [json.loads(s) for s in lines if s.startswith('{"method"')]
        linked = [r for r in logs if trace_id in (r["traceparent"] or "")]
        self.assertTrue(any(r["method"] == "tools/list" for r in linked))
        self.assertTrue(any(r["method"] == "resources/read" for r in linked))
        # Each agent trace's first tool call must follow runtime discovery.
        for trace in {r["traceparent"] for r in logs if r["method"] == "tools/list" and r["traceparent"]}:
            # The validator first uses its trace for direct MCP probes; agent
            # traffic uses SDK numeric IDs, whereas validator probes use strings.
            seq = [r for r in logs if r["traceparent"] == trace and isinstance(r["id"], int)]
            self.assertLess(next(i for i,r in enumerate(seq) if r["method"] == "tools/list"),
                            next(i for i,r in enumerate(seq) if r["method"] == "tools/call"))
            ids = [r["id"] for r in seq]
            self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(any(r["retry"] for r in logs))
        # Save only non-secret evidence; raw protocol responses/tokens are never saved.
        reports = ROOT / "reports"
        reports.mkdir(exist_ok=True)
        (reports / "validador.txt").write_text(run.stdout, encoding="utf-8")
        (reports / "trace.json").write_text(json.dumps(linked, indent=2), encoding="utf-8")

    def test_02_restart_mcp_between_a2a_rounds(self):
        self.process.start("agent")
        task = send(command(args()))["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
        self.process.stop("mcp")
        self.process.start("mcp")  # same secret, no server-side pending state
        result = send("escolha=sala-fusca", task["id"])["result"]["task"]
        self.assertEqual(result["status"]["state"], "TASK_STATE_COMPLETED")
        data = json.loads(result["artifacts"][0]["parts"][0]["text"])
        self.assertEqual(data["sala"], "sala-fusca")
        self.assertNotIn("requestState", json.dumps(result))

    def test_03_expired_state_and_wrong_secret(self):
        self.process.stop("mcp")
        self.process.start("mcp", ttl=.2)
        original = args()
        paused = reserve(original)[1]["result"]
        time.sleep(.3)
        status, body = continuation(original, paused)
        self.assertEqual((status, body["error"]["code"]), (400, -32602))
        self.process.stop("mcp")
        self.process.start("mcp")
        paused = reserve(original)[1]["result"]
        self.process.stop("mcp")
        self.process.key = secrets.token_hex(32)
        self.process.start("mcp")
        self.assertEqual(continuation(original, paused)[1]["error"]["code"], -32602)

    def test_04_cancel_and_invalid_choice_do_not_reserve(self):
        original = args()
        paused = reserve(original)[1]["result"]
        self.assertEqual(continuation(original, paused, sala="sala-aquario")[1]["error"]["code"], -32602)
        result = continuation(original, paused, action="cancel")[1]["result"]
        self.assertFalse(result["isError"])
        self.assertFalse(result["structuredContent"]["reservado"])
        free = mcp("tools/call", {"name": "consultar_disponibilidade",
            "arguments": {k:v for k,v in args("sala-fusca").items() if k != "responsavel"}})[1]["result"]
        self.assertTrue(free["structuredContent"]["livre"])

    def test_05_mirror_headers(self):
        for headers in ({"Mcp-Method": "resources/list"},
                        {"Mcp-Name": "outro"},
                        {"MCP-Protocol-Version": "2025-11-25"}):
            with self.subTest(headers=headers):
                status, body = mcp("tools/call", {"name": "listar_salas"}, headers=headers)
                self.assertEqual((status, body["error"]["code"]), (400, -32020))

    def test_06_window_boundaries_offsets_and_overlap(self):
        for start, end in (("08:00", "10:00"), ("18:00", "20:00")):
            self.assertTrue(reserve(args("sala-aquario", start, end))[1]["result"]["structuredContent"]["reservado"])
        # Adjacent periods are not overlapping.
        result = reserve(args("sala-aquario", "10:00", "11:00"))[1]["result"]
        self.assertTrue(result["structuredContent"]["reservado"])
        arguments = args("sala-aquario")
        arguments.update(inicio="2026-11-04T11:00:00+00:00", fim="2026-11-04T13:00:00+00:00")
        self.assertTrue(reserve(arguments)[1]["result"]["structuredContent"]["reservado"])
        for a in (args("sala-porao","07:59","08:30"), args("sala-porao","19:00","20:01"),
                  args("sala-porao","10:00","12:01"), args("sala-porao","10:00","10:00"),
                  {**args(), "inicio":"2026-11-03T14:00:00"}):
            with self.subTest(arguments=a):
                self.assertTrue(reserve(a)[1]["result"]["isError"])

    def test_07_alternative_became_busy_is_revalidated(self):
        original = args()
        paused = reserve(original)[1]["result"]
        reserve(args("sala-fusca"))
        result = continuation(original, paused)[1]["result"]
        self.assertEqual(result["resultType"], "input_required")
        question = next(iter(result["inputRequests"].values()))
        self.assertEqual(question["params"]["requestedSchema"]["properties"]["sala"]["enum"], ["sala-mirante"])
        completed = continuation(original, result, sala="sala-mirante")[1]["result"]
        self.assertTrue(completed["structuredContent"]["reservado"])

    def test_08_bad_a2a_inputs(self):
        self.process.start("agent")
        for text in ("ola", "reservar sala=x", "escolha=sala-fusca"):
            self.assertEqual(send(text)["error"]["code"], -32602)
        self.assertEqual(send("escolha=recusar", "ausente")["error"]["code"], -32001)
        code, response = post(A2A, {"jsonrpc":"2.0", "id":1, "method":"Outra", "params":{}})
        self.assertEqual(response["error"]["code"], -32601)

if __name__ == "__main__":
    unittest.main(verbosity=2)
