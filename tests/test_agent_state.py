"""A leitura da Task não espera pelo I/O de outra requisição."""
import asyncio
import unittest
from httpx2 import ASGITransport, AsyncClient
from agente.server import Bridge, create_app
from tests.support import args, command

class Concurrency(unittest.IsolatedAsyncioTestCase):
    async def test_get_task_during_work_and_same_task_reentry(self):
        gate, started = asyncio.Event(), asyncio.Event()
        bridge = Bridge(None)

        async def slow_discover(task):
            started.set()
            await gate.wait()

        async def complete(task, response=None):
            task.transition("COMPLETED", "Concluido pelo stub de I/O")

        bridge.discover = slow_discover
        bridge.execute = complete
        app = create_app()
        app.state.bridge = bridge
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            pending = asyncio.create_task(client.post("/a2a", json={
                "jsonrpc":"2.0", "id":1, "method":"SendMessage", "params":{"message":{
                    "messageId":"primeira", "role":"ROLE_USER", "parts":[{"text":command(args())}]}}}))
            try:
                await asyncio.wait_for(started.wait(), timeout=2)
                task_id = next(iter(bridge.tasks))
                read = await asyncio.wait_for(client.post("/a2a", json={
                    "jsonrpc":"2.0", "id":2, "method":"GetTask", "params":{"id":task_id}}), timeout=1)
                self.assertEqual(read.json()["result"]["task"]["status"]["state"], "TASK_STATE_WORKING")
                duplicate = await client.post("/a2a", json={
                    "jsonrpc":"2.0", "id":3, "method":"SendMessage", "params":{"message":{
                        "messageId":"segunda", "role":"ROLE_USER", "taskId":task_id,
                        "parts":[{"text":"escolha=recusar"}]}}})
                self.assertEqual(duplicate.json()["error"]["code"], -32602)
            finally:
                gate.set()
                result = await pending
            self.assertEqual(result.json()["result"]["task"]["status"]["state"], "TASK_STATE_COMPLETED")
