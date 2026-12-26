# Play here

A plugin for [Music Assistant](https://music-assistant.io). Press play on one player, and the music
stops on the other.

Some music services play on one player at a time. Spotify is one: with a single stream per account,
Music Assistant refuses to play on your phone while the kitchen plays, and tells you to stop the
kitchen first. With this plugin it does what the Spotify app does: the kitchen stops, and the music
plays where you pressed play.

| What you do | What happens |
|---|---|
| Pick a song, album or playlist | The other player stops, and your choice plays here. The other player keeps its queue. |
| Just press play | The music of the other player moves here, with its queue, and goes on where it was. |

It works wherever you press play: in the app, on a dashboard, from Home Assistant, or with the
button of the player itself.

## Good to know

- It never plays on two players at once, and does not get around the stream limit of a service.
- It only acts when somebody presses play. A queue that reaches its next track does not stop another
  player.
- It does not change your groups. Taking the music from a group stops the whole group.
- A player you are not allowed to control in Music Assistant is not stopped.
- Moving the music replaces the queue of the player you pressed play on. To go on with that player's
  own queue instead, turn off **Move the music when you just press play** in the settings of the
  plugin.
- Anybody who presses play takes the music over, the same as with one Spotify account. If you take
  your phone along, choose it under **Protected players** in the settings: a dashboard, an automation
  or a button at home then can not take its music. You still can, from the app.
- Music that somebody sends to a player from the Spotify app (Spotify Connect) with an account of
  their own has nothing to do with this: it plays next to yours.

## Install

It is meant for the community catalog of Music Assistant. Once it is listed there: turn on the
community catalog in the Marketplace, then install **Play here**. It works right away; the
settings are optional.

## How it works

When another player holds the stream, Music Assistant refuses the play with an error that names that
player. The plugin answers that error: it stops that player, or moves its queue with Music
Assistant's own transfer, and gives your command again. It sends nothing anywhere and stores nothing.

If a later version of Music Assistant changes in a way this plugin does not know, you are back to the
message that asks you to stop the other player.

## Development

This repository follows the
[community provider template](https://github.com/music-assistant/community-provider-template).
With [uv](https://docs.astral.sh/uv/) and ffmpeg, on macOS or Linux:

```sh
uv sync
uv run pytest
```

The tests start a real server with three demo players and a pretend music service that allows one
stream. No sound is played.

## Licence

Apache-2.0
