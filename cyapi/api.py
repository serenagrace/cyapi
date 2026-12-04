"""Helpers for registering read-only JSON endpoints."""

import inspect


def register_json(router, path, value):
    """Register a JSON value or a callback evaluated for each request."""

    async def get_value():
        result = value() if callable(value) else value
        if inspect.isawaitable(result):
            result = await result
        return result

    router.add_api_route(path, get_value, methods=["GET"])
