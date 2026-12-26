"""
A started server with three demo players and a music service that allows one stream.

The service is in this folder, so the community catalog and a server that loads this repository
never see it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from music_assistant.helpers.api import run_api_command
from music_assistant.mass import MusicAssistant
from music_assistant.testing import full_mass_context
from tests import DOMAIN, REPOSITORY

if TYPE_CHECKING:
    from music_assistant_models.queue_item import QueueItem

SERVICE = "one_stream_service"


@dataclass
class House:
    """The server under test, with three players and the service."""

    mass: MusicAssistant
    kitchen: str
    phone: str
    bathroom: str
    service: str

    async def command(self, command: str, **args: Any) -> Any:
        """Give a command the way the app does."""
        result = run_api_command(self.mass, self.mass.command_handlers[command], args)
        return await result if asyncio.iscoroutine(result) else result

    async def play(self, player: str, item: str, **args: Any) -> None:
        """Play something of the service on a player."""
        await self.command(
            "player_queues/play_media", queue_id=player, media=self.uri(item), **args
        )

    def uri(self, item: str) -> str:
        """Return the address of a track, or of the playlist with every track."""
        kind = "playlist" if item == "all" else "track"
        return f"{self.service}://{kind}/{item}"

    def playing(self, player: str) -> str | None:
        """Return the name of the track that plays on a player, None when it does not play."""
        queue = self.mass.player_queues.get(player)
        assert queue is not None
        if queue.state != "playing" or queue.current_item is None:
            return None
        return _title(queue.current_item)

    def names(self, player: str) -> list[str]:
        """Return the names of the tracks in the queue of a player."""
        return [_title(item) for item in self.mass.player_queues.items(player)]


@pytest.fixture
async def house_without_plugin(tmp_path: Path) -> AsyncGenerator[House]:
    """Start the server with the players and the service, and without this plugin set up."""
    async with full_mass_context(
        tmp_path, dev_providers_paths=(REPOSITORY, REPOSITORY / "tests")
    ) as mass:
        await mass.config.setup_provider("_demo_player_provider")
        await mass.config.save_provider_config(
            "_demo_player_provider", {"number_of_players": 3}, "_demo_player_provider"
        )
        step = await mass.config.setup_provider(SERVICE)
        assert step.result is not None
        async with asyncio.timeout(20):
            while len(players := _demo_players(mass)) < 3:  # noqa: ASYNC110 - nothing to wait on
                await asyncio.sleep(0.05)
        kitchen, phone, bathroom = players
        yield House(mass, kitchen, phone, bathroom, step.result["instance_id"])


@pytest.fixture
async def house(house_without_plugin: House) -> House:
    """Return the server with this plugin set up."""
    await add_plugin(house_without_plugin)
    return house_without_plugin


async def add_plugin(house: House) -> str:
    """Set this plugin up and return its instance id."""
    step = await house.mass.config.setup_provider(DOMAIN)
    assert step.result is not None
    instance_id = step.result["instance_id"]
    await until(lambda: house.mass.get_provider(instance_id) is not None)
    # loaded_in_mass runs right after the provider is there
    await asyncio.sleep(0.1)
    return str(instance_id)


async def until(condition: Callable[[], bool], timeout: float = 15) -> None:
    """Wait for something to become true."""
    async with asyncio.timeout(timeout):
        while not condition():  # noqa: ASYNC110 - nothing to wait on
            await asyncio.sleep(0.05)


async def settle(awaitable: Awaitable[Any]) -> Any:
    """Wait for a command within the time a user would."""
    return await asyncio.wait_for(awaitable, 20)


def _title(item: QueueItem) -> str:
    """Return the name of a queued track, without its artist."""
    assert item.media_item is not None
    return item.media_item.name


def _demo_players(mass: MusicAssistant) -> list[str]:
    """Return the ids of the demo players."""
    return sorted(
        player.player_id
        for player in mass.players.all_players()
        if (player.name or "").startswith("Demo Player")
    )
