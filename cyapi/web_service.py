"""Daemon-owned lifecycle for CyAPI's shared plugin web host."""

import asyncio
import logging
from urllib.parse import urlsplit

import aiohttp
from cynthia.daemons.service import ServiceDaemon

from cyapi.web import WebHost

logger = logging.getLogger(__name__)


class WebHostDaemon(ServiceDaemon):
    """Run registered plugin routers together in a supervised process."""

    AUTO_RESTART = True
    STARTUP_REPORT_OPERATION = "startup_report"

    def __init__(self, dman):
        self._all_plugins = set(dman.context.plugins.active)
        self._web_plugins = tuple(
            (name, plugin.web, plugin.requires)
            for name, plugin in dman.context.plugins.active.items()
            if plugin.web
        )
        super().__init__(dman)

    async def initialize(self):
        self._active = {name for name, _, _ in self._web_plugins}
        self.context.active_plugins = set(self._all_plugins)
        self._restart_lock = asyncio.Lock()
        self._restart_done = asyncio.Event()
        self._restart_done.set()
        self._restarting = False
        self._restart_error = None
        await self._start_host()
        self._applied_config = self.context.config.dict()

    async def _start_host(self):
        config = self.context.config
        ports = config.get("cyapi.ports", None)
        if ports is None:
            ports = [config.get("web.port", 8000)]
        self.host = WebHost(ports)
        errors = {}
        self._configuration_warnings = []
        registered = []
        legacy = config.get("web.plugins", {})
        if isinstance(legacy, dict):
            for name, settings in legacy.items():
                if isinstance(settings, dict) and "port" in settings:
                    port = settings["port"]
                    if port not in self.host.ports:
                        self._configuration_warnings.append(
                            f"Legacy web.plugins.{name}.port conflicts with "
                            "cyapi.ports; configure the shared ports explicitly."
                        )
        if self._configuration_warnings:
            self.ns.web_errors = errors
            self._registered = registered
            await self.host.start()
            return
        for name, exports, _requires in self._web_plugins:
            if name not in self._active:
                continue
            try:
                self.host.register_exports(
                    name,
                    exports,
                    self.context,
                )
                registered.append(name)
            except Exception as error:
                logger.exception("Could not register web routes for plugin %s.", name)
                errors[name] = str(error)
        self.ns.web_errors = errors
        self._registered = registered
        await self.host.start()

    async def run(self):
        while True:
            host = self.host
            try:
                await host.wait()
            except Exception:
                if host is self.host and not self._restarting:
                    raise
                await self._restart_done.wait()
                if self._restart_error is not None:
                    raise RuntimeError("Shared web host restart failed.") from (
                        self._restart_error
                    )

    async def shutdown(self):
        await self.host.close()
        self._registered = []

    @property
    def operations(self):
        return {
            "status": self.status,
            "restart": self.restart,
            "set_plugins": self.set_plugins,
            "startup_report": self.startup_report,
        }

    async def startup_report(self):
        local_warnings, public_warnings = await asyncio.gather(
            self._local_warnings(), self._public_warnings()
        )
        return {
            "warnings": self._configuration_warnings
            + self.host.warnings
            + self.host.missing_routes()
            + local_warnings
            + public_warnings
            + [
                f"Web routes for {name} are unavailable: {error}"
                for name, error in self.ns.web_errors.items()
            ]
        }

    async def _local_warnings(self):
        registered = set(self.host._registrations.get(self.host.default_port, ()))
        paths = {
            path
            for _, provider, path in self.host.required_routes
            if (provider, path) in registered
        }

        async def check(session, port, path):
            try:
                async with session.get(
                    f"http://127.0.0.1:{port}{path}", allow_redirects=False
                ) as response:
                    if not 200 <= response.status < 300:
                        return f"Local route {path} on port {port} returned HTTP {response.status}."
                    await response.json(content_type=None)
            except Exception:
                return f"Local route {path} on port {port} is unreachable or returned invalid JSON."
            return None

        timeout = aiohttp.ClientTimeout(total=3)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            results = await asyncio.gather(
                *(
                    check(session, port, path)
                    for port in self.host._servers
                    for path in paths
                )
            )
        return [warning for warning in results if warning is not None]

    async def _public_warnings(self):
        base = self.context.config.get("cyapi.public_url", None)
        if not base or not self._registered:
            return []
        try:
            parsed = urlsplit(base)
            hostname = parsed.hostname
        except (TypeError, ValueError):
            return ["Invalid cyapi.public_url; expected an HTTP(S) origin."]
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            return ["Invalid cyapi.public_url; expected an HTTP(S) origin."]
        paths = {path for _, _, path in self.host.required_routes}

        async def check(session, path):
            try:
                async with session.get(
                    base.rstrip("/") + path, allow_redirects=False
                ) as response:
                    if not 200 <= response.status < 300:
                        return f"Public route {path} returned HTTP {response.status}."
                    await response.json(content_type=None)
            except Exception:
                return f"Public route {path} is unreachable or returned invalid JSON."
            return None

        timeout = aiohttp.ClientTimeout(total=3)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            results = await asyncio.gather(*(check(session, path) for path in paths))
        return [warning for warning in results if warning is not None]

    async def status(self):
        return {
            "ports": sorted(self.host._servers),
            "errors": dict(self.ns.web_errors),
            "plugins": list(self._registered),
            "serving": bool(self.host._servers)
            and all(server.started for server in self.host._servers.values()),
        }

    async def restart(self):
        async with self._restart_lock:
            self._restarting = True
            self._restart_done.clear()
            self._restart_error = None
            try:
                await self.host.close()
                await self._start_host()
            except Exception as error:
                self._restart_error = error
                raise
            finally:
                self._restarting = False
                self._restart_done.set()
        return await self.status()

    async def set_plugins(self, names):
        if not isinstance(names, list) or not all(
            isinstance(name, str) for name in names
        ):
            raise ValueError("Active plugin names must be a list of strings.")
        requested = set(names)
        if requested - self._all_plugins:
            raise ValueError("Unknown plugin.")
        self.context.active_plugins = requested
        self._active = requested & {name for name, _, _ in self._web_plugins}
        return await self.restart()

    async def configured(self):
        old = self._applied_config
        new = self.context.config.dict()
        if any(old.get(section) != new.get(section) for section in ("web", "cyapi")):
            await self.restart()
        else:
            from cynthia.utils.config import Config

            registry = getattr(self.context.config, "registry", None)
            old_config, new_config = Config(old, registry=registry), Config(
                new, registry=registry
            )
            if any(
                old_config.get(key) != new_config.get(key)
                for key in self.host.config_paths
            ):
                await self.restart()
        self._applied_config = new
