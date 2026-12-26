"""A music service for the tests: one stream per account, handed over at the pace it plays."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from music_assistant_models.enums import ContentType, MediaType, StreamType
from music_assistant_models.errors import MediaNotFoundError
from music_assistant_models.media_items import (
    Artist,
    AudioFormat,
    Playlist,
    ProviderMapping,
    Track,
    UniqueList,
)
from music_assistant_models.streamdetails import StreamDetails

from music_assistant.models.music_provider import MusicProvider

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType

RATE = 44100
DURATION = 120
TRACKS = ("one", "two", "three", "four")


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize the service."""
    return OneStreamService(mass, manifest, config, set())


class OneStreamService(MusicProvider):
    """A music service with four silent tracks and one stream."""

    @property
    def is_streaming_provider(self) -> bool:
        """Return True, as for any online service."""
        return True

    @property
    def max_concurrent_streams(self) -> int | None:
        """Return the one stream the account has."""
        return 1

    async def get_track(self, prov_track_id: str) -> Track:
        """Return a track."""
        if prov_track_id not in TRACKS:
            raise MediaNotFoundError(prov_track_id)
        return self.track(prov_track_id)

    async def get_playlist(self, prov_playlist_id: str) -> Playlist:
        """Return the playlist that holds every track."""
        return Playlist(
            item_id=prov_playlist_id,
            provider=self.instance_id,
            name="All",
            provider_mappings={self._mapping(prov_playlist_id)},
        )

    async def get_playlist_tracks(self, prov_playlist_id: str, page: int = 0) -> list[Track]:
        """Return every track."""
        if page:
            return []
        tracks = [self.track(track_id) for track_id in TRACKS]
        for position, track in enumerate(tracks, 1):
            track.position = position
        return tracks

    async def get_stream_details(self, item_id: str, media_type: MediaType) -> StreamDetails:
        """Return how the audio of a track comes."""
        return StreamDetails(
            provider=self.instance_id,
            item_id=item_id,
            audio_format=AudioFormat(
                content_type=ContentType.PCM_S16LE, sample_rate=RATE, bit_depth=16, channels=2
            ),
            media_type=MediaType.TRACK,
            stream_type=StreamType.CUSTOM,
            duration=DURATION,
            allow_seek=True,
            can_seek=True,
            is_realtime=True,
        )

    async def get_audio_stream(
        self, streamdetails: StreamDetails, seek_position: int = 0
    ) -> AsyncGenerator[bytes]:
        """Yield silence: a few seconds ahead, then at the pace it plays."""
        for second in range(seek_position, DURATION):
            yield bytes(RATE * 4)
            if second > seek_position + 5:
                await asyncio.sleep(1)

    def track(self, track_id: str) -> Track:
        """Return a track of this service."""
        return Track(
            item_id=track_id,
            provider=self.instance_id,
            name=f"Track {track_id}",
            duration=DURATION,
            artists=UniqueList(
                [
                    Artist(
                        item_id="artist",
                        provider=self.instance_id,
                        name="Artist",
                        provider_mappings={self._mapping("artist")},
                    )
                ]
            ),
            provider_mappings={self._mapping(track_id)},
        )

    def _mapping(self, item_id: str) -> ProviderMapping:
        """Return where an item lives on this service."""
        return ProviderMapping(
            item_id=item_id, provider_domain=self.domain, provider_instance=self.instance_id
        )
