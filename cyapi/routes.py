"""Status endpoints provided to Cynthia's shared web host."""

from cynthia.utils.status import map_status_fields
from fastapi import APIRouter

CYCLIENT_FIELDS = {"type", "name", "details", "state"}


def create_router(context):
    """Create status routes using the current shared snapshot."""
    router = APIRouter()
    router.cynthia_web_config_paths = ("cyapi.cyclient_fields",)
    config = getattr(context, "config", None)
    mapping = config.get("cyapi.cyclient_fields", {}) if config else {}
    try:
        map_status_fields({}, CYCLIENT_FIELDS, overrides=mapping)
    except ValueError as error:
        router.cynthia_web_warnings = [f"Invalid CyClient status mapping: {error}"]
        mapping = {}
    if mapping is None:
        mapping = {}

    def read(name):
        snapshot = getattr(getattr(context, "uns", None), "status_snapshot", None)
        if isinstance(snapshot, dict) and name in snapshot:
            return dict(snapshot[name] or {})
        return {}

    @router.get("/api/status")
    async def status():
        snapshot = getattr(getattr(context, "uns", None), "status_snapshot", None)
        return dict(snapshot) if isinstance(snapshot, dict) else {}

    @router.get("/api/status_fields")
    async def status_fields():
        fields = getattr(getattr(context, "uns", None), "status_fields", None)
        return dict(fields) if isinstance(fields, dict) else {}

    @router.get("/api/user_status")
    async def user_status(consumer: str = ""):
        result = read("user_status")
        if consumer == "cyclient":
            snapshot = getattr(getattr(context, "uns", None), "status_snapshot", None)
            snapshot = snapshot if isinstance(snapshot, dict) else {}
            mapped = map_status_fields(snapshot, CYCLIENT_FIELDS, overrides=mapping)
            for name in mapping:
                result.pop(name, None)
            result.update(mapped)
        return result

    @router.get("/api/activity_stats")
    async def activity_stats():
        return read("activity_stats")

    return router
