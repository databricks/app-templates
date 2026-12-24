"""Startup and handler behavior with no subagents, and with one configured subagent.

The template ships with every SUBAGENTS entry commented out. Importing agent.py used to
fail on ``assert SUBAGENTS``, so the app crashed at startup. These tests check that:

- importing agent.py with an empty SUBAGENTS does not raise and logs one WARNING;
- both handlers answer with NO_SUBAGENTS_MESSAGE without calling the model;
- with one subagent configured, the handlers run the orchestrator as before.

The model is never called: Runner is mocked in every handler test.
"""

import asyncio
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mlflow.types.responses import ResponsesAgentRequest

from agent_server import agent

TEMPLATE_DIR = Path(__file__).resolve().parents[1]
REQUEST = ResponsesAgentRequest(input=[{"role": "user", "content": "What is in my data?"}])
SERVING_SUBAGENT = {
    "name": "serving_endpoint",
    "type": "serving_endpoint",
    "endpoint": "my-serving-endpoint",
    "description": "Query a model hosted on a Databricks Model Serving endpoint.",
}


def collect(async_gen):
    async def _collect():
        return [event async for event in async_gen]

    return asyncio.run(_collect())


class ImportWithoutSubagentsTest(unittest.TestCase):
    def test_import_does_not_raise_and_logs_one_warning(self):
        proc = subprocess.run(
            [sys.executable, "-c", "import agent_server.agent"],
            cwd=TEMPLATE_DIR,
            check=False,
            capture_output=True,
            text=True,
            env=dict(os.environ),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.stderr.count("No subagents are configured in SUBAGENTS"), 1, proc.stderr)


class NoSubagentsHandlerTest(unittest.TestCase):
    def setUp(self):
        subagents = mock.patch.object(agent, "SUBAGENTS", [])
        subagents.start()
        self.addCleanup(subagents.stop)
        runner = mock.patch.object(agent, "Runner")
        self.runner = runner.start()
        self.addCleanup(runner.stop)

    def test_invoke_returns_setup_message_without_calling_model(self):
        response = asyncio.run(agent.invoke_handler(REQUEST))

        self.assertEqual(len(response.output), 1)
        message = response.output[0].model_dump()
        self.assertEqual(message["role"], "assistant")
        self.assertEqual(message["content"][0]["text"], agent.NO_SUBAGENTS_MESSAGE)
        self.assertIn("SUBAGENTS", agent.NO_SUBAGENTS_MESSAGE)
        self.assertIn("README.md", agent.NO_SUBAGENTS_MESSAGE)
        self.runner.run.assert_not_called()
        self.runner.run_streamed.assert_not_called()

    def test_stream_streams_setup_message_without_calling_model(self):
        events = [event.model_dump() for event in collect(agent.stream_handler(REQUEST))]

        deltas = [e["delta"] for e in events if e["type"] == "response.output_text.delta"]
        done = [e["item"] for e in events if e["type"] == "response.output_item.done"]
        self.assertEqual(deltas, [agent.NO_SUBAGENTS_MESSAGE])
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["content"][0]["text"], agent.NO_SUBAGENTS_MESSAGE)
        self.runner.run.assert_not_called()
        self.runner.run_streamed.assert_not_called()


class ConfiguredSubagentTest(unittest.TestCase):
    def setUp(self):
        subagents = mock.patch.object(agent, "SUBAGENTS", [SERVING_SUBAGENT])
        subagents.start()
        self.addCleanup(subagents.stop)
        runner = mock.patch.object(agent, "Runner")
        self.runner = runner.start()
        self.addCleanup(runner.stop)

    def test_subagent_entry_becomes_a_named_tool(self):
        tool = agent._make_subagent_tool(SERVING_SUBAGENT)
        self.assertEqual(tool.name, "query_serving_endpoint")

    def test_invoke_runs_orchestrator_instead_of_setup_message(self):
        self.runner.run = mock.AsyncMock(return_value=SimpleNamespace(new_items=[]))

        response = asyncio.run(agent.invoke_handler(REQUEST))

        self.runner.run.assert_awaited_once()
        orchestrator = self.runner.run.await_args.args[0]
        self.assertEqual(orchestrator.name, "Orchestrator")
        self.assertEqual(response.output, [])

    def test_stream_runs_orchestrator_instead_of_setup_message(self):
        async def no_events():
            return
            yield  # pragma: no cover - makes this an async generator

        self.runner.run_streamed.return_value = SimpleNamespace(stream_events=no_events)

        events = collect(agent.stream_handler(REQUEST))

        self.runner.run_streamed.assert_called_once()
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
