"""The middleware stack from ``start_server.py`` must not block legitimate requests.

Scripts, SDKs and other services call ``/invocations`` without an ``Origin`` header;
only browsers send one. These tests check that such a request still reaches the agent,
while a request sent from another site's page is refused. Clients also resend the whole
conversation on every request, so a long thread must keep reaching the agent too, and
images in older turns are replaced with text before the agent sees them.
"""

import asyncio
import json
import os
import unittest
from unittest import mock

from agent_server.security import (
    MAX_BODY_BYTES,
    MAX_JSON_VALUES,
    RequestValidationMiddleware,
    SecurityMiddleware,
)

# agent_server.utils reads the Lakebase settings when it is imported.
os.environ.setdefault("LAKEBASE_AUTOSCALING_ENDPOINT", "test-endpoint")
from agent_server.utils import check_request_limits  # noqa: E402

APP_URL = "https://my-agent-1234567890.aws.databricksapps.com"
BODY = {"input": [{"role": "user", "content": "What is 2+2?"}]}
OMITTED = {"type": "input_text", "text": "[image omitted]"}
THREAD_ID = "0b7c3f9e-5d2a-4c1b-9e8f-7a6b5c4d3e2f"


def send_invocations(raw: bytes, origin=None, validate=lambda body: None):
    """Send raw POST /invocations bytes through the middleware.

    Return (status, raw bodies the agent got, Content-Length headers the agent got).
    """
    received, lengths = [], []

    async def agent(scope, receive, send):
        received.append((await receive())["body"])
        lengths.append(dict(scope["headers"]).get(b"content-length"))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    app = SecurityMiddleware(RequestValidationMiddleware(agent, validate=validate))
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    scope = {"type": "http", "method": "POST", "path": "/invocations", "headers": headers}
    sent = []

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent[0]["status"], received, lengths


def post_invocations(origin=None, body=BODY, validate=lambda body: None):
    """Send POST /invocations through the middleware; return (status, bodies the agent got)."""
    status, received, _ = send_invocations(json.dumps(body).encode(), origin, validate)
    return status, [json.loads(raw) for raw in received]


def image_chat(turns: int, image_url: str = "data:image/png;base64," + "A" * 1_500_000):
    """A chat where each user turn sends one image, with an assistant reply after it."""
    items = []
    for i in range(turns):
        items.append(
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": f"question {i}"},
                    {"type": "input_image", "image_url": image_url},
                ],
            }
        )
        items.append({"role": "assistant", "content": f"answer {i}"})
    return {"input": items}


@mock.patch.dict(os.environ, {"DATABRICKS_APP_URL": APP_URL, "ALLOWED_ORIGINS": ""})
class InvocationsOriginTest(unittest.TestCase):
    def test_request_without_origin_reaches_agent(self):
        self.assertEqual(post_invocations(), (200, [BODY]))

    def test_request_from_app_origin_reaches_agent(self):
        self.assertEqual(post_invocations(APP_URL), (200, [BODY]))

    def test_request_from_other_site_is_refused(self):
        self.assertEqual(post_invocations("https://evil.example"), (403, []))

    def test_request_with_null_origin_is_refused(self):
        self.assertEqual(post_invocations("null"), (403, []))


@mock.patch.dict(os.environ, {"DATABRICKS_APP_URL": APP_URL, "ALLOWED_ORIGINS": ""})
class InvocationsSizeTest(unittest.TestCase):
    def test_long_chat_with_large_tool_output_reaches_agent(self):
        items = []
        for i in range(5_000):
            items += [
                {"role": "user", "content": f"question {i}"},
                {"type": "function_call", "call_id": f"call_{i}", "name": "lookup", "arguments": "{}"},
                {"type": "function_call_output", "call_id": f"call_{i}", "output": "result"},
            ]
        items[2]["output"] = "x" * 1_000_000
        body = {"input": items}
        self.assertEqual(post_invocations(body=body, validate=check_request_limits), (200, [body]))

    def test_chat_with_large_images_reaches_agent(self):
        image = {"type": "input_image", "image_url": "data:image/png;base64," + "A" * 8_000_000}
        content = [{"type": "input_text", "text": "Compare these."}] + [image] * 3
        body = {"input": [{"role": "user", "content": content}]}
        self.assertEqual(post_invocations(body=body, validate=check_request_limits), (200, [body]))

    def test_body_over_size_limit_is_refused(self):
        body = {"input": [{"role": "user", "content": "x" * MAX_BODY_BYTES}]}
        self.assertEqual(post_invocations(body=body), (413, []))

    def test_body_with_too_many_values_is_refused_before_validation(self):
        validated = []
        status, received = post_invocations(body={"input": [{}] * 300_000}, validate=validated.append)
        self.assertEqual((status, received, validated), (400, [], []))

    def test_long_image_chat_reaches_agent_with_only_latest_images(self):
        body = image_chat(15)
        raw = json.dumps(body).encode()
        self.assertLess(len(raw), MAX_BODY_BYTES)

        status, received, lengths = send_invocations(raw, validate=check_request_limits)

        expected = image_chat(15)
        for item in expected["input"][:26]:  # turns 0-12; turns 13 and 14 keep their images
            if item.get("role") == "user":
                item["content"][1] = OMITTED
        self.assertEqual(status, 200)
        self.assertEqual([json.loads(r) for r in received], [expected])
        self.assertEqual(lengths, [str(len(received[0])).encode()])

    def test_two_image_turns_are_not_trimmed(self):
        body = image_chat(2)
        self.assertEqual(post_invocations(body=body, validate=check_request_limits), (200, [body]))

    def test_images_over_the_raw_limit_are_refused_before_trimming(self):
        body = image_chat(20, image_url="data:image/png;base64," + "A" * 1_700_000)
        validated = []
        self.assertEqual(post_invocations(body=body, validate=validated.append), (413, []))
        self.assertEqual(validated, [])

    def test_other_image_forms_in_older_turns_are_replaced(self):
        pdf = {
            "type": "input_file",
            "file_data": "data:application/pdf;base64,AAAA",
            "filename": "a.pdf",
        }
        image_file = {
            "type": "input_file",
            "file_data": "data:image/png;base64,AAAA",
            "filename": "a.png",
        }
        image = {"type": "input_image", "image_url": "data:image/png;base64,AAAA"}
        items = [
            {"role": "user", "content": [{"type": "input_text", "text": "first"}, image_file, pdf]},
            {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": [{"type": "input_text", "text": "result"}, image],
            },
            {"role": "user", "content": "second"},
            {"role": "user", "content": [image]},
        ]
        body = {"input": items}
        expected = {
            "input": [
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": "first"}, OMITTED, pdf],
                },
                {
                    "type": "function_call_output",
                    "call_id": "call_1",
                    "output": [{"type": "input_text", "text": "result"}, OMITTED],
                },
                {"role": "user", "content": "second"},
                {"role": "user", "content": [image]},
            ]
        }
        status, received = post_invocations(body=body, validate=check_request_limits)
        self.assertEqual((status, received), (200, [expected]))

    def test_json_value_limit_still_applies_after_images_are_omitted(self):
        image = {"type": "input_image", "image_url": "data:image/png;base64,AAAA"}
        items = [{"role": "user", "content": [image]} for _ in range(3)]
        items += [{}] * MAX_JSON_VALUES
        validated = []
        status, received = post_invocations(body={"input": items}, validate=validated.append)
        self.assertEqual((status, received, validated), (400, [], []))

    def test_text_only_request_reaches_agent_byte_for_byte(self):
        turns = [
            {"role": "user", "content": f"question {i}"}
            if i % 2 == 0
            else {"role": "assistant", "content": f"answer {i}"}
            for i in range(10)
        ]
        raw = json.dumps({"input": turns}, indent=2).encode()
        status, received, lengths = send_invocations(raw, validate=check_request_limits)
        self.assertEqual((status, received, lengths), (200, [raw], [str(len(raw)).encode()]))


@mock.patch.dict(os.environ, {"DATABRICKS_APP_URL": APP_URL, "ALLOWED_ORIGINS": ""})
class ThreadIdTest(unittest.TestCase):
    """A resumed background request gets a new session id built from ``thread_id`` when it
    is set, so there a ``thread_id`` that isn't a valid session id would make the resume fail."""

    def test_background_request_with_uuid_thread_id_reaches_agent(self):
        body = {**BODY, "background": True, "custom_inputs": {"thread_id": THREAD_ID}}
        self.assertEqual(post_invocations(body=body, validate=check_request_limits), (200, [body]))

    def test_background_request_with_other_thread_id_is_refused(self):
        custom_inputs = {"thread_id": "my-thread", "session_id": THREAD_ID}
        body = {**BODY, "background": True, "custom_inputs": custom_inputs}
        self.assertEqual(post_invocations(body=body, validate=check_request_limits), (400, []))

    def test_other_thread_id_is_ignored_outside_background_mode(self):
        body = {**BODY, "custom_inputs": {"thread_id": "my-thread"}}
        self.assertEqual(post_invocations(body=body, validate=check_request_limits), (200, [body]))


if __name__ == "__main__":
    unittest.main()
