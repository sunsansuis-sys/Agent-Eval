import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from agent_eval.telemetry import instrument, logical_call
from dashboard.monitoring import read_events, summarize, tool_failed

class Stream:
    def __init__(self, terminal=True): self.terminal=terminal; self.closed=False
    def __iter__(self):
        yield NS(usage=None,choices=[NS(delta=NS(content="hello"),finish_reason=None)])
        if self.terminal:
            yield NS(usage=NS(prompt_tokens=4,completion_tokens=2),choices=[NS(delta=None,finish_reason="stop")])
    def close(self): self.closed=True

class MonitoringTests(unittest.TestCase):
    def test_stream_success_and_interruption_and_redaction(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,AGENT_EVAL_TELEMETRY=str(Path(temp)/"telemetry.jsonl")):
            stream=Stream()
            client=NS(chat=NS(completions=NS(create=lambda **kw:stream)))
            instrument(client,"agent")
            list(client.chat.completions.create(model="test",stream=True,messages=["SECRET"]))
            stream=Stream(False)
            with self.assertRaisesRegex(RuntimeError,"Incomplete"):
                list(client.chat.completions.create(model="test",stream=True))
            rows=list(read_events(Path(temp)/"telemetry.jsonl"))
            self.assertEqual(rows[1]["input_tokens"],4)
            self.assertTrue(rows[3]["stream_interrupted"])
            self.assertTrue(stream.closed)
            self.assertNotIn("SECRET",(Path(temp)/"telemetry.jsonl").read_text())
            summary=summarize(Path(temp))["roles"]["agent"]
            self.assertEqual(summary["attempts"],2)
            self.assertEqual(summary["errors"],1)
            self.assertEqual(summary["missing_usage"],1)

    def test_retry_grouping_and_tool_errors(self):
        self.assertTrue(tool_failed(dict(response_status=500, response_body="failure")))
        self.assertTrue(tool_failed(dict(response_status=200, response_body={"exit_code":1})))
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,AGENT_EVAL_TELEMETRY=str(Path(temp)/"telemetry.jsonl")):
            attempts=[]
            def request(**kw):
                attempts.append(1)
                if len(attempts)==1: raise TimeoutError()
                return NS(usage=NS(prompt_tokens=1,completion_tokens=1))
            client=NS(chat=NS(completions=NS(create=request)))
            instrument(client,"agent")
            @logical_call
            def run():
                try: client.chat.completions.create(model="test")
                except TimeoutError: client.chat.completions.create(model="test")
            run()
            self.assertEqual(summarize(Path(temp))["roles"]["agent"]["retries"],1)

    def test_failed_nonstream_and_legacy(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,AGENT_EVAL_TELEMETRY=str(Path(temp)/"telemetry.jsonl")):
            def fail(**kw): raise TimeoutError("secret server message")
            client=NS(chat=NS(completions=NS(create=fail)))
            instrument(client,"judge")
            with self.assertRaises(TimeoutError): client.chat.completions.create(model="test")
            raw=(Path(temp)/"telemetry.jsonl").read_text()
            self.assertNotIn("secret server message",raw)
            self.assertEqual(summarize(Path(temp))["roles"]["judge"]["errors"],1)
        with tempfile.TemporaryDirectory() as temp:
            self.assertFalse(summarize(Path(temp))["available"])

if __name__ == "__main__": unittest.main()
