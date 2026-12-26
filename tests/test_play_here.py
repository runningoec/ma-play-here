"""Tests of what happens when play is pressed while another player holds the only stream."""

import asyncio
from typing import Any

import pytest
from music_assistant_models.auth import User, UserRole
from music_assistant_models.enums import QueueOption
from music_assistant_models.errors import MusicAssistantError, ProviderStreamHeldError, QueueEmpty

from music_assistant.controllers.webserver.helpers.auth_middleware import (
    set_impersonated_user,
    user_auth_context,
)
from tests.conftest import House, add_plugin, settle, until

OWNER = User(user_id="owner", username="owner", role=UserRole.ADMIN)
DASHBOARD = User(user_id="dashboard", username="dashboard", role=UserRole.SERVICE)


async def test_refused_without_plugin(house_without_plugin: House) -> None:
    """The server by itself refuses, or these tests would prove nothing."""
    house = house_without_plugin
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    with pytest.raises(ProviderStreamHeldError):
        await house.play(house.phone, "two")
    assert house.playing(house.kitchen) == "Track one"
    assert house.playing(house.phone) is None


async def test_chosen_track_plays_here(house: House) -> None:
    """A track picked on the phone stops the kitchen and plays on the phone."""
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    await settle(house.play(house.phone, "two"))
    await until(lambda: house.playing(house.phone) == "Track two")
    assert house.playing(house.kitchen) is None
    assert house.names(house.phone) == ["Track two"]
    # the kitchen keeps its queue, to go on later
    assert house.names(house.kitchen) == ["Track one"]


async def test_chosen_track_of_playlist(house: House) -> None:
    """A track picked in a playlist plays here, with the rest of the playlist after it."""
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    await settle(
        house.play(house.phone, "all", option=QueueOption.REPLACE, start_item=house.uri("three"))
    )
    await until(lambda: house.playing(house.phone) == "Track three")
    assert house.playing(house.kitchen) is None
    assert house.names(house.phone)[-2:] == ["Track three", "Track four"]


async def test_several_tracks_are_added_once(house: House) -> None:
    """A refusal after the queue was loaded does not add the tracks a second time."""
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    # a shuffled batch is only refused when its first track starts
    await settle(
        house.command(
            "player_queues/play_media",
            queue_id=house.phone,
            media=[house.uri("two"), house.uri("three")],
            option=QueueOption.PLAY,
            shuffle=True,
        )
    )
    await until(lambda: house.playing(house.phone) is not None)
    assert house.playing(house.kitchen) is None
    assert sorted(house.names(house.phone)) == ["Track three", "Track two"]


@pytest.mark.parametrize(
    ("command", "player_arg"),
    [
        ("players/cmd/play", "player_id"),
        ("players/cmd/play_pause", "player_id"),
        ("player_queues/play", "queue_id"),
        ("player_queues/play_pause", "queue_id"),
        ("player_queues/resume", "queue_id"),
    ],
)
async def test_press_play_moves_the_music(house: House, command: str, player_arg: str) -> None:
    """Just pressing play moves the music here, with its queue and its position."""
    await _phone_with_old_queue(house)
    await house.command("player_queues/seek", queue_id=house.kitchen, position=40)
    await until(lambda: house.playing(house.kitchen) == "Track one")
    await settle(house.command(command, **{player_arg: house.phone}))
    await until(lambda: house.playing(house.phone) == "Track one")
    assert house.playing(house.kitchen) is None
    assert house.names(house.phone) == ["Track one", "Track two", "Track three", "Track four"]
    queue = house.mass.player_queues.get(house.phone)
    assert queue is not None
    assert 38 <= queue.elapsed_time <= 50


async def test_button_of_the_player_itself(house: House) -> None:
    """The play button of the player, such as on a lock screen, moves the music as well."""
    await _phone_with_old_queue(house)
    await settle(house.mass.players.cmd_play(house.phone))
    await until(lambda: house.playing(house.phone) == "Track one")
    assert house.playing(house.kitchen) is None


async def test_press_play_keeps_own_queue(house_without_plugin: House) -> None:
    """With the setting off, pressing play goes on with the queue of the player itself."""
    house = house_without_plugin
    instance_id = await add_plugin(house)
    await _save(house, instance_id, {"move_music": False})
    await _phone_with_old_queue(house)
    await settle(house.command("players/cmd/play", player_id=house.phone))
    await until(lambda: house.playing(house.phone) == "Track four")
    assert house.playing(house.kitchen) is None
    assert len(house.names(house.kitchen)) == 4


async def test_protected_phone(house_without_plugin: House) -> None:
    """A dashboard can not take the music from a protected phone; its owner can."""
    house = house_without_plugin
    instance_id = await add_plugin(house)
    await _save(house, instance_id, {"protected_players": [house.phone]})
    with user_auth_context(OWNER):
        await house.play(house.phone, "all")
    await until(lambda: house.playing(house.phone) == "Track one")

    # a dashboard, a button of a player, and a dashboard that says who is signed in to it
    for user, acting_for in ((DASHBOARD, None), (None, None), (DASHBOARD, OWNER)):
        with user_auth_context(user):
            set_impersonated_user(acting_for)
            with pytest.raises(QueueEmpty):
                await house.command("players/cmd/play", player_id=house.kitchen)
            with pytest.raises(ProviderStreamHeldError):
                await house.play(house.kitchen, "two")
        assert house.playing(house.phone) == "Track one"
        assert house.playing(house.kitchen) is None
    # the refused play is in the queue of the kitchen, or not; it is not what this is about
    await house.command("player_queues/clear", queue_id=house.kitchen)

    with user_auth_context(OWNER):
        await settle(house.command("players/cmd/play", player_id=house.kitchen))
    await until(lambda: house.playing(house.kitchen) == "Track one")
    assert house.playing(house.phone) is None


async def test_protected_phone_takes(house_without_plugin: House) -> None:
    """A protected phone still takes the music from the other players."""
    house = house_without_plugin
    instance_id = await add_plugin(house)
    await _save(house, instance_id, {"protected_players": [house.phone]})
    with user_auth_context(DASHBOARD):
        await house.play(house.kitchen, "all")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    # also with the button of the phone itself
    await settle(house.mass.players.cmd_play(house.phone))
    await until(lambda: house.playing(house.phone) == "Track one")
    assert house.playing(house.kitchen) is None


async def test_player_of_somebody_else(house: House) -> None:
    """A user takes no music from a player they have no access to."""
    await house.play(house.phone, "all")
    await until(lambda: house.playing(house.phone) == "Track one")
    child = User(
        user_id="child", username="child", role=UserRole.USER, player_filter=[house.kitchen]
    )
    with user_auth_context(child):
        with pytest.raises(QueueEmpty):
            await house.command("players/cmd/play", player_id=house.kitchen)
        with pytest.raises(MusicAssistantError):
            await house.play(house.kitchen, "two")
    assert house.playing(house.phone) == "Track one"
    assert house.playing(house.kitchen) is None


async def test_both_ways(house: House) -> None:
    """The music can go back and forth."""
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    for player, other, item in (
        (house.phone, house.kitchen, "two"),
        (house.kitchen, house.phone, "three"),
        (house.phone, house.kitchen, "four"),
    ):
        await settle(house.play(player, item))
        await until(lambda player=player, item=item: house.playing(player) == f"Track {item}")  # type: ignore[misc]
        assert house.playing(other) is None


async def test_press_play_moves_back(house: House) -> None:
    """After the music moved away, pressing play on the first player brings it back."""
    await house.play(house.kitchen, "all")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    for player, other in (
        (house.phone, house.kitchen),
        (house.kitchen, house.phone),
        (house.phone, house.kitchen),
    ):
        await settle(house.command("players/cmd/play", player_id=player))
        await until(lambda player=player: house.playing(player) == "Track one")  # type: ignore[misc]
        assert house.playing(other) is None
        assert len(house.names(player)) == 4


async def test_empty_queue_with_nothing_playing(house: House) -> None:
    """Pressing play with nothing to play anywhere says so, as before."""
    with pytest.raises(QueueEmpty):
        await house.command("players/cmd/play", player_id=house.phone)


async def test_pressed_twice(house: House) -> None:
    """A second press right after the first one gives no error and changes nothing."""
    await _phone_with_old_queue(house)
    await settle(
        asyncio.gather(
            house.command("players/cmd/play", player_id=house.phone),
            house.command("players/cmd/play", player_id=house.phone),
        )
    )
    await until(lambda: house.playing(house.phone) == "Track one")
    assert house.playing(house.kitchen) is None
    assert len(house.names(house.phone)) == 4


async def test_tapped_twice(house: House) -> None:
    """A track that is tapped twice plays, and is in the queue once."""
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    replace = QueueOption.REPLACE
    await settle(
        asyncio.gather(
            house.play(house.phone, "two", option=replace),
            house.play(house.phone, "two", option=replace),
        )
    )
    await until(lambda: house.playing(house.phone) == "Track two")
    assert house.playing(house.kitchen) is None
    assert house.names(house.phone) == ["Track two"]


async def test_group_stays_together(house: House) -> None:
    """Taking the music from a group stops the whole group and leaves it grouped."""
    await _group(house)
    await house.play(house.kitchen, "all")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    await settle(house.command("players/cmd/play", player_id=house.phone))
    await until(lambda: house.playing(house.phone) == "Track one")
    assert house.playing(house.kitchen) is None
    assert _leader(house) == house.kitchen


async def test_play_on_a_member_of_the_group(house: House) -> None:
    """Pressing play on a member of the group that plays takes nothing apart."""
    await _group(house)
    await house.play(house.kitchen, "all")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    await settle(house.command("players/cmd/play", player_id=house.bathroom))
    assert house.playing(house.kitchen) == "Track one"
    assert _leader(house) == house.kitchen


async def test_queue_by_itself_takes_nothing(house: House) -> None:
    """A start that no user asked for is still refused."""
    await _phone_with_old_queue(house)
    with pytest.raises(ProviderStreamHeldError):
        await house.mass.player_queues.play_index(house.phone, 0)
    assert house.playing(house.kitchen) == "Track one"


async def test_other_errors_pass(house: House) -> None:
    """Any other refusal reaches the user as before, and stops nothing."""
    await house.play(house.kitchen, "one")
    await until(lambda: house.playing(house.kitchen) == "Track one")
    with pytest.raises(MusicAssistantError):
        await house.play(house.phone, "missing")
    assert house.playing(house.kitchen) == "Track one"


async def test_removed_plugin_leaves_nothing(house_without_plugin: House) -> None:
    """Without the plugin every command is back the way it was."""
    house = house_without_plugin
    before = dict(house.mass.command_handlers)
    instance_id = await add_plugin(house)
    changed = [
        command
        for command, handler in before.items()
        if house.mass.command_handlers[command] is not handler
    ]
    assert len(changed) == 8
    await house.mass.config.remove_provider_config(instance_id)
    assert all(house.mass.command_handlers[command] is before[command] for command in changed)
    assert "cmd_play" not in vars(house.mass.players)


async def _save(house: House, instance_id: str, values: dict[str, Any]) -> None:
    """Change the settings of the plugin."""
    await house.mass.config.save_provider_config("play_here", values, instance_id)
    await asyncio.sleep(1)
    await until(lambda: house.mass.get_provider(instance_id) is not None)


def _leader(house: House) -> str | None:
    """Return the player the bathroom plays along with."""
    bathroom = house.mass.players.get_player(house.bathroom)
    return bathroom.synced_to if bathroom is not None else None


async def _group(house: House) -> None:
    """Let the bathroom play along with the kitchen."""
    # a player that was just added can not be grouped until the server has seen the others
    async with asyncio.timeout(15):
        while _leader(house) != house.kitchen:
            await house.command(
                "players/cmd/group", player_id=house.bathroom, target_player=house.kitchen
            )
            await asyncio.sleep(0.25)


async def _phone_with_old_queue(house: House) -> None:
    """Leave an old queue on the phone and play the playlist in the kitchen."""
    await house.play(house.phone, "four")
    await until(lambda: house.playing(house.phone) == "Track four")
    await house.command("player_queues/stop", queue_id=house.phone)
    await until(lambda: house.playing(house.phone) is None)
    await house.play(house.kitchen, "all")
    await until(lambda: house.playing(house.kitchen) == "Track one")
