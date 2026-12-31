# Crater models: brief

Six models in the end: rim width 6, 9 and 12 m, each in a dirt and a pavement look. **Now: only dirt, 12 m** (2,000 lb).
The other two dirt sizes come from the same script with other numbers, so keep every size in one table, not in the code.

DCS cannot dig the ground. The crater is a solid model on top of it: a raised rim around an open, slightly raised floor.
Depth has to come from the rim, the inner slope and the paint.

## What the references show (`references/`, look only, never copy pixels)

| Picture | Use it for |
|---|---|
| `keever-15062.jpg` (1965, people on the far rim) | **The main shape reference.** Rim is a heap of crumbly earth, not a ring: lumpy at every scale, knuckle to football-sized clods, a jagged near edge with upright broken lumps, slumped inner slope with run-down dirt, a few sticks and roots |
| `commons-mai-loc-1.jpg`, `-2.jpg` (colour) | Broken inner bank: steep, torn, with horizontal shelves and lumps falling out of it. Orange soil, but ours is a neutral brown |
| `commons-pelham-1969.jpg` | How the edge fades into the surroundings: patches and tongues of dirt, no clear line |
| `commons-dak-to-1967.jpg`, `keever-16364.jpg`, `keever-16415.jpg` | From the air: a pale, ragged splash with fingers, clearly not a circle |
| `../../prototype/rough-crater/renders/01-low-2m-20m.png` | What to get away from: smooth, even, like a pie crust |

## Dimensions, 12 m dirt

Fixed by the user or proven in DCS with the rough model; keep them:

| Item | Value |
|---|---|
| Outer width of the solid rim at ground level | 12.0 m at the widest, nowhere under 10.6 m |
| Rim crest | about 9.5 m across, mean height 0.80 m above ground |
| Floor | 0.50 m above ground at its lowest (hides nearly all tall grass; user chose it from DCS pictures on 2026-12-30, was 0.15 m), nearly flat only within 1.5 m of the centre. Nothing around it dips lower |
| Skirt | the outside continues down to 0.5 m below ground all the way round (hides gaps on slopes) |
| Origin | centre, ground level Z = 0 |

Chosen by Claude for a natural look:

| Item | Value |
|---|---|
| Crest height | varies 0.55 to 1.05 m: a few low saddles and high heaps, unevenly spread |
| Crest line | wanders 4.4 to 5.1 m from the centre |
| Toe (where the rim meets the ground) | wanders by at least 0.5 m, with tongues and bays, no repeating wave |
| Inner slope | long and hollow like a bowl, about 0.58 m above ground at 3.4 m from the centre, with slumps and one or two torn shelves |
| Loose clods | 80 to 140 separate pieces, 0.08 to 0.35 m wide, at most three up to 0.45 m, flat rather than tall, half sunk, in loose groups, thinning out to 8.5 m from the centre. Anything bigger is a lump of the rim itself |
| Sticks and roots | 4 to 8 thin ones, part buried |

Loose clods and sticks are only to look at: they never get collision.

## Two versions of the mesh

- **Sculpt:** very detailed (up to about 2 million triangles), made by the script, never shipped. It carries the crumbly
  surface: heaps, slumps, clods and crumbs from 0.5 m down to about 2 cm.
- **Game mesh:** LOD0 within the budget below, made from the sculpt so that its outline is the sculpt's outline. The fine
  relief is baked from the sculpt into a normal map and a shadow (AO) map.

## Budgets

| | Until | Triangles |
|---|---|---|
| LOD0, everything but the thrown-dirt sheet | 60 m | 6,500 (rim at least 4,200) |
| Thrown-dirt sheet, LOD0 and LOD1 only | 250 m | 150 |
| LOD1 | 250 m | 1,500 |
| LOD2 | 1,000 m | 300 |
| LOD3 | 5,000 m | 60 |

One 2048 px texture set (colour, normal, roughness), one material, plus one see-through material for the thrown dirt
(1024 px, colour with alpha). Hundreds of craters stand in view at once, so fewer is better when it looks the same.

## Colour

Neutral brown earth, Vietnam pictures for the pattern, not for the orange. It must sit next to the stock crater without a
colour jump, because DCS draws its own flat crater under ours: a dark centre 7.7 m wide and thrown dirt in streaks out to 18 m.

Measured by Claude in DCS pictures (noon, Caucasus, June). DCS shows a texture about 2.3 / 2.2 / 1.6 times brighter in
linear red / green / blue than it is; that comes from one picture of the rough model, so treat it as an estimate and keep
all colours in one table at the top of the paint script. We correct them after the first look in DCS.

| Zone | Should look like in DCS (sRGB) | Texture average (sRGB) | Measured in DCS 2026-12-30, noon (sRGB) |
|---|---|---|---|
| Crest and top of the heaps: dry, pale crumbs | 165, 148, 118 | 106, 95, 76 | 171, 154, 137 |
| Outer slope and thrown dirt (stock streaks: 132-145, 119-130, 93-103) | 140, 125, 98 | 86, 77, 61 | 157, 139, 121; stock streaks on pavement 125, 107, 92 |
| Inner slope, falling from crest to floor | between | between | 147, 129, 110 |
| Floor: damp, darkest within 2.5 m of the centre (stock centre: 78, 71, 56) | 95, 83, 64 | 53, 47, 37 | 107, 94, 79; stock centre on pavement 93, 79, 68 |
| Clods | like the dirt they lie on, up to 15% lighter or darker each; some with a darker damp side | | |
| Sticks | grey-brown, darker than the crest | | |

Measured with the first textures (crest 114,103,93; outer 98,87,79; floor 64,57,50) as whole rings around the centre, grass pixels left out, in
`a4_top_40m` and `c_s5_above`. DCS shows them 2.4 to 3.4 times brighter in linear light, blue least. The texture column is the mean of the two
pictures' corrections: a browner, slightly darker dirt.

Earth is matt: roughness 0.85 to 1.0, damp floor down to 0.7, no metal.

## Thrown dirt

A separate object, so it can be left out: DCS already draws streaks under a fresh crater, but not under craters put back
after a restart. A thin sheet from just inside the toe out to about 8.5 m, lying 0.06 m above ground at the toe and 0.03 m at the
outer edge (both in the size table). Alpha: dense at the toe, then ragged fingers of different length and width, patches and
single crumbs, nothing left before the sheet's own edge. No visible line where rim and sheet meet.

## Later steps, not now

- Collision: 12 to 24 convex pieces under the crest, 320 triangles at most, nothing within 3 m of the centre.
