"""Tests for reading info booleans."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import aiohttp
from aiohttp import web
import jsonrpc_base
import pytest

from pykodi import Kodi, get_kodi_connection

BOOLEANS = ["System.ScreenSaverActive", "System.DPMSActive"]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        pytest.param(
            {"System.ScreenSaverActive": True, "System.DPMSActive": False},
            {"System.ScreenSaverActive": True, "System.DPMSActive": False},
            id="values",
        ),
        pytest.param(None, {}, id="null"),
    ],
)
def test_get_infobooleans(
    reply: Optional[Dict[str, bool]], expected: Dict[str, bool]
) -> None:
    requests: List[Dict[str, Any]] = []

    async def run() -> Dict[str, bool]:
        async def jsonrpc(request: web.Request) -> web.WebSocketResponse:
            websocket = web.WebSocketResponse()
            await websocket.prepare(request)
            async for message in websocket:
                call = json.loads(message.data)
                requests.append(call)
                await websocket.send_json(
                    {"jsonrpc": "2.0", "id": call["id"], "result": reply}
                )
            return websocket

        app = web.Application()
        app.router.add_get("/jsonrpc", jsonrpc)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        try:
            async with aiohttp.ClientSession() as session:
                connection = get_kodi_connection(
                    "127.0.0.1", 8080, port, None, None, timeout=5, session=session
                )
                await connection.connect()
                try:
                    return await Kodi(connection).get_infobooleans(BOOLEANS)
                finally:
                    await connection.close()
        finally:
            await runner.cleanup()

    result = asyncio.run(run())

    assert result == expected
    assert all(type(value) is bool for value in result.values())
    assert [(call["method"], call["params"]) for call in requests] == [
        (
            "XBMC.GetInfoBooleans",
            {"booleans": ["System.ScreenSaverActive", "System.DPMSActive"]},
        )
    ]


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(
            jsonrpc_base.ProtocolError(
                -32602,
                "Invalid params.",
                {
                    "jsonrpc": "2.0",
                    "error": {"code": -32602, "message": "Invalid params."},
                    "id": 1,
                },
            ),
            id="protocol",
        ),
        pytest.param(
            jsonrpc_base.TransportError(
                "Transport Error", None, aiohttp.ServerDisconnectedError()
            ),
            id="transport",
        ),
    ],
)
def test_get_infobooleans_error_is_raised(error: Exception) -> None:
    async def get_info_booleans(**params: Any) -> Dict[str, bool]:
        raise error

    server = SimpleNamespace(XBMC=SimpleNamespace(GetInfoBooleans=get_info_booleans))
    kodi = Kodi(SimpleNamespace(server=server))

    with pytest.raises(type(error)) as raised:
        asyncio.run(kodi.get_infobooleans(BOOLEANS))

    assert raised.value is error
