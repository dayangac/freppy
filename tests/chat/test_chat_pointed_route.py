from chat_helpers import step
from fastapi.testclient import TestClient

from freppy.server import create_app


def test_a_message_can_say_what_it_is_about(desk):
    d = desk(step("A resistor."))
    with TestClient(create_app(d.engine), base_url="http://127.0.0.1") as web:
        chat = web.post("/api/chats", json={"design_path": "tiny.kicad_sch"}).json()["id"]
        url, about = f"/api/chats/{chat}/messages", {"source": {"design_path": "tiny.kicad_sch"}}
        assert web.post(url, json={"text": "this", "about": about}).status_code == 422
        gone = {"source": {"run_id": "20260101-000000-aaaaaa"}, "refs": ["R1"]}
        assert web.post(url, json={"text": "this", "about": gone}).status_code == 404
        sent = web.post(url, json={"text": "what is this", "about": about | {"refs": ["R1"]}})
        assert sent.json()["items"][0]["targets"][0]["refs"] == ["R1"]
