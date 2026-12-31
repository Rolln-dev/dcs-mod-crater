# Bomb Craters for DCS World

Bombs leave real 3D craters and clear the trees around them. Works in every mission by itself, nothing to set up in the Mission Editor.

![A 24 m crater](docs/images/crater-24m.jpg)

![Craters after a bomb carpet](docs/images/bomb-carpet.jpg)

![Close-up of a crater in a runway](docs/images/runway-crater-close.jpg)

![Aerial view of a cratered runway](docs/images/runway-craters-aerial.jpg)

## What it does

| Bomb | Crater |
|---|---|
| 500 lb class | 12 m wide |
| 1,000 lb class | 18 m wide |
| 2,000 lb class and up | 24 m wide |
| Smaller bombs (from about 100 lb), napalm | no crater, trees cleared |

- **Trees:** one bomb is enough. On most maps DCS can only remove a whole patch of dense forest, a few hundred metres across. On Marianas it is a circle.
- **Surface:** dirt craters on open ground and roads, broken pavement on airfields.
- **Solid rim:** aircraft that taxi into a crater get damaged or wrecked.
- **Airfields:** craters on airfield pavement disappear after one hour.
- **Multiplayer:** players who join later see the craters too. Crater icons stay off the F10 map.
- **Restarts:** on a server, craters and cleared trees come back when a mission with the same file name starts again. Single player starts clean.
- **Limit:** at most 500 craters by default. After that, each new crater removes the oldest one.
- **No crater:** on water and ships, on the roof of a building that still stands, or where a living unit is in the way. Practice, cluster and nuclear bombs leave nothing.

## Requirements

| | Needs the mod? | Settings and saved craters |
|---|---|---|
| Server or host | Yes | Yes, kept here |
| Every player | Yes, for the crater models | Not used |
| Single player | Yes | Yes, but saving is off by default |

Missions don't have to be changed.

**Players without the mod** can still join, and DCS doesn't warn them. They see the cleared trees, but no craters at all. So tell your players to install it.

## Install

The steps are the same for a server and a player:

1. Download the mod from the [Releases page](https://github.com/Rolln-dev/dcs-mod-crater/releases/latest). It says which file to pick for OvGME, Open Mod Manager or installing by hand.
2. Install it into `Saved Games\DCS`, not into the DCS installation folder. A dedicated server has its own folder in `Saved Games`.
3. Restart DCS or the server.

You should then have:

```
Saved Games\DCS\
  Mods\tech\BombCraters\
  Scripts\Hooks\BombCraters_hook.lua
```

## Settings

Only the server, the host or single player uses these. The first DCS start creates the file: `Saved Games\DCS\Scripts\BombCraters\settings.lua` (a dedicated server: `Saved Games\<server folder>\Scripts\BombCraters\settings.lua`). Restart the mission after editing it.

| Setting | Default | Meaning |
|---|---|---|
| `save_multiplayer` | `true` | Keep craters between runs of a mission when you host or run a server |
| `save_singleplayer` | `false` | The same when you fly alone |
| `max_craters` | `500` | Most craters at once, the oldest go first; `0` = no limit |
| `admins` | `{}` | Player IDs that may use the chat commands |

A sample `settings.lua`, the defaults plus two admins:

```lua
return {
    -- keep craters and cleared trees between runs of a mission
    save_multiplayer = true,    -- when you host or run a server
    save_singleplayer = false,  -- when you fly alone

    max_craters = 500,  -- the oldest craters go when there are more; 0 = no limit

    -- players who may use the chat commands
    admins = {
        "0123456789abcdef0123456789abcdef", -- Viper
        "fedcba9876543210fedcba9876543210", -- Goose
    },
}
```

If your file has no `max_craters` line, 500 applies. You can add the line yourself.

To switch the mod off for one mission, run this in a script at mission start: `BombCraters = { off = true }`

### Saved craters go by mission file name

Each mission has its own save file, named after its `.miz` file and kept next to `settings.lua`. `Red Flag 1.miz` saves to `craters_Red_Flag_1.lua`.

- **Same file name:** the craters come back, also after you edit the mission.
- **New file name:** the mission starts clean. To keep the craters, rename the save file to match while the mission isn't running.
- **Different missions with the same file name** share one save file, even on different maps. Give each mission its own name.

## Chat commands

| Command | What it does |
|---|---|
| `-craters max` | Shows the crater limit |
| `-craters max 300` | Changes the limit now and saves it; `0` = no limit |
| `-craters reset` | Removes all craters and the save file of this mission |

Cleared trees come back at the next mission start: all of them after a reset, and those as old as the removed craters or older when the limit removes some.

**Who may use them:** the host, and every player listed in `admins`. To add a player:

1. The player joins the server and types `-craters max` in chat. The server refuses and answers with their player ID (UCID).
2. On the server, open `Saved Games\<server folder>\Logs\dcs.log` and search for `command refused`. It shows the player's name and the line to copy:

   ```
   command refused, player "Viper" is not an admin. Line for admins in settings.lua: "0123456789abcdef0123456789abcdef", -- Viper
   ```

3. Open `Saved Games\<server folder>\Scripts\BombCraters\settings.lua` on the server and add that line to `admins`, one player per line. The name after `--` is only a note for you:

   ```lua
   admins = {
       "0123456789abcdef0123456789abcdef", -- Viper
       "fedcba9876543210fedcba9876543210", -- Goose
   },
   ```

4. Restart the mission.

`<server folder>` is the server's own folder in `Saved Games`. If you host from your normal game, it is `DCS`.

## Known limits

- Tested with DCS 2.9.34.31370, mostly on Caucasus with AI aircraft on a dedicated server.
- DCS cannot dig into the ground, so a crater is a raised rim around an open floor, with the depth painted in.
- A test client crashed once while joining a server with about 290 craters. The cause is unknown. Five later joins with 500 craters worked.

## Source

| Folder | Contents |
|---|---|
| `mod/` | The mod's Lua files and the packaging scripts |
| `tests/` | Offline tests: `lua tests/test_craters.lua`, `lua tests/test_loader.lua` (Lua 5.1, run from the repo root) |
| `models/` | Blender 5.1 scripts that build the crater models and textures |

The finished models and textures are only in the release downloads. Rebuilding them also needs a shared Blender tool library that isn't part of this repo.

## License

[MIT](LICENSE)
