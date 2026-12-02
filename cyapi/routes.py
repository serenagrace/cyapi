"""Status endpoints provided to Cynthia's shared web host."""

import json

from fastapi import APIRouter


def create_router(context):
    """Create status routes using the service's drive."""
    router = APIRouter()
    cache = {"user_status": {}, "activity_stats": {}}

    def read(name):
        if not context.drive.enabled:
            return {}
        try:
            with context.drive.open(f"{name}.json", "r", touch=True) as stream:
                data = json.load(stream)
            data = data or {}
            cache[name].clear()
            cache[name].update(data)
            return data
        except json.JSONDecodeError:
            return dict(cache[name])

    @router.get("/api/user_status")
    async def user_status():
        return read("user_status")

    @router.get("/api/activity_stats")
    async def activity_stats():
        return read("activity_stats")

    return router
