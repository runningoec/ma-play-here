"""
Play here: press play on one player and the music stops on the other.

A music service that allows one stream per account can play on one player at a time. When another
player holds that stream, Music Assistant refuses a play with ProviderStreamHeldError, which names
the player that holds it. This plugin answers that refusal the way the user would: it stops that
player and plays here. It never plays on two players at once.

A player can be protected, such as a phone somebody takes along: a dashboard or a button at home does
not take its music away.

Only commands that a user gives are answered, never playback the server goes on with by itself, so
a queue that reaches its next track can not take the stream from another player.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from contextvars import ContextVar
from dataclasses import replace
from functools import partial, wraps
from typing import TYPE_CHECKING, Any, cast

from music_assistant_models.auth import UserRole
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType, PlaybackState
from music_assistant_models.errors import (
    InsufficientPermissions,
    ProviderStreamHeldError,
    QueueEmpty,
)

from music_assistant.controllers.webserver.helpers.auth_middleware import (
    get_current_user,
    get_impersonated_user,
)
from music_assistant.helpers.config_entries import PLAYBACK_TARGET_TYPES
from music_assistant.models.music_provider import MusicProvider
from music_assistant.models.plugin import PluginProvider

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

    from music_assistant.helpers.api import APICommandHandler
    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType

type Command = Callable[..., Coroutine[Any, Any, Any]]

CONF_MOVE_MUSIC = "move_music"
CONF_PROTECTED_PLAYERS = "protected_players"

# the commands that just press play, and the argument that names the player
PRESS_PLAY = {
    "players/cmd/play": "player_id",
    "players/cmd/play_pause": "player_id",
    "players/cmd/resume": "player_id",
    "player_queues/play": "queue_id",
    "player_queues/play_pause": "queue_id",
    "player_queues/resume": "queue_id",
}
# the commands that play something the user chose
PLAY_CHOICE = {
    "player_queues/play_media": "queue_id",
    "player_queues/play_index": "queue_id",
}

# where the queues that the running command loaded were about to start: queue id and index
_starts: ContextVar[list[tuple[str, int]] | None] = ContextVar("play_here_starts", default=None)


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize the plugin."""
    return PlayHereProvider(mass, manifest, config, set())


class PlayHereProvider(PluginProvider):
    """Answers a play that is refused because another player holds the stream of the service."""

    async def handle_async_init(self) -> None:
        """Prepare the plugin."""
        # what this plugin put in place of each command, and what was there before
        self._answered: dict[str, tuple[APICommandHandler, APICommandHandler]] = {}
        self._cmd_play: Command | None = None
        # one player is stopped at a time, so a second press finds what the first one did
        self._lock = asyncio.Lock()

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Return the settings of the plugin."""
        players = [
            player
            for player in self.mass.players.all_players()
            if player.type in PLAYBACK_TARGET_TYPES
        ]
        return (
            ConfigEntry(key=CONF_MOVE_MUSIC, type=ConfigEntryType.BOOLEAN, default_value=True),
            ConfigEntry(
                key=CONF_PROTECTED_PLAYERS,
                type=ConfigEntryType.STRING,
                multi_value=True,
                required=False,
                default_value=[],
                options=[
                    ConfigValueOption(player.player_id, title=player.name)
                    for player in sorted(players, key=lambda player: player.name.lower())
                ],
            ),
        )

    async def loaded_in_mass(self) -> None:
        """Start answering refused plays."""
        for command, player_arg in (PRESS_PLAY | PLAY_CHOICE).items():
            if (handler := self.mass.command_handlers.get(command)) is None:
                self.logger.warning("This server has no command %s, which is left out", command)
                continue
            answer = self._press_play if command in PRESS_PLAY else self._play_choice
            answered = replace(
                handler, target=self._answer(cast("Command", handler.target), answer, player_arg)
            )
            self._answered[command] = (handler, answered)
            self.mass.command_handlers[command] = answered
        # the play button of a player itself, such as the one on the lock screen of a phone,
        # does not come in as an API command
        self._cmd_play = self._answer(self.mass.players.cmd_play, self._press_play, "player_id")
        self.mass.players.cmd_play = self._cmd_play  # type: ignore[method-assign]

    async def unload(self, is_removed: bool = False) -> None:  # noqa: FBT001, FBT002 - as in the base class
        """
        Put every command back the way it was.

        :param is_removed: Whether the plugin is removed from the settings.
        """
        for command, (handler, answered) in self._answered.items():
            if self.mass.command_handlers.get(command) is answered:
                self.mass.command_handlers[command] = handler
        self._answered.clear()
        if self._cmd_play is not None and self.mass.players.__dict__.get("cmd_play") is (
            self._cmd_play
        ):
            del self.mass.players.__dict__["cmd_play"]
        self._cmd_play = None

    async def on_queue_start(self, queue_id: str, start_index: int) -> None:
        """
        Remember where a queue starts, to start it there again when that is refused.

        :param queue_id: The queue that is about to start playing.
        :param start_index: The queue index playback starts at.
        """
        if (starts := _starts.get()) is not None:
            starts.append((queue_id, start_index))

    def _answer(
        self,
        command: Command,
        answer: Callable[[str, str, Command], Coroutine[Any, Any, Any]],
        player_arg: str,
    ) -> Command:
        """
        Return the command with an answer to a refusal because another player holds the stream.

        :param command: The command.
        :param answer: Called on a refusal, with the id of the queue that holds the stream, the id
            of the player the command is for and the command to give again.
        :param player_arg: The argument of the command that names the player.
        """

        @wraps(command)
        async def answered(*args: Any, **kwargs: Any) -> Any:
            target_id = kwargs[player_arg] if player_arg in kwargs else args[0]
            starts: list[tuple[str, int]] = []
            token = _starts.set(starts)
            try:
                return await command(*args, **kwargs)
            except QueueEmpty as err:
                # play was pressed on a player that has nothing of its own to play, such as one
                # whose music was moved away: it is meant for what plays elsewhere
                holder_id = self._playing_elsewhere(target_id)
                if answer != self._press_play or holder_id is None or not self._moves_music:
                    raise
                try:
                    return await answer(holder_id, target_id, partial(command, *args, **kwargs))
                except InsufficientPermissions:
                    # it plays on a player this user may not control, which stays out of sight
                    raise err from None
            except ProviderStreamHeldError as err:
                holder_id = (err.data or {}).get("queue_id")
                if (
                    holder_id is None
                    or self.mass.player_queues.get(holder_id) is None
                    or not self._may_take_from(holder_id)
                ):
                    raise
                again: Command = partial(command, *args, **kwargs)
                if starts:
                    # the choice is in the queue already and only its start was refused: giving
                    # the command again would add it twice
                    again = partial(self.mass.player_queues.play_index, *starts[-1])
                return await answer(holder_id, target_id, again)
            finally:
                _starts.reset(token)

        return answered

    async def _press_play(self, holder_id: str, target_id: str, again: Command) -> Any:
        """
        Move the music of the other player here, or stop it and go on with the queue of this one.

        :param holder_id: The queue that holds the stream.
        :param target_id: The player play was pressed on.
        :param again: Gives the refused command again.
        """
        if not self._moves_music:
            return await self._play_choice(holder_id, target_id, again)
        async with self._lock:
            if self._is_busy(holder_id):
                queue_id = self._queue_id(target_id)
                self.logger.info("Moving the music of %s to %s", holder_id, queue_id)
                await self.mass.player_queues.transfer_queue(holder_id, queue_id, auto_play=True)
                return None
        # another press moved or stopped it meanwhile
        return await again()

    async def _play_choice(self, holder_id: str, target_id: str, again: Command) -> Any:
        """
        Stop the other player and play the choice here.

        :param holder_id: The queue that holds the stream.
        :param target_id: The player the choice is played on.
        :param again: Gives the refused command again.
        """
        async with self._lock:
            if self._is_busy(holder_id):
                self.logger.info("Stopping %s to play on %s", holder_id, target_id)
                await self.mass.player_queues.stop(holder_id)
        return await again()

    @property
    def _moves_music(self) -> bool:
        """Return whether just pressing play moves the music of the other player."""
        return bool(self.get_config_value(CONF_MOVE_MUSIC, default=True))

    def _playing_elsewhere(self, target_id: str) -> str | None:
        """
        Return the queue that plays from a service with one stream, if there is just one.

        :param target_id: The player to leave out.
        """
        own_id = self._queue_id(target_id)
        found = [
            queue.queue_id
            for queue in self.mass.player_queues
            if queue.queue_id != own_id
            and queue.state == PlaybackState.PLAYING
            and queue.current_item is not None
            and queue.current_item.streamdetails is not None
            and self._has_one_stream(queue.current_item.streamdetails.provider)
            and self._may_take_from(queue.queue_id)
        ]
        return found[0] if len(found) == 1 else None

    def _has_one_stream(self, provider_instance: str) -> bool:
        """Return whether a music service allows one stream at a time."""
        provider = self.mass.get_provider(provider_instance)
        return isinstance(provider, MusicProvider) and provider.max_concurrent_streams == 1

    def _may_take_from(self, holder_id: str) -> bool:
        """
        Return whether the running command may take the music from a queue.

        A protected player only gives it to somebody who is signed in to Music Assistant, not to a
        button on a wall, a dashboard or an automation: those can not tell who pressed play.

        :param holder_id: The id of the queue that plays the music, or of its player.
        """
        protected = cast("list[str]", self.get_config_value(CONF_PROTECTED_PLAYERS, default=None))
        # a queue can have another id than its player, and either finds it
        holder = self.mass.player_queues.get(holder_id)
        if not any(
            self.mass.player_queues.get(player_id) is holder for player_id in protected or ()
        ):
            return True
        user = get_current_user()
        return (
            user is not None and user.role != UserRole.SERVICE and get_impersonated_user() is None
        )

    def _is_busy(self, queue_id: str) -> bool:
        """Return whether a queue plays or is paused."""
        queue = self.mass.player_queues.get(queue_id)
        return queue is not None and queue.state != PlaybackState.IDLE

    def _queue_id(self, player_id: str) -> str:
        """Return the id of the queue that plays on a player, its group's if it is in one."""
        queue = self.mass.player_queues.get_active_queue(player_id)
        return queue.queue_id if queue is not None else player_id
