# Put the finished mod together in build\BombCraters: the Lua files of this folder plus the shapes and textures of both craters.
#   pwsh -File mod\package.ps1
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot
$out = Join-Path $repo 'build\BombCraters'
$builds = 'crater', 'crater-pavement' | ForEach-Object { Join-Path $repo "models\$_\build\mod\BombCraters" }
foreach ($b in $builds) { if (-not (Test-Path "$b\Shapes")) { throw "not exported yet: $b" } }
if (-not (Test-Path "$PSScriptRoot\Scripts\bombs.lua")) { throw "missing mod\Scripts\bombs.lua - run: pwsh -File mod\make_bombs.ps1" }
if (-not (Test-Path "$PSScriptRoot\Scripts\craters.lua")) { throw "missing mod\Scripts\craters.lua - the mission script must exist before packaging" }
if (Test-Path $out) { Remove-Item $out -Recurse -Force -Confirm:$false }
New-Item -ItemType Directory -Force "$out\Database", "$out\Options", "$out\Hooks", "$out\Scripts", "$out\Shapes", "$out\Textures" | Out-Null
Copy-Item "$PSScriptRoot\entry.lua" $out
Copy-Item "$PSScriptRoot\Database\*.lua" "$out\Database"
Copy-Item "$PSScriptRoot\Options\*.lua" "$out\Options"
Copy-Item "$PSScriptRoot\Hooks\*.lua" "$out\Hooks"
Copy-Item "$PSScriptRoot\Scripts\*.lua" "$out\Scripts"
foreach ($b in $builds) { Copy-Item "$b\Shapes\*.edm" "$out\Shapes"; Copy-Item "$b\Textures\*.dds" "$out\Textures" }
$f = Get-ChildItem $out -Recurse -File
"PACKAGE RESULT PASS $out ($($f.Count) files, $([math]::Round(($f | Measure-Object Length -Sum).Sum / 1MB, 1)) MB)"
