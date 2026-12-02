from types import SimpleNamespace

from cynthia.utils.drive import Drive
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cyapi.routes import create_router


def client_for(path):
    app = FastAPI()
    app.include_router(create_router(SimpleNamespace(drive=Drive(path))))
    return TestClient(app)


def test_status_and_activity_data_are_served(tmp_path):
    (tmp_path / "user_status.json").write_text('{"name": "test stream"}')
    (tmp_path / "activity_stats.json").write_text('{"bot_started": 1}')
    with client_for(tmp_path) as client:
        assert client.get("/api/user_status").json() == {"name": "test stream"}
        assert client.get("/api/activity_stats").json() == {"bot_started": 1}


def test_truncated_status_returns_last_complete_value(tmp_path):
    status = tmp_path / "user_status.json"
    status.write_text('{"name": "test stream"}')
    with client_for(tmp_path) as client:
        assert client.get("/api/user_status").json() == {"name": "test stream"}
        status.write_text("{")
        assert client.get("/api/user_status").json() == {"name": "test stream"}
        status.write_text("null")
        assert client.get("/api/user_status").json() == {}


def test_disabled_drive_returns_empty_mappings():
    with client_for(None) as client:
        assert client.get("/api/user_status").json() == {}
        assert client.get("/api/activity_stats").json() == {}
