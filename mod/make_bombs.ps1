# Write Scripts\bombs.lua from the research bomb table: every bomb that is not class none, sorted by resource name.
#   pwsh -File mod\make_bombs.ps1
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot
$csv = Join-Path $repo '.scratch\bomb-craters\research\07-bomb-table\bombs.csv'
$out = Join-Path $PSScriptRoot 'Scripts\bombs.lua'
if (-not (Test-Path $csv)) { throw "missing bomb table: $csv" }

$rows = @(Import-Csv $csv | Where-Object { $_.class -ne 'none' })
# the Durandal's own data hides its full name; all others are weapons.bombs.<file name>
foreach ($r in $rows) { if (-not $r.resource_name) { $r.resource_name = 'weapons.bombs.' + [IO.Path]::GetFileNameWithoutExtension($r.file_name) } }
$rows = @($rows | Sort-Object resource_name)
$craters = @($rows | Where-Object { $_.crater -eq 'yes' }).Count

$lines = @(
    '---Bombs that count, keyed by DCS weapon resource name (made by make_bombs.ps1, do not edit by hand).'
    ''
    '---One bomb of the research table and what the mod does with it.'
    '---@class BombCratersBomb'
    '---@field class string Size class from the research table: "2000", "1000", "500" or "small".'
    '---@field crater boolean True if the bomb digs a 3D crater the mod places.'
    ''
    '---@type table<string, BombCratersBomb>'
    'BombCratersBombs = {'
)
foreach ($r in $rows) {
    $crater = if ($r.crater -eq 'yes') { 'true' } else { 'false' }
    $lines += '    ["{0}"] = {{ class = "{1}", crater = {2} }},' -f $r.resource_name, $r.class, $crater
}
$lines += '}'

New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
[System.IO.File]::WriteAllText($out, (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
"wrote $out ($($rows.Count) entries, $craters with crater)"
