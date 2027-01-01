"""No-cost access-control checks using a real ASGI test client."""
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.demo_access import demo_access


class DemoAccessTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.middleware("http")(demo_access)

        @app.get("/healthz")
        def health():
            return {"status": "ok"}

        @app.get("/api/sessions")
        def sessions():
            return {"sessions": []}

        @app.post("/api/chat")
        def chat():
            return {"ok": True}

        self.client = TestClient(app)
        self.password = "mock-only-" + "x" * 32

    def test_unconfigured_fails_closed(self):
        with patch.dict(os.environ, {"SCANSENSE_DEMO_PASSWORD": ""}):
            self.assertEqual(self.client.get("/healthz").status_code, 200)
            self.assertEqual(self.client.get("/api/sessions").status_code, 503)

    def test_only_owner_can_read_sessions(self):
        with patch.dict(os.environ, {"SCANSENSE_DEMO_PASSWORD": self.password}):
            self.assertEqual(self.client.get("/api/sessions").status_code, 401)
            self.assertEqual(self.client.get("/api/sessions", auth=("demo", "wrong")).status_code, 401)
            response = self.client.get("/api/sessions", auth=("demo", self.password))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_cross_origin_write_is_blocked(self):
        with patch.dict(os.environ, {"SCANSENSE_DEMO_PASSWORD": self.password,
                                     "SCANSENSE_DEMO_ORIGIN": "https://demo.example"}):
            auth = ("demo", self.password)
            self.assertEqual(self.client.post("/api/chat", auth=auth,
                             headers={"origin": "https://other.example"}).status_code, 403)
            self.assertEqual(self.client.post("/api/chat", auth=auth,
                             headers={"origin": "https://demo.example"}).status_code, 200)
