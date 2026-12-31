# 12 m Dirt Crater — Ticket 07 Part A (DCS mod export)

## Final build (all 11 steps exit 0)
`pwsh -File F:\code\3d-asset-pipeline\build.ps1 -Asset F:\code\dcs\claude\dcs-mod-crater\models\crater`
model 80.3 s, check-mesh 2.0, check-crater 5.8, paint 27.4, check-paint 9.0, look 114.7, lods 35.7,
check-rim-lods 2.3, export 22.6, check-export 82.1, look-lods 63.1 → `BUILD RESULT PASS (11 of 11)`.
look-lods was 372 s: render borders keep only kept pixels, 8 adaptive samples + denoise, same 10 pictures.
LuaLS: installed sumneko.lua is 3.19.4 (brief said 3.19.2); `--check` on the package: "no problems found".

## Sticks (Job 1)
Six roots now 2–3 bends of 5–25°, tapered, partly buried, still 240 tris in the same places. Every other
object is unchanged against reviews/approved-look/model.blend: max vertex diff 0.000000 m (rim 2287,
clods 302/187/271/198, thrown_dirt 108). check-crater needed two fixes to keep 6/6 part buried: root
depth now raycasts the rim mesh (a root drawn on the toe step hung its lowest vertex in air), and a
bend that dives below the root is mirrored so the root stays lowest. No new rng draws: nothing else moved.

## Triangles per LOD and collision
LOD_0_60 6360 (rim 4428, clods 1548, sticks 240; thrown_dirt sheet 144 is its own object),
LOD_1_250 1640, LOD_2_1000 289, LOD_3_5000 60. Collision: 16 closed convex pieces collision_01..16,
212 tris of 320, no material; both EDMs carry all 16 shell names (the exporter drops unflagged meshes
silently, so SPECIAL_TYPE=COLLISION_SHELL is set at export). LOD3 shape margin stays thin
(0.221/0.220 vs 0.25); LOD1 keeps 19 of 92 clods by budget, both as before.

## Package: build/mod/BombCraters
entry.lua, Database/db_crater_12.lua (CRATER_DIRT_12, CRATER_DIRT_12_BARE), .luarc.json;
Shapes/crater_dirt_12.edm + _bare.edm: one LOD root, four leaves, set distances 73/327/1333/1000000 →
real switches ~60/250/1000 m, last LOD drawn past 5 km; Textures: 2048 DXT1 Diff, 2048 BC7 RoughMet and
Normal (DirectX green, 12 mips), 1024 DXT5 sheet (11 mips). check-export reads it all back (names vs DDS
files, no absolute paths, formats/mips, shells vs lods.blend) and proves blending by re-exporting all
four dirt/sheet mode combinations: the package equals the opaque-dirt / ALPHA_BLENDING-sheet export byte
for byte and none of the three wrong ones (which are pairwise distinct, so the proof holds).

## check_paint failure proofs — build/broken_test/<name>/check.log, all exit 1
orange-floor: zone_avg_floor (200,120,40) err 136 | black-island-edge: 32775 unpainted texels |
side-light: compass corr 0.398 | sheet-cut-outer: border alpha 1.0 | sheet-outside-toe: first band
alpha 1.000 | clod-dark-30: 92/92 clods >15% off local dirt | rim-black-speck: 197 dark specks |
clod-raised-5cm: 90/92 clods not buried (min -0.034 m) | round2-crumbs: exits 1 but only on
sheet_first_band_coverage (0.286 vs 0.60..0.80): its three crumb checks PASS (ratio 2.51 vs the 2.5
limit), so this snapshot does not exercise the crumb checks. Check unchanged.
check_export_crater seen to fail on wrong texture names (build/broken_test/check-export-failures.txt):
renamed DDS → "Textures holds ... RoughMET.dds"; patched EDM string → "misses texture ..._Normal".

## Not good yet / open questions
- round2-crumbs passes the crumb checks (above); a truly flat crumb snapshot would be needed to prove
  that sensitivity, if the lead wants it.
- Blend mode is proven by control exports, not by parsing the EDM: pyedm has no reader, so byte-equality
  with a known-good export is the only read-back available.
- DCS was never started (Part B): in-game look, collision and the LOD distances are unverified live.
- .blend container bytes still drift between saves (Blender 5.1 serialisation, reproduced elsewhere);
  geometry checksums are identical across rebuilds.
