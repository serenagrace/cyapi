import asyncio
import gzip
import socket
import sys
from multiprocessing import Manager
from types import ModuleType, SimpleNamespace

import httpx
import pytest
from cynthia.plugins import Plugin, PluginManager
from cynthia.utils.config import Config
from cynthia.utils.drive import Drive
from cynthia.utils.ipc import Client, DaemonUnavailable
from cynthia.utils.namespace import Namespace
from fastapi import APIRouter

from cyapi.web import WebHost
from cyapi.web_service import WebHostDaemon


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_web_service_isolates_failed_and_conflicting_plugins(monkeypatch):
    module = ModuleType("test_web_service_exports")

    def router(path, value):
        result = APIRouter()
        result.add_api_route(path, lambda: value)
        return result

    module.first = lambda context: router("/first", "first")
    module.conflict = lambda context: router("/first", "conflict")
    module.child = lambda context: router("/child", "child")
    module.other = lambda context: router("/other", "other")
    monkeypatch.setitem(sys.modules, module.__name__, module)

    async def run():
        port = available_port()
        service = object.__new__(WebHostDaemon)
        service.context = SimpleNamespace(config=Config({"web": {"port": port}}))
        service.ns = SimpleNamespace()
        service._web_plugins = (
            ("first", ("test_web_service_exports:first",), ()),
            ("bad", ("test_web_service_exports:conflict",), ()),
            ("dependent", ("test_web_service_exports:child",), ("bad",)),
            ("other", ("test_web_service_exports:other",), ()),
        )
        service._all_plugins = {name for name, _, _ in service._web_plugins}
        await service.initialize()
        try:
            status = await service.status()
            assert status["ports"] == [port]
            assert set(status["errors"]) == {"bad"}
            async with httpx.AsyncClient() as client:
                base = f"http://127.0.0.1:{port}"
                assert (await client.get(base + "/first")).json() == "first"
                assert (await client.get(base + "/other")).json() == "other"
                assert (await client.get(base + "/child")).json() == "child"
        finally:
            await service.shutdown()

    asyncio.run(run())


def test_legacy_conflicting_port_requires_manual_resolution():
    async def run():
        port = available_port()
        service = object.__new__(WebHostDaemon)
        service.context = SimpleNamespace(
            config=Config(
                {"web": {"port": port, "plugins": {"example": {"port": 9999}}}}
            )
        )
        service.ns = SimpleNamespace()
        service._web_plugins = ()
        service._all_plugins = set()
        await service.initialize()
        try:
            assert not (await service.status())["serving"]
            warnings = (await service.startup_report())["warnings"]
            assert "web.plugins.example.port" in warnings[0]
            assert service.host.ports == (port,)
        finally:
            await service.shutdown()

    asyncio.run(run())


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "https://user:secret@example.com",
        "https://example.com/path",
    ],
)
def test_invalid_public_origin_is_reported_without_request(url):
    async def run():
        service = object.__new__(WebHostDaemon)
        service.context = SimpleNamespace(config=Config({"cyapi": {"public_url": url}}))
        service._registered = ["example"]
        service.host = WebHost()
        assert await service._public_warnings() == [
            "Invalid cyapi.public_url; expected an HTTP(S) origin."
        ]

    asyncio.run(run())


def test_public_origin_reports_blocked_redirected_and_invalid_routes():
    from aiohttp import web

    async def run():
        app = web.Application()

        async def handler(request):
            if request.path == "/ok":
                return web.json_response({"ok": True})
            if request.path == "/blocked":
                return web.Response(status=403)
            if request.path == "/redirect":
                raise web.HTTPFound("/ok")
            return web.Response(text="not json")

        for path in ("/ok", "/blocked", "/redirect", "/invalid"):
            app.router.add_get(path, handler)
        runner = web.AppRunner(app)
        await runner.setup()
        port = available_port()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        try:
            service = object.__new__(WebHostDaemon)
            service.context = SimpleNamespace(
                config=Config({"cyapi": {"public_url": f"http://127.0.0.1:{port}"}})
            )
            service._registered = ["consumer"]
            service.host = WebHost()
            service.host.required_routes = [
                ("consumer", "provider", path)
                for path in ("/ok", "/blocked", "/redirect", "/invalid")
            ]
            warnings = await service._public_warnings()
            assert len(warnings) == 3
            assert "Public route /blocked returned HTTP 403." in warnings
            assert "Public route /redirect returned HTTP 302." in warnings
            assert (
                "Public route /invalid is unreachable or returned invalid JSON."
                in warnings
            )
        finally:
            await runner.cleanup()

    asyncio.run(run())


def test_local_required_route_probes_report_runtime_failures():
    from fastapi.responses import PlainTextResponse

    async def run():
        service = object.__new__(WebHostDaemon)
        service.host = WebHost(available_port())
        router = APIRouter()
        router.add_api_route("/ok", lambda: {"ok": True})
        router.add_api_route("/invalid", lambda: PlainTextResponse("not json"))
        service.host.register("provider", router)
        service.host.required_routes = [
            ("consumer", "provider", "/ok"),
            ("consumer", "provider", "/invalid"),
            ("consumer", "missing", "/missing"),
        ]
        await service.host.start()
        try:
            warnings = await service._local_warnings()
            assert warnings == [
                f"Local route /invalid on port {service.host.default_port} is unreachable or returned invalid JSON."
            ]
            assert "/missing" in service.host.missing_routes()[0]
        finally:
            await service.host.close()

    asyncio.run(run())


def test_web_host_reports_unexpected_listener_exit():
    async def run():
        host = WebHost(available_port())
        router = APIRouter()
        router.add_api_route("/status", lambda: None)
        host.register("plugin", router)
        await host.start()
        try:
            host._servers[host.default_port].should_exit = True
            with pytest.raises(RuntimeError, match="exited unexpectedly"):
                async with asyncio.timeout(5):
                    await host.wait()
        finally:
            await host.close()

    asyncio.run(run())


def test_web_restarts_only_for_declared_configuration_paths():
    async def run():
        service = object.__new__(WebHostDaemon)
        service.context = SimpleNamespace(config=Config({"example": {"value": 1}}))
        service._applied_config = service.context.config.dict()
        service.host = WebHost()
        router = APIRouter()
        router.add_api_route("/example", lambda: None)
        router.cynthia_web_config_paths = ("example.value",)
        service.host.register("example", router)
        from unittest.mock import AsyncMock

        service.restart = AsyncMock()
        service.context.config.set("other", 2)
        await service.configured()
        service.restart.assert_not_awaited()
        service.context.config.set("example.value", 3)
        await service.configured()
        service.restart.assert_awaited_once()

    asyncio.run(run())


def test_web_daemon_serves_and_shuts_down_in_child_process(tmp_path, monkeypatch):
    module = ModuleType("test_web_process_exports")

    def create_router(context):
        router = APIRouter()
        router.add_api_route("/status", lambda: {"name": context.name})
        return router

    module.create_router = create_router
    monkeypatch.setitem(sys.modules, module.__name__, module)
    port = available_port()
    manager = Manager()
    context = SimpleNamespace(
        config=Config({"web": {"port": port}}),
        env=Namespace(),
        args=Namespace(),
        drive_path=None,
        plugins=SimpleNamespace(
            active={
                "example": Plugin(
                    "example",
                    "",
                    web=("test_web_process_exports:create_router",),
                )
            }
        ),
    )
    dman = SimpleNamespace(
        context=context,
        uns=manager.Namespace(),
        namespaces=manager.dict(),
        resources={},
        endpoints={"WebHostDaemon": str(tmp_path / "web.sock")},
    )
    daemon = WebHostDaemon(dman)
    dman.namespaces["WebHostDaemon"] = daemon.ns

    async def run():
        client = Client(dman.endpoints)
        async with asyncio.timeout(10):
            while True:
                try:
                    await client.request("WebHostDaemon", "ready", timeout=1)
                    break
                except (DaemonUnavailable, TimeoutError):
                    await asyncio.sleep(0.05)
        assert daemon.process.is_alive()
        async with httpx.AsyncClient() as http:
            response = await http.get(f"http://127.0.0.1:{port}/status")
            assert response.json() == {"name": "WebHostDaemon"}
        assert await client.request("WebHostDaemon", "status") == {
            "ports": [port],
            "errors": {},
            "plugins": ["example"],
            "serving": True,
        }
        restarted = await client.request("WebHostDaemon", "restart", timeout=10)
        assert restarted["serving"] is True
        async with httpx.AsyncClient() as http:
            response = await http.get(f"http://127.0.0.1:{port}/status")
            assert response.json() == {"name": "WebHostDaemon"}
        await client.request("WebHostDaemon", "shutdown")

    try:
        asyncio.run(run())
    finally:
        daemon.ns.run = False
        daemon.process.join(10)
        if daemon.process.is_alive():
            daemon.process.terminate()
            daemon.process.join(5)
        daemon._manager.shutdown()
        manager.shutdown()
    assert daemon.process.exitcode == 0
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))


def test_manager_reports_collisions_without_disabling_plugins(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from cynthia.daemons import dman as dman_module

    module = ModuleType("test_managed_web_exports")

    def factory(path):
        def create(context):
            router = APIRouter()
            router.add_api_route(path, lambda: path)
            return router

        return create

    module.first = factory("/first")
    module.conflict = factory("/first")
    module.child = factory("/child")
    module.other = factory("/other")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(dman_module, "_core_modules", lambda *args, **kwargs: [])
    plugins = PluginManager(tmp_path / "plugins.toml")
    plugins.active = {
        "api": Plugin("api", "", daemons=("cyapi.web_service:WebHostDaemon",)),
        "first": Plugin("first", "", web=("test_managed_web_exports:first",)),
        "bad": Plugin("bad", "", web=("test_managed_web_exports:conflict",)),
        "bridge": Plugin("bridge", "", requires=("bad",)),
        "child": Plugin(
            "child",
            "",
            requires=("bridge",),
            web=("test_managed_web_exports:child",),
        ),
        "other": Plugin("other", "", web=("test_managed_web_exports:other",)),
    }
    port = available_port()
    context = SimpleNamespace(
        config=Config({"web": {"port": port}}),
        env=Namespace(),
        args=Namespace(),
        drive_path=None,
        plugins=plugins,
    )
    manager = dman_module.DMan(context)

    async def run():
        try:
            await manager.start_services()
            assert set(plugins.active) == {
                "api",
                "first",
                "bad",
                "bridge",
                "child",
                "other",
            }
            assert not plugins.disabled
            status = await manager.request("WebHostDaemon", "status")
            assert status["plugins"] == ["first", "child", "other"]
            assert "bad" in status["errors"]
            event = await asyncio.wait_for(manager._events.get(), 1)
            assert "bad" in event["text"]
            async with httpx.AsyncClient() as client:
                base = f"http://127.0.0.1:{port}"
                assert (await client.get(base + "/first")).json() == "/first"
                assert (await client.get(base + "/other")).json() == "/other"
                assert (await client.get(base + "/child")).json() == "/child"
        finally:
            await manager.stop_daemons()

    asyncio.run(run())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))
