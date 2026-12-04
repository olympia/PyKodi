"""Tests for the player commands sent to the first active player."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

from pykodi import Kodi

Call = Tuple[str, Tuple[Any, ...]]


class KodiFailure(Exception):
    """Raised by the recorder for the request that fails."""


def recording_kodi(
    players: List[Dict[str, Any]],
    fail_at: Optional[int] = None,
    canseek: bool = True,
) -> Tuple[Kodi, List[Call]]:
    calls: List[Call] = []

    def recorder(name: str, result: Any = "OK") -> Callable[..., Any]:
        async def record(*args: Any) -> Any:
            calls.append((name, args))
            if len(calls) - 1 == fail_at:
                raise KodiFailure(name)
            return result

        return record

    player = SimpleNamespace(
        GetActivePlayers=recorder("GetActivePlayers", players),
        GetProperties=recorder("GetProperties", {"canseek": canseek}),
        **{
            method: recorder(method) for method in ("GoTo", "PlayPause", "Seek", "Stop")
        },
    )
    return Kodi(SimpleNamespace(server=SimpleNamespace(Player=player))), calls


# The requests after GetActivePlayers, without the player ID.
PLAYER_COMMANDS = [
    ("play_pause", (), [("PlayPause", ("toggle",))]),
    ("play", (), [("PlayPause", (True,))]),
    ("pause", (), [("PlayPause", (False,))]),
    ("stop", (), [("Stop", ())]),
    ("next_track", (), [("GoTo", ("next",))]),
    (
        "previous_track",
        (),
        [
            ("GetProperties", (["canseek"],)),
            ("Seek", ({"percentage": 0},)),
            ("GoTo", ("previous",)),
        ],
    ),
    (
        "media_seek",
        (3723.5,),
        [
            (
                "Seek",
                (
                    {
                        "time": {
                            "hours": 1,
                            "minutes": 2,
                            "seconds": 3,
                            "milliseconds": 500,
                        }
                    },
                ),
            )
        ],
    ),
]

ACTIVE_PLAYERS = [
    pytest.param([{"playerid": 0, "type": "audio"}], id="one_player"),
    pytest.param(
        [{"playerid": 2, "type": "video"}, {"playerid": 0, "type": "audio"}],
        id="two_players",
    ),
]


def sent_to(player_id: int, sent: List[Call]) -> List[Call]:
    return [("GetActivePlayers", ())] + [
        (name, (player_id,) + args) for name, args in sent
    ]


@pytest.mark.parametrize("players", ACTIVE_PLAYERS)
@pytest.mark.parametrize(
    ("method", "arguments", "sent"),
    [pytest.param(*command, id=command[0]) for command in PLAYER_COMMANDS],
)
def test_command_is_sent_to_the_first_player(
    players: List[Dict[str, Any]],
    method: str,
    arguments: Tuple[Any, ...],
    sent: List[Call],
) -> None:
    kodi, calls = recording_kodi(players)
    expected = sent_to(players[0]["playerid"], sent)

    assert asyncio.run(getattr(kodi, method)(*arguments)) is True
    assert calls == expected
    # Kodi gets JSON, where true and 1 differ.
    assert json.dumps(calls, sort_keys=True) == json.dumps(expected, sort_keys=True)


@pytest.mark.parametrize(
    ("method", "arguments"),
    [pytest.param(*command[:2], id=command[0]) for command in PLAYER_COMMANDS],
)
def test_no_command_without_active_player(
    method: str, arguments: Tuple[Any, ...]
) -> None:
    kodi, calls = recording_kodi([])

    assert asyncio.run(getattr(kodi, method)(*arguments)) is False
    assert calls == [("GetActivePlayers", ())]


@pytest.mark.parametrize(
    ("method", "arguments", "sent", "fail_at"),
    [
        pytest.param(*command, fail_at, id=f"{command[0]}_{name}")
        for command in PLAYER_COMMANDS
        for fail_at, (name, _) in enumerate(sent_to(2, command[2]))
    ],
)
def test_request_error_is_raised(
    method: str, arguments: Tuple[Any, ...], sent: List[Call], fail_at: int
) -> None:
    kodi, calls = recording_kodi([{"playerid": 2, "type": "video"}], fail_at)

    with pytest.raises(KodiFailure):
        asyncio.run(getattr(kodi, method)(*arguments))

    assert calls == sent_to(2, sent)[: fail_at + 1]


@pytest.mark.parametrize(
    "player",
    [
        pytest.param({"playerid": 1, "type": "video"}, id="live_video"),
        pytest.param({"playerid": 2, "type": "picture"}, id="slideshow"),
    ],
)
def test_previous_track_does_not_seek_when_kodi_cannot(
    player: Dict[str, Any],
) -> None:
    kodi, calls = recording_kodi([player], canseek=False)

    assert asyncio.run(kodi.previous_track()) is True
    assert calls == sent_to(
        player["playerid"],
        [("GetProperties", (["canseek"],)), ("GoTo", ("previous",))],
    )
