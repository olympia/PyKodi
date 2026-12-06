"""Tests for the JSON-RPC parameters built by the library getters."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiohttp
from aiohttp import web
import jsonrpc_base
import pytest

from pykodi import Kodi, get_kodi_connection

Call = Tuple[str, Dict[str, Any]]


def recording_kodi(
    replies: Optional[Dict[str, Dict[str, Any]]] = None,
    errors: Optional[Dict[str, Exception]] = None,
) -> Tuple[Kodi, List[Call]]:
    calls: List[Call] = []

    def recorder(name: str) -> Callable[..., Awaitable[Dict[str, Any]]]:
        async def record(**params: Any) -> Dict[str, Any]:
            calls.append((name, params))
            if name in (errors or {}):
                raise (errors or {})[name]
            return (replies or {}).get(name, {})

        return record

    server = SimpleNamespace(
        **{
            namespace: SimpleNamespace(
                **{method: recorder(f"{namespace}.{method}") for method in methods}
            )
            for namespace, methods in (
                (
                    "AudioLibrary",
                    ("GetAlbums", "GetArtists", "GetSongs", "GetSongDetails"),
                ),
                (
                    "VideoLibrary",
                    ("GetEpisodes", "GetEpisodeDetails", "GetMovies", "GetTVShows"),
                ),
                ("PVR", ("GetChannelDetails",)),
                ("Playlist", ("Add", "Clear")),
            )
        }
    )
    return Kodi(SimpleNamespace(server=server)), calls


def test_get_episodes_sends_season_zero() -> None:
    kodi, calls = recording_kodi()

    asyncio.run(kodi.get_episodes(tv_show_id=1, season_id=0))

    assert calls == [("VideoLibrary.GetEpisodes", {"tvshowid": 1, "season": 0})]


def test_get_episodes_keeps_season_zero_but_omits_other_falsey_params() -> None:
    kodi, calls = recording_kodi()

    asyncio.run(kodi.get_episodes(tv_show_id=0, season_id=0, properties=[]))

    assert calls == [("VideoLibrary.GetEpisodes", {"season": 0})]


def test_get_episodes_does_not_treat_false_as_season_zero() -> None:
    kodi, calls = recording_kodi()

    asyncio.run(kodi.get_episodes(tv_show_id=1, season_id=False, properties=[]))

    assert calls == [("VideoLibrary.GetEpisodes", {"tvshowid": 1})]


LIBRARY_QUERIES = [
    pytest.param("get_albums", {}, 3, "AudioLibrary.GetAlbums", "album", id="albums"),
    pytest.param(
        "get_artists", {}, 1, "AudioLibrary.GetArtists", "artist", id="artists"
    ),
    pytest.param("get_songs", {}, 3, "AudioLibrary.GetSongs", "title", id="songs"),
    pytest.param("get_movies", {}, 1, "VideoLibrary.GetMovies", "title", id="movies"),
    pytest.param(
        "get_tv_shows", {}, 1, "VideoLibrary.GetTVShows", "title", id="tv_shows"
    ),
    pytest.param(
        "get_episodes",
        {"tv_show_id": None, "season_id": None},
        3,
        "VideoLibrary.GetEpisodes",
        "title",
        id="episodes",
    ),
]
QUERY_FIELDS = ("method", "arguments", "positional", "kodi_method", "field")
FIRST_20 = {"start": 0, "end": 20}
TITLE_RULE = {"field": "title", "operator": "contains", "value": "Example"}


def name_rule(field: str) -> Dict[str, str]:
    return {"field": field, "operator": "contains", "value": "Example"}


@pytest.mark.parametrize(QUERY_FIELDS, LIBRARY_QUERIES)
def test_unfiltered_library_query_omits_filter(
    method: str,
    arguments: Dict[str, Any],
    positional: int,
    kodi_method: str,
    field: str,
) -> None:
    reply = {"limits": {"start": 0, "end": 1, "total": 1}, "from": kodi_method}
    kodi, calls = recording_kodi({kodi_method: reply})

    result = asyncio.run(getattr(kodi, method)(**arguments))

    assert result == reply
    assert calls == [(kodi_method, {})]


@pytest.mark.parametrize(QUERY_FIELDS, LIBRARY_QUERIES)
@pytest.mark.parametrize(
    "parameters",
    [("properties", "filter", "limits"), ("filter",), ("limits",)],
    ids=["filter_and_limits", "filter", "limits"],
)
def test_library_query_sends_filter_and_limits(
    method: str,
    arguments: Dict[str, Any],
    positional: int,
    kodi_method: str,
    field: str,
    parameters: Tuple[str, ...],
) -> None:
    kodi, calls = recording_kodi()
    values = {
        "properties": ["thumbnail"],
        "filter": name_rule(field),
        "limits": FIRST_20,
    }
    given = {name: values[name] for name in parameters}

    asyncio.run(getattr(kodi, method)(**arguments, **given))

    assert calls == [(kodi_method, given)]


@pytest.mark.parametrize(QUERY_FIELDS, LIBRARY_QUERIES)
def test_filter_is_keyword_only(
    method: str,
    arguments: Dict[str, Any],
    positional: int,
    kodi_method: str,
    field: str,
) -> None:
    kodi, calls = recording_kodi()

    with pytest.raises(TypeError):
        getattr(kodi, method)(*[None] * positional, name_rule(field))

    assert calls == []


@pytest.mark.parametrize(
    ("method", "library_id", "kodi_method", "id_filter"),
    [
        pytest.param(
            "get_albums",
            {"artist_id": 2},
            "AudioLibrary.GetAlbums",
            {"artistid": 2},
            id="albums_artist",
        ),
        pytest.param(
            "get_songs",
            {"artist_id": 2},
            "AudioLibrary.GetSongs",
            {"artistid": 2},
            id="songs_artist",
        ),
        pytest.param(
            "get_songs",
            {"album_id": 3},
            "AudioLibrary.GetSongs",
            {"albumid": 3},
            id="songs_album",
        ),
    ],
)
@pytest.mark.parametrize(
    "extra", [{}, {"filter": {}}], ids=["no_filter", "empty_filter"]
)
def test_library_id_is_sent_as_filter(
    method: str,
    library_id: Dict[str, int],
    kodi_method: str,
    id_filter: Dict[str, int],
    extra: Dict[str, Any],
) -> None:
    kodi, calls = recording_kodi()

    asyncio.run(getattr(kodi, method)(**library_id, **extra, limits=FIRST_20))

    assert calls == [(kodi_method, {"filter": id_filter, "limits": FIRST_20})]


@pytest.mark.parametrize("method", ["get_albums", "get_songs"])
@pytest.mark.parametrize(
    "library_id", [{"artist_id": 2}, {"album_id": 3}], ids=["artist", "album"]
)
def test_filter_with_a_library_id_is_rejected(
    method: str, library_id: Dict[str, int]
) -> None:
    kodi, calls = recording_kodi()

    with pytest.raises(ValueError):
        asyncio.run(getattr(kodi, method)(**library_id, filter=TITLE_RULE))

    assert calls == []


def test_filter_and_limits_reach_kodi() -> None:
    async def run() -> Dict[str, Any]:
        async def jsonrpc(request: web.Request) -> web.WebSocketResponse:
            websocket = web.WebSocketResponse()
            await websocket.prepare(request)
            async for message in websocket:
                call = json.loads(message.data)
                await websocket.send_json(
                    {"jsonrpc": "2.0", "id": call["id"], "result": call["params"]}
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
                    return await Kodi(connection).get_movies(
                        filter=TITLE_RULE, limits=FIRST_20
                    )
                finally:
                    await connection.close()
        finally:
            await runner.cleanup()

    assert asyncio.run(run()) == {"filter": TITLE_RULE, "limits": FIRST_20}


@pytest.mark.parametrize(
    ("method", "arguments"),
    [
        pytest.param("get_albums", {"album_id": 3}, id="albums_by_album"),
        pytest.param(
            "get_albums", {"artist_id": 2, "album_id": 3}, id="albums_by_both"
        ),
        pytest.param("get_songs", {"artist_id": 2, "album_id": 3}, id="songs_by_both"),
        pytest.param(
            "get_songs",
            {"artist_id": 2, "album_id": 3, "filter": TITLE_RULE},
            id="songs_by_all",
        ),
    ],
)
def test_library_ids_kodi_cannot_filter_by_are_rejected(
    method: str, arguments: Dict[str, Any]
) -> None:
    kodi, calls = recording_kodi()

    with pytest.raises(ValueError):
        asyncio.run(getattr(kodi, method)(**arguments))

    assert calls == []


def test_album_id_is_rejected_when_given_by_position() -> None:
    kodi, calls = recording_kodi()

    with pytest.raises(ValueError):
        asyncio.run(kodi.get_albums(None, 3))

    assert calls == []


def test_album_id_zero_is_not_rejected() -> None:
    kodi, calls = recording_kodi()

    asyncio.run(kodi.get_albums(None, 0))

    assert calls == [("AudioLibrary.GetAlbums", {})]


@pytest.mark.parametrize(
    ("channel_id", "arguments", "sent"),
    [
        pytest.param(
            5,
            {"properties": ["channel", "icon"]},
            {"channelid": 5, "properties": ["channel", "icon"]},
            id="properties",
        ),
        pytest.param(7, {}, {"channelid": 7}, id="no_properties"),
        pytest.param(7, {"properties": None}, {"channelid": 7}, id="none"),
        pytest.param(7, {"properties": []}, {"channelid": 7}, id="empty"),
    ],
)
def test_get_channel_details(
    channel_id: int, arguments: Dict[str, Any], sent: Dict[str, Any]
) -> None:
    reply = {"channeldetails": {"channelid": channel_id, "label": f"Ch {channel_id}"}}
    kodi, calls = recording_kodi({"PVR.GetChannelDetails": reply})

    result = asyncio.run(kodi.get_channel_details(channel_id, **arguments))

    assert result == reply
    assert calls == [("PVR.GetChannelDetails", sent)]


@pytest.mark.parametrize(
    ("getter", "id_argument", "method", "id_name", "details"),
    [
        pytest.param(
            "get_episode_details",
            "episode_id",
            "VideoLibrary.GetEpisodeDetails",
            "episodeid",
            "episodedetails",
            id="episode",
        ),
        pytest.param(
            "get_song_details",
            "song_id",
            "AudioLibrary.GetSongDetails",
            "songid",
            "songdetails",
            id="song",
        ),
    ],
)
@pytest.mark.parametrize(
    ("arguments", "sent"),
    [
        pytest.param(
            {"properties": ["title", "art"]},
            {"properties": ["title", "art"]},
            id="properties",
        ),
        pytest.param({}, {}, id="no_properties"),
        pytest.param({"properties": None}, {}, id="none"),
        pytest.param({"properties": []}, {}, id="empty"),
    ],
)
def test_get_episode_and_song_details(
    getter: str,
    id_argument: str,
    method: str,
    id_name: str,
    details: str,
    arguments: Dict[str, Any],
    sent: Dict[str, Any],
) -> None:
    kodi, calls = recording_kodi({method: {details: {id_name: 9, "label": "Example"}}})

    result = asyncio.run(getattr(kodi, getter)(**{id_argument: 9}, **arguments))

    assert result == {details: {id_name: 9, "label": "Example"}}
    assert calls == [(method, {id_name: 9, **sent})]


@pytest.mark.parametrize(
    ("getter", "method"),
    [
        pytest.param(
            "get_episode_details", "VideoLibrary.GetEpisodeDetails", id="episode"
        ),
        pytest.param("get_song_details", "AudioLibrary.GetSongDetails", id="song"),
    ],
)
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
def test_episode_and_song_details_error_is_raised(
    getter: str, method: str, error: Exception
) -> None:
    kodi, calls = recording_kodi(errors={method: error})

    with pytest.raises(type(error)) as raised:
        asyncio.run(getattr(kodi, getter)(9))

    assert raised.value is error
    assert [name for name, _ in calls] == [method]


# The false recursive must reach Kodi as given.
DIRECTORY_ITEM = {"directory": "/video", "recursive": False, "media": "video"}


@pytest.mark.parametrize(
    ("method", "arguments", "sent"),
    [
        pytest.param(
            "clear_playlist", (), ("Playlist.Clear", {"playlistid": 0}), id="clear"
        ),
        pytest.param(
            "clear_playlist",
            (1,),
            ("Playlist.Clear", {"playlistid": 1}),
            id="clear_video",
        ),
        pytest.param(
            "clear_playlist",
            (2,),
            ("Playlist.Clear", {"playlistid": 2}),
            id="clear_picture",
        ),
        pytest.param(
            "add_to_playlist",
            (1, {"episodeid": 3}),
            ("Playlist.Add", {"playlistid": 1, "item": {"episodeid": 3}}),
            id="add_one",
        ),
        pytest.param(
            "add_to_playlist",
            (1, DIRECTORY_ITEM),
            ("Playlist.Add", {"playlistid": 1, "item": DIRECTORY_ITEM}),
            id="add_directory",
        ),
        pytest.param(
            "add_to_playlist",
            (2, [{"episodeid": 3}, DIRECTORY_ITEM]),
            (
                "Playlist.Add",
                {"playlistid": 2, "item": [{"episodeid": 3}, DIRECTORY_ITEM]},
            ),
            id="add_list",
        ),
        pytest.param(
            "add_song_to_playlist",
            (5,),
            ("Playlist.Add", {"playlistid": 0, "item": {"songid": 5}}),
            id="add_song",
        ),
        pytest.param(
            "add_album_to_playlist",
            (6,),
            ("Playlist.Add", {"playlistid": 0, "item": {"albumid": 6}}),
            id="add_album",
        ),
        pytest.param(
            "add_artist_to_playlist",
            (7,),
            ("Playlist.Add", {"playlistid": 0, "item": {"artistid": 7}}),
            id="add_artist",
        ),
    ],
)
def test_playlist_requests(method: str, arguments: Tuple[Any, ...], sent: Call) -> None:
    kodi, calls = recording_kodi()

    asyncio.run(getattr(kodi, method)(*arguments))

    assert calls == [sent]
    # Kodi gets JSON, where false and 0 differ.
    assert json.dumps(calls, sort_keys=True) == json.dumps([sent], sort_keys=True)


@pytest.mark.parametrize(
    ("method", "arguments", "kodi_method"),
    [
        pytest.param(
            "add_to_playlist", (3, {"episodeid": 3}), "Playlist.Add", id="add"
        ),
        pytest.param("clear_playlist", (3,), "Playlist.Clear", id="clear"),
    ],
)
def test_playlist_error_is_raised(
    method: str, arguments: Tuple[Any, ...], kodi_method: str
) -> None:
    error = jsonrpc_base.ProtocolError(
        -32602, "Invalid params.", {"code": -32602, "message": "Invalid params."}
    )
    kodi, calls = recording_kodi(errors={kodi_method: error})

    with pytest.raises(jsonrpc_base.ProtocolError) as raised:
        asyncio.run(getattr(kodi, method)(*arguments))

    assert raised.value is error
    assert [name for name, _ in calls] == [kodi_method]
