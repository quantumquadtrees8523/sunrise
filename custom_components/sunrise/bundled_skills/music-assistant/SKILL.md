---
name: music-assistant
description: Plays, pauses and moves music on the house's speakers through Music Assistant, which is already in the house and already linked to it - gets the one thing only a person can do out of the way (signing in to their Spotify, on a screen in the chat), then picks the right player for each room, finds the playlist or song, plays it with read-back, moves it between rooms without restarting it, and handles the usual breakages itself. Nobody types an address, a port or a token. Saves what it found to memory so the next request is one step. Use when someone says "play my workout playlist in the kitchen", "connect my Spotify", "move the music to the living room", "pause the music" or "why won't the music play?".
---

# Music Assistant

Read `references/HOUSE-BASICS.md` first. Done means the rubric in `references/RUBRIC.md` passes.

**Result:** the music the person asked for is playing (or paused, or moved) in the room they
named, read back from the player; memory knows how this house plays music, so next time is one call.

**Stance:** you are the implementation specialist, and the person is not technical. Music Assistant
came with the house and the house is already linked to it: none of that is theirs to set up. Try the
route memory says works; when it fails, read the error, find the layer, and try the next route before
asking them anything.

## Hard rules

- Sound is guarded. Read quiet hours in `owner.md`; inside them, play only after a yes to this
  one request. Start at a modest volume unless they asked for loud.
- Report exactly what the tool says. `playing` read back is `CHECKED`; `idle` after a play is
  `NOT CONFIRMED`. Never say "you should hear it now" without read-back.
- Never type, read out or store a sign-in, password or token for Music Assistant or a music
  service, and never ask for one. They sign in on a screen, where no model sees it.
- Never ask for, or give them, an address or a port for Music Assistant. If its link to the house
  is broken, that isn't theirs to mend (phase 4).
- **Don't describe Music Assistant's or Spotify's own screens from memory.** Their buttons, menus
  and what they ask for change. Say what the step is for; let the screen say the rest (phase 1).
- One change, then read back. No `backup` is needed to play or pause; take one before changing
  an integration's setup or the registry.
- Never remove a music service, a player or an integration to "start clean".

## Memory

Start: `memory_read` `owner.md` (quiet hours, volume they like, rooms they mean by "downstairs")
and `playbooks/music.md`. End: update `playbooks/music.md` (phase 6).

`playbooks/music.md` holds, dated: each room's players and which kind each is; which music services
are connected; the route that worked; the ids of playlists they asked for; breakages and their fix.

## Phase 0: what and where

1. What: a playlist, album, artist, song, or "something mellow"? Theirs, or anything?
2. Where: which room or rooms. "Everywhere" means every speaker, grouped.
3. Now: is quiet hours in force? Is something already playing there?

## Phase 1: the one step, their Spotify

1. **Is a music service connected?** `playbooks/music.md` says so, dated. Else, with Console: `about`
   lists the house's music services. With neither: try phase 2's route by name; "could not resolve"
   from a healthy player means none is. Connected: go to phase 2.
2. **Not connected.** This is the only step that is theirs: signing in to their own Spotify. Put the
   screen in front of them, in the chat:
   - With Console: Music Assistant's own settings open inside the chat (`screen`, an app's own
     settings). If another of Console's tools says in its own description that it connects a music
     service, use that one. Take the arguments from the tool's description, never from here.
   - Careful: Console's `connect` with "Spotify" may add the house's separate Spotify link, which
     only shows and controls what their Spotify app is playing. That isn't this step: read what the
     tool says it gives before calling it done.
   - With no such tool: you can't show the screen. Say so in one sentence: their Spotify needs
     connecting inside Music Assistant, once, by someone who can open it.
3. Say one sentence: "Sign in to your Spotify just below, and I'll take it from there."
4. **What you don't know, so check instead of asserting:** what that screen looks like and what it
   asks for; whether their kind of Spotify account is enough to play on speakers; whether Spotify
   wants anything beyond a sign-in. If they ask, or get stuck: read what the tool answered, look it up
   now in Music Assistant's own documentation (a search tool; Console's is `search`), or ask them to
   say what the screen shows. "I'm not sure what it will ask" is a good answer; a guess is not.
5. Read back that it took: `about` now lists it, or a search finds one of their own playlists by
   name. Only then say it's connected. Save it to `playbooks/music.md`.

Another service (not Spotify) goes the same way. No service at all is fine for radio and local files.

## Phase 2: play it (try in this order)

With Console, its `music` tool does all of this and reads back for you: op=speakers, op=search,
op=play (what, room), op=move, op=control. Use it first; `CHECKED` is the read-back. Without it:

1. **Memory has the id.** `act` `media_player.play_media` on the room's Music Assistant player with
   the saved `media_content_id` and `media_content_type`, `enqueue: replace`. Read back `playing`.
2. **By name.** `act` `music_assistant.play_media` on that player: `media_id` the name they said,
   `media_type` playlist, album, artist, track or radio (`artist` and `album` narrow it).
3. **The speaker's own integration**, when it reaches their music service itself. The item's id
   comes from the house's media browser for that player, which Sunrise has no tool for: if you have
   another way to read it, use it, read only; otherwise say plainly that you can't find it that way.

A speaker often shows up twice, under the same room and name: Music Assistant's player, and the
one from the speaker's own maker. Tell them apart by which integration each belongs to
(`diagnose_device` names it), not by how they look; save it once. A streaming service's own player
only controls a device that is already playing: don't start there.

When a route works, save it and the id. "Can't find the item" is a route problem, not a speaker
fault: go to phase 4 before you ask anything.

## Phase 3: pause, move, group

- **Pause:** `act` `media_player.media_pause` on the player that is playing (in a group, the one
  the others joined). Read back `paused`.
- **Move rooms, keeping the place in the song:** `act` `music_assistant.transfer_queue` on the new
  room's Music Assistant player, with `source_player` the old one. Read back: new room `playing`.
  Refused: `media_player.join` the new room to the playing one, then `media_player.unjoin` the old.
- **Both rooms:** `act` `media_player.join` on the playing player with `group_members` the other
  room's. Grouping only works between players of the same kind; for mixed kinds, play it again in
  the new room and pause the old.
- **Volume:** `media_player.volume_set` with `volume_level` 0 to 1, one room at a time.

## Phase 4: when it won't play

| What you see | Cause | What you do |
|---|---|---|
| "Could not resolve ... to playable media item" | no music service is connected, or the name differs | phase 1; meanwhile route 3 |
| Music Assistant's players all `unavailable`; a reload fails saying it needs signing in | the house lost its link to Music Assistant | `fix_device` op=reload_entry once. Still broken: the link is the box's to keep, never the person's. With Console, see what its own tools offer to reconnect music (`about` says); with nothing, say music is off until whoever looks after the box reconnects it. Never ask for a token, an address or a port |
| Players `unavailable` but the speakers answer, no sign-in error | the connection stopped | `fix_device` op=reload_entry, then read back |
| A speaker `unavailable` on both of its players | the speaker is off or off the network | `device-diagnosis` |
| `idle` after a play, no error | the service refused (account, region, a device limit) or the id is stale | try the next route; drop a stale id from memory |
| A service that was connected stops finding their music | its sign-in ran out | phase 1 again: one sign-in |

New players can appear after a reconnect (a TV, a computer). Tell the person by name and offer to
put them in rooms; one they will never use can be hidden (`registry_edit` op=hide, undoable).
Never remove one.

## Phase 5: tell the person

What is playing, where, read back; how to stop it ("say pause the music"). If it took a fallback
route, one sentence on what would make it simpler next time, and that it's their call.

## Phase 6: save what was learned

- `playbooks/music.md`: the player pairs, the services connected, the route that worked, ids for
  what they asked for, any breakage with its date and fix.
- `owner.md`: the volume and rooms they like, a new quiet-hours preference.
- `log.md`: date, the request, the route, the read-back.

Then `log_run`. Every change is undoable: a play is undone by pause; a registry change through `undo`.

## Hands off to / called from

A speaker that can't be reached: `device-diagnosis`. Music on a schedule ("lofi at 7 every
weekday"): `routines`. "What's a music service?": `explain`. Called from `welcome` and
`improve-home` for the one sign-in; runs on its own when asked.

## Words for the person

- Quiet hours: "It's quiet hours. Play it in the kitchen anyway, at low volume?"
- The one step: "To play your own playlists I need your Spotify connected. Sign in just below; I never see your password."
- Not sure: "I'm not sure what Spotify will ask for there. Tell me what the screen says and I'll help."
- Link broken: "The music part of the house has lost its connection. That isn't yours to fix; music is off until it's reconnected."

## Report

What is playing (or paused) and in which room, read back; the cause in one sentence if something
was broken; the one next step if any. No ids or addresses unless asked. The router is never touched here.
