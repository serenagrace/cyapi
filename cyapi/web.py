"""CyAPI's shared HTTP and WebSocket listeners for plugin routes."""

import asyncio
import importlib
import re
import socket
from contextlib import contextmanager

import uvicorn
from fastapi import APIRouter, FastAPI
from starlette.routing import Route, WebSocketRoute

_PARAMETER = re.compile(r"\{[^{}]+\}")
_PATH_PARAMETER = re.compile(r"\{[^{}]+:path\}")
_RESERVED = (
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
)


def _overlap(first, second):
    """Conservatively detect paths which could match the same request."""
    first, second = first.split("/"), second.split("/")
    for left, right in zip(first, second):
        if _PATH_PARAMETER.search(left) or _PATH_PARAMETER.search(right):
            return True
        if left != right and not (_PARAMETER.search(left) or _PARAMETER.search(right)):
            return False
    return len(first) == len(second)


class _Server(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        yield

    def install_signal_handlers(self):
        pass


class WebHost:
    """Collect plugin routes and serve them on each configured localhost port."""

    def __init__(self, ports=(8000,)):
        if isinstance(ports, int):
            ports = [ports]
        if not isinstance(ports, (list, tuple)) or not ports:
            raise ValueError("At least one HTTP listener port is required.")
        self.ports = tuple(self._port(port) for port in ports)
        if len(set(self.ports)) != len(self.ports):
            raise ValueError("HTTP listener ports must be unique.")
        self.default_port = self.ports[0]
        self._registrations = {}
        self.required_routes = []
        self.warnings = []
        self.config_paths = set()
        self._servers = {}
        self._tasks = {}
        self._sockets = {}
        self._started = False
        self._closed = asyncio.Event()

    @staticmethod
    def _port(port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("HTTP listener port must be an integer from 1 to 65535.")
        return port

    def _validate_router(self, owner, router, port):
        if self._started:
            raise RuntimeError("Cannot register routes after the web host starts.")
        if not isinstance(owner, str) or not owner:
            raise ValueError("A route owner is required.")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", owner):
            raise ValueError("Route owner must be a single safe path segment.")
        if not isinstance(router, APIRouter):
            raise TypeError("Plugin routes must be an APIRouter.")
        paths = []
        for route in router.routes:
            if not isinstance(route, (Route, WebSocketRoute)):
                raise ValueError("Nested mounts are not supported in plugin routers.")
            path = route.path
            if any(_overlap(path, reserved) for reserved in _RESERVED):
                raise ValueError(f"Route {path} conflicts with a core endpoint.")
            for existing_owner, existing_path in self._registrations.get(port, ()):
                if existing_owner != owner and _overlap(path, existing_path):
                    raise ValueError(
                        f"Route {path} for {owner} conflicts with "
                        f"{existing_path} owned by {existing_owner} on port {port}."
                    )
            paths.append(path)
        return paths

    def register(self, owner, router):
        """Register a plugin's router on every listener."""
        paths = self._validate_router(owner, router, self.default_port)
        for port in self.ports[1:]:
            self._validate_router(owner, router, port)
        self.config_paths.update(getattr(router, "cynthia_web_config_paths", ()))
        self.required_routes.extend(
            (owner, provider, path)
            for provider, path in getattr(router, "cynthia_web_required_routes", ())
        )
        self.warnings.extend(getattr(router, "cynthia_web_warnings", ()))
        if not paths:
            return
        if not self._servers:
            app = FastAPI()
            for port in self.ports:
                config = uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=port,
                    log_config=None,
                    access_log=True,
                    lifespan="on" if port == self.default_port else "off",
                )
                self._servers[port] = _Server(config)
                self._registrations[port] = []
        self._servers[self.default_port].config.app.include_router(router)
        for port in self.ports:
            self._registrations[port].extend((owner, path) for path in paths)

    def missing_routes(self):
        """Report declared dependencies not provided by their expected owner."""
        registered = set(self._registrations.get(self.default_port, ()))
        return [
            f"{consumer} needs {provider} route {path}, but it is unavailable."
            for consumer, provider, path in self.required_routes
            if (provider, path) not in registered
        ]

    def register_exports(self, owner, exports, context):
        """Create and register all of one plugin's routers as one transaction."""
        if self._started:
            raise RuntimeError("Cannot register routes after the web host starts.")
        routers = []
        for export in exports:
            module, symbol = export.split(":")
            factory = getattr(importlib.import_module(module), symbol)
            plugin_router = factory(context)
            if not isinstance(plugin_router, APIRouter):
                raise TypeError(f"Web export {export} must return an APIRouter.")
            for port in self.ports:
                self._validate_router(owner, plugin_router, port)
            routers.append(plugin_router)
        for router in routers:
            self.register(owner, router)

    async def start(self):
        """Bind all requested ports atomically; do nothing without registrations."""
        if self._started:
            raise RuntimeError("The web host is already started.")
        self._started = True
        try:
            for port in self._servers:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._sockets[port] = sock
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
                sock.listen(2048)
                sock.setblocking(False)
            async with asyncio.timeout(10):
                for port, server in self._servers.items():
                    task = self._tasks[port] = asyncio.create_task(
                        server.serve(sockets=[self._sockets[port]])
                    )
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError(f"HTTP listener on port {port} exited.")
                        await asyncio.sleep(0.01)
        except BaseException:
            await self.close()
            raise

    async def close(self):
        """Stop all listeners and release their sockets."""
        for server in self._servers.values():
            server.should_exit = True
        try:
            async with asyncio.timeout(10):
                await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        except TimeoutError:
            for task in self._tasks.values():
                task.cancel()
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        finally:
            for sock in self._sockets.values():
                sock.close()
            self._sockets.clear()
            self._tasks.clear()
            self._closed.set()

    async def wait(self):
        """Raise if a listener exits unexpectedly, or wait until cancelled."""
        if not self._tasks:
            await self._closed.wait()
            raise RuntimeError("The HTTP host was closed.")
        done, _ = await asyncio.wait(
            self._tasks.values(), return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            await task
        raise RuntimeError("An HTTP listener exited unexpectedly.")
