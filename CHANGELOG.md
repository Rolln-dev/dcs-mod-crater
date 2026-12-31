# Changelog

## v1.0.0 (2026-12-31)

- New setting `max_craters` (default 500, 0 for no limit): when more craters are dropped than it allows, the oldest go; admins can also set it in chat with `-craters max 300`. The trees of the removed craters and of older clearings come back at the next mission start.
- A player who may not use the chat commands is told their player ID, and the server's `dcs.log` gets their name and the line to add to `admins`.
- A new install gets its settings file at the first DCS start, before any mission, with an example for `admins`.
- The settings `save` and `save_solo` are now called `save_multiplayer` and `save_singleplayer`. The old names still work.
- Fixed: a multiplayer server with `save = false` and `save_solo = true` saved its craters anyway.
- Settings and saved craters are now together in `Scripts\BombCraters` of the DCS Saved Games folder. Existing files move there by themselves.

## v0.3.1 (2026-12-31)

- Craters no longer show as icons on the F10 map. This covers new craters, craters restored after a restart, and players who join later.

## v0.3.0 (2026-12-30)

- Larger craters: 12, 18 and 24 m wide for 500, 1,000 and 2,000 lb bombs.
- Pale thrown earth around the crater, visible from high altitude, with a dark centre.
- One bomb of any size from about 100 lb clears trees.
- Dirt craters on roads; broken pavement only on airfields.
- Craters where buildings are hit, but not on the roof of one that still stands.
