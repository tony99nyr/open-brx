"""Mission Control tunnel lan routes."""
from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route

from ..tunnel import TunnelError
from .. import fieldwifi

def routes(ctx) -> list[BaseRoute]:
    s = ctx.s
    body = ctx.body
    _err = ctx.err
    wifi_path = getattr(s, "field_wifi_path", None)

    async def tunnel(req):
        """A28.1: start / stop the public node socket. `lan.public` is the answer in every case."""
        b = await body(req)
        on = b.get("on")
        if not isinstance(on, bool):
            return _err("on must be true or false")
        try:
            return JSONResponse(await s.set_tunnel(on))
        except TunnelError as e:
            return _err(str(e), e.status)

    def field_wifi_shape():
        saved = fieldwifi.load(wifi_path)
        return {"ssid": saved["ssid"] if saved else None, "set": saved is not None,
                "open": bool(saved is not None and saved["password"] == "")}

    async def field_wifi_get(req):
        return JSONResponse(field_wifi_shape())

    async def field_wifi_put(req):
        b = await body(req)
        password = b.get("password")
        if password is None:    # no password sent: keep the saved one, so a renamed network keeps its password
            saved = fieldwifi.load(wifi_path)
            password = saved["password"] if saved else None
        try:
            fieldwifi.save(b.get("ssid"), password, wifi_path)
        except ValueError as e:
            return _err(str(e))
        return JSONResponse(field_wifi_shape())

    async def field_wifi_delete(req):
        fieldwifi.clear(wifi_path)
        return JSONResponse(field_wifi_shape())


    return [
        Route("/api/tunnel", tunnel, methods=["POST"]),
        Route("/api/field_wifi", field_wifi_get, methods=["GET"]),
        Route("/api/field_wifi", field_wifi_put, methods=["PUT"]),
        Route("/api/field_wifi", field_wifi_delete, methods=["DELETE"]),
    ]
