# Bomb Craters for DCS World

Bombs leave real 3D craters and clear the trees around them. Works in every mission by itself, nothing to set up in the Mission Editor.

![A 24 m crater](docs/images/crater-24m.jpg)

![Craters after a bomb carpet](docs/images/bomb-carpet.jpg)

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
- **Restarts:** on a server, craters and cleared trees come back when the same mission starts again. Single player starts clean.
- **No crater:** on water and ships, on the roof of a building that still stands, or where a living unit is in the way. Practice, cluster and nuclear bombs leave nothing.

## Install

Get it from the [Releases page](https://github.com/Rolln-dev/dcs-mod-crater/releases/latest). It says which file to pick for OvGME, Open Mod Manager or installing by hand.

It goes into `Saved Games\DCS`, not into the DCS installation folder. **In multiplayer the server and every player need it.**

## Settings

`Saved Games\DCS\Config\BombCraters.lua` is made at the first mission start:

| Setting | Default | Meaning |
|---|---|---|
| `save` | `true` | A server keeps craters between runs of a mission |
| `save_solo` | `false` | Keep craters in single player too |
| `admins` | `{}` | Player IDs (UCID) that may write `-craters reset` in chat |

To switch the mod off for one mission, run this in a script at mission start: `BombCraters = { off = true }`

## Known limits

- Tested with DCS 2.9.34.31370, mostly on Caucasus with AI aircraft on a dedicated server.
- DCS cannot dig into the ground, so a crater is a raised rim around an open floor, with the depth painted in.
- A test client crashed once while joining a server with about 290 craters. It didn't happen again, and the cause is unknown.

## Source

| Folder | Contents |
|---|---|
| `mod/` | The mod's Lua files and the packaging scripts |
| `tests/` | Offline tests: `lua tests/test_craters.lua`, `lua tests/test_loader.lua` (Lua 5.1, run from the repo root) |
| `models/` | Blender 5.1 scripts that build the crater models and textures |

The finished models and textures are only in the release downloads. Rebuilding them also needs a shared Blender tool library that isn't part of this repo.

## License

[MIT](LICENSE)
