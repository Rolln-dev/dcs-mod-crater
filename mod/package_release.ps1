# Build the release downloads in dist\<version> from build\BombCraters (run package.ps1 and package_omm.ps1 first).
#   pwsh -File mod\package_release.ps1
# Bomb_Craters.zip               OvGME: folder Bomb_Craters\ laid out like Saved Games\DCS, README.txt and VERSION.txt
# Bomb_Craters_v<ver>.zip        Open Mod Manager: the package made by package_omm.ps1
# Bomb_Craters_v<ver>_manual.zip drag and drop: Mods\ and Scripts\ at the root, README.txt
# SHA256SUMS.txt                 checksums of the three zips
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$repo = Split-Path $PSScriptRoot
$mod = Join-Path $repo 'build\BombCraters'
$version = [regex]::Match((Get-Content "$mod\entry.lua" -Raw), 'version = "([^"]+)"').Groups[1].Value
if (-not $version) { throw 'no version in entry.lua' }
if (-not (Select-String -Path "$repo\CHANGELOG.md" -SimpleMatch "## v$version " -Quiet)) { throw "CHANGELOG.md has no entry for v$version" }
$omm = Join-Path $repo "build\Bomb_Craters_v$version.zip"
if (-not (Test-Path $omm)) { throw "missing $omm - run: pwsh -File mod\package_omm.ps1" }
$dist = Join-Path $repo "dist\v$version"
New-Item -ItemType Directory -Force $dist | Out-Null

# Path inside Saved Games\DCS = source file. The hook is the same one the mod would copy there itself.
$files = [ordered]@{}
foreach ($f in Get-ChildItem $mod -Recurse -File) { $files['Mods/tech/BombCraters/' + $f.FullName.Substring($mod.Length + 1).Replace('\', '/')] = $f.FullName }
$files['Scripts/Hooks/BombCraters_hook.lua'] = "$mod\Hooks\BombCraters_hook.lua"

$about = @"
Bomb Craters v$version

Bombs clear trees and leave 3D craters: 12 m for 500 lb, 18 m for 1,000 lb, 24 m for 2,000 lb and up.
Works in every mission by itself. In multiplayer the server and every player need it.

Settings: Saved Games\DCS\Config\BombCraters.lua (made at the first mission start)
Source, help and license (MIT): https://github.com/Rolln-dev/dcs-mod-crater
"@
$manual = @"
$about

Manual installation
-------------------
Nothing goes into the DCS installation folder. Drag the Mods and Scripts folders into Saved Games\DCS
(on a server: its own Saved Games folder) and let Windows merge them. That installs:

  Mods\tech\BombCraters\
  Scripts\Hooks\BombCraters_hook.lua

Restart DCS or the server.

Update: delete Mods\tech\BombCraters, then do the same with the new version.
Uninstall: delete the two items above. Settings and saved craters stay in Config\BombCraters.lua and
the BombCraters folder of Saved Games\DCS; delete them too if you want nothing left.
"@
$manager = @"
$about

Target folder: Saved Games\DCS, not the DCS installation folder. Restart DCS after enabling or disabling.
"@

# Write one zip: optional root folder, the mod files, then text files at the zip root.
function New-ReleaseZip([string]$path, [string]$root, [hashtable]$texts) {
    if (Test-Path $path) { Remove-Item $path -Confirm:$false }
    $zip = [IO.Compression.ZipFile]::Open($path, 'Create')
    try {
        # OvGME lists a zip only when its folders have their own entries
        $folders = [Collections.Generic.SortedSet[string]]::new([StringComparer]::Ordinal)
        foreach ($name in $files.Keys) { $parts = "$root$name".Split('/'); for ($i = 1; $i -lt $parts.Count; $i++) { $null = $folders.Add(($parts[0..($i - 1)] -join '/') + '/') } }
        foreach ($folder in $folders) { $null = $zip.CreateEntry($folder) }
        foreach ($name in $files.Keys) { $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $files[$name], "$root$name", 'Optimal') }
        foreach ($name in $texts.Keys) {
            $writer = [IO.StreamWriter]::new($zip.CreateEntry($name).Open(), [Text.ASCIIEncoding]::new())
            $writer.Write(($texts[$name] -replace "`r?`n", "`r`n")); $writer.Dispose()
        }
    } finally { $zip.Dispose() }
}
New-ReleaseZip "$dist\Bomb_Craters.zip" 'Bomb_Craters/' @{ 'README.txt' = $manager; 'VERSION.txt' = $version }
New-ReleaseZip "$dist\Bomb_Craters_v${version}_manual.zip" '' @{ 'README.txt' = $manual }
Copy-Item $omm $dist -Force

# Read every zip back: the same mod files with the same contents, under the right folder.
$roots = [ordered]@{ 'Bomb_Craters.zip' = 'Bomb_Craters/'; "Bomb_Craters_v$version.zip" = "Bomb_Craters_v$version/"; "Bomb_Craters_v${version}_manual.zip" = '' }
$sums = foreach ($name in $roots.Keys) {
    $zip = [IO.Compression.ZipFile]::OpenRead("$dist\$name")
    try {
        foreach ($file in $files.Keys) {
            $entry = $zip.GetEntry($roots[$name] + $file)
            if (-not $entry) { throw "$name lacks $file" }
            $stream = $entry.Open(); $hash = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($stream)); $stream.Dispose()
            if ($hash -ne (Get-FileHash $files[$file]).Hash) { throw "$name has a different $file" }
        }
        $count = @($zip.Entries | Where-Object { $_.FullName -match '/(Mods|Scripts)/.*[^/]$|^(Mods|Scripts)/.*[^/]$' }).Count
        if ($count -ne $files.Count) { throw "$name holds $count mod files, not $($files.Count)" }
        if ($name -eq 'Bomb_Craters.zip' -and -not $zip.GetEntry('Bomb_Craters/')) { throw 'OvGME would not list the zip' }
    } finally { $zip.Dispose() }
    "$((Get-FileHash "$dist\$name").Hash.ToLower())  $name"
}
[IO.File]::WriteAllText("$dist\SHA256SUMS.txt", ($sums -join "`n") + "`n")
"RELEASE RESULT PASS $dist ($($files.Count) mod files in each of $($roots.Count) zips)"
