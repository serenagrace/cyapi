import asyncio
from types import SimpleNamespace

from cynthia.bot.cogs.status import StatusCog
from cynthia.daemons.service import ServiceContext
from cynthia.utils.config import Config
from cynthia.utils.drive import Drive
from fastapi import FastAPI
from fastapi.testclient import TestClient
from host_support import cynthia_host

from cyapi.api import register_json
from cyapi.routes import create_router


def test_routes_use_real_service_context_from_cynthia_host(tmp_path, cynthia_host):
    async def run():
        drive = tmp_path / "drive"
        drive.mkdir()
        (drive / "user_status.json").write_text('{"name": "offline"}')
        async with cynthia_host({"bot": {"drive_path": str(drive)}}) as bot:
            bot.status_authority.update("example", {"user_status": {"name": "online"}})
            cog = StatusCog(bot)
            await cog.update_status.coro(cog)
            service = ServiceContext(
                bot.config.dict(),
                bot.env.dict(),
                bot.args.dict(),
                bot._context.drive_path,
                {},
                {},
                bot.dman.uns,
                {},
                "WebHost",
                config_registry=bot.config.registry,
            )
            app = FastAPI()
            app.include_router(create_router(service))
            with TestClient(app) as client:
                assert client.get("/api/user_status").json() == {"name": "online"}

    asyncio.run(run())


def test_missing_snapshot_does_not_restore_old_files(tmp_path):
    (tmp_path / "user_status.json").write_text('{"name": "old status"}')
    (tmp_path / "activity_stats.json").write_text('{"bot_started": 1}')
    app = FastAPI()
    app.include_router(create_router(SimpleNamespace(drive=Drive(tmp_path))))
    with TestClient(app) as client:
        assert client.get("/api/user_status").json() == {}
        assert client.get("/api/activity_stats").json() == {}


def test_status_snapshot_is_available_without_drive():
    app = FastAPI()
    context = SimpleNamespace(
        drive=Drive(None),
        uns=SimpleNamespace(
            status_snapshot={
                "user_status": {"name": "Example"},
                "activity_stats": {"bot_started": 1},
            },
            status_fields={"game": {"description": "Detected game"}},
        ),
    )
    app.include_router(create_router(context))
    with TestClient(app) as client:
        assert client.get("/api/status").json() == {
            "user_status": {"name": "Example"},
            "activity_stats": {"bot_started": 1},
        }
        assert client.get("/api/user_status").json() == {"name": "Example"}
        assert client.get("/api/activity_stats").json() == {"bot_started": 1}
        assert client.get("/api/status_fields").json() == {
            "game": {"description": "Detected game"}
        }


def test_cyclient_mapping_does_not_change_other_consumers():
    context = SimpleNamespace(
        config=Config({"cyapi": {"cyclient_fields": {"details": "event"}}}),
        uns=SimpleNamespace(
            status_snapshot={
                "user_status": {"name": "Game", "details": "Hunting"},
                "event": "Charity stream",
            }
        ),
    )
    app = FastAPI()
    app.include_router(create_router(context))
    with TestClient(app) as client:
        assert client.get("/api/user_status").json()["details"] == "Hunting"
        assert (
            client.get("/api/user_status?consumer=cyclient").json()["details"]
            == "Charity stream"
        )


def test_invalid_cyclient_mapping_warns_without_disabling_routes():
    context = SimpleNamespace(
        config=Config({"cyapi": {"cyclient_fields": {"unsupported": "game"}}}),
        uns=SimpleNamespace(status_snapshot={"user_status": {"name": "Game"}}),
    )
    router = create_router(context)
    assert "Invalid CyClient status mapping" in router.cynthia_web_warnings[0]
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/api/user_status?consumer=cyclient").json() == {
            "name": "Game"
        }


def test_json_registration_reads_the_current_value():
    from fastapi import APIRouter

    state = {"count": 1}
    router = APIRouter()
    register_json(router, "/api/count", lambda: dict(state))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/api/count").json() == {"count": 1}
        state["count"] = 2
        assert client.get("/api/count").json() == {"count": 2}
