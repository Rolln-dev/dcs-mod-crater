# Pavement crater: brief

The second look of the crater mod, for runways, taxiways, parking and paved roads. One 12 m model (2,000 lb); 9 m and 6 m become
scaled copies, as with the dirt crater (`..\crater\brief.md`; same rules, tools, LOD distances and export).

**What the user wants to see (2026-12-30): the pavement buckled up around the crater.** Everything else serves that.

DCS cannot dig the ground. The crater is a solid model on top of it, so the depth comes from the raised edge and the paint.

## What the references show (`references/`, look only, never copy pixels)

- The pavement is not a heap. It is **flat plates with straight broken edges**, lifted at the crater and tilted down and away from it.
- Two zones with a **sharp bend** between them: steep plates at the crater (about 25 to 45 degrees), then nearly flat, cracked pavement.
- Cracks run outwards from the crater and across, so the plates are uneven four- and five-sided pieces. Some have slid over their neighbour, one or two
  stand clearly higher, and a few are gone, leaving a notch filled with dirt.
- Behind the plate edge there is only loose earth, falling into the crater. The plate's broken end sticks out of it.

## Measured on real craters (750 lb bombs, same report, page 199)

| | Test 1-1 | Test 1-2 | Test 1-3 |
|---|---|---|---|
| Hole across, at the old surface | 12.7 m | 13.1 m | 9.5 m |
| Edge to edge at the raised lip | 14.6 m | 15.0 m | 10.9 m |
| Lip above the runway | 0.85 m | 0.76 m | 0.80 m |

The nearly flat but still lifted pavement went on for another 3 to 4.5 m past the bend (page 85).

## Dimensions, 12 m pavement (the real shape made to fit our 12 m)

| Item | Value |
|---|---|
| Bend (foot of the steep plates) | 5.6 to 6.4 m from the centre, wandering; 12 m across on average |
| Lip (upper broken edge of the plates) | 4.4 to 5.1 m from the centre |
| Lip height | 0.55 to 1.05 m above ground, mean about 0.80 m; neighbours differ, one or two plates stand up to 1.2 m |
| Steep plates | 11 to 16 round the crater, 1.0 to 3.0 m wide, tilted 20 to 45 degrees, no two alike, no regular star or flower |
| Plate thickness | 0.20 to 0.28 m, visible at the broken inner end and in the cracks |
| Notches | 2 to 4 places where a plate is missing and dirt lies in the gap. The solid edge stays at least 0.45 m high there |
| Split plates | 5 to 8 of the steep plates are broken across into two or three pieces that no longer line up: a step of 0.05 to 0.20 m, a slightly different tilt, or one slid over the other |
| Low plates | 8 to 14 outside the bend, tilted 2 to 8 degrees, inner edge 0.08 to 0.20 m high, outer edge level with the runway (no step). Uneven wedges and splinters, reaching 0.4 to 1.6 m out from the bend (7.6 m from the centre at most), no two neighbours the same depth, no outer edge longer than 1.5 m, not a closed ring |
| Spilled earth | 3 to 5 tongues of earth from the crater lie over the lip and part of a plate, 0.5 to 1.5 m wide; at least 65% of the steep plates' top stays bare |
| Loose broken pieces | 60 to 110, angular, in groups of different sizes at the notches, along the lip and at the foot of the plates, few single ones, 0.08 to 0.6 m, inside and outside, thinning out to 8.5 m. Two to four bigger ones (up to 1.2 m) have slid into the crater |
| Floor | 0.15 m above ground at its lowest (no grass to hide on pavement), dirt, bowl-shaped as in the dirt crater: flat only within 1.0 m of the centre, then rising without a break |
| Below ground | the outside continues down to 0.5 m below ground all the way round |
| Origin | centre, ground level Z = 0 |

Loose pieces and low plates are only to look at: they never get collision.

## Budgets

As the dirt crater: LOD0 6,500 triangles, one 2048 px texture set, one material plus the see-through sheet.

## Colour

One neutral grey for concrete and worn tarmac. Measured by Claude in DCS (noon, Caucasus, June, straight down): runway Kobuleti 175,173,166, runway Senaki
158,155,148, ramp Batumi 171,170,169, roads 170-199, 162-193, 141-176. The texture column is that divided by DCS's brightening (about 2.5 / 2.45 / 2.3 in linear
red / green / blue, from the dirt crater); we correct it after the first look in DCS. Keep all colours in one table at the top of the paint script.

| Zone | Should look like in DCS (sRGB) | Texture average (sRGB) |
|---|---|---|
| Plate tops, bare | 172, 169, 162 | 113, 112, 110 |
| Broken faces of plates and pieces: fresh, paler, rough, stones of 1 to 3 cm in them | 190, 185, 175 | 125, 123, 120 |
| Cracks and gaps | 50, 47, 42 | 30, 29, 27 |
| Earth: crest, slopes, floor | as the dirt crater (`COLOURS` in `..\crater\source\paint.py`) | same table |
| Dust and thrown dirt on plates and sheet | stock streaks on pavement: 125, 107, 92 | 85, 76, 60 where dense, thinning to the plate's colour |

Plate tops are worn, not new: faint darker stains and streaks, hairline cracks, chipped edges. Dust and earth lie thick near the lip and in the cracks and thin out
downhill. No runway markings, no joints in a regular grid (the map has its own, and ours would not line up).

## See-through sheet

As with the dirt crater a separate, thin object on top of the map's own pavement, 0.06 m above ground at the plates and 0.03 m at its outer edge, out to 9.0 m,
1024 px with alpha, no shadow. It carries what makes the pavement around the crater look broken without covering it:

- 6 to 10 open cracks, 1 to 5 cm wide, dark, crooked, running outwards from the gaps between the plates, some with a branch, of very different length
  (0.5 to 2.5 m), and two or three shorter ones across.
- A ragged veil of dust and earth, dense at the plates' foot and in front of the notches, patchy further out, gone before the sheet's edge.
- Small bits of concrete, 1 to 8 cm.

No visible line where the low plates end and the map's pavement begins.

## Later steps, not now

- LODs, collision, export, DCS. On a road (visible width 9 to 11.5 m on Caucasus) the 12 m crater reaches over both edges: look at it in DCS first, decide after that.