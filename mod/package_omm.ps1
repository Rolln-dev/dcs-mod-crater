# Make an Open Mod Manager package from build\BombCraters (run package.ps1 first).
# Layout: modpack.xml plus one folder whose contents land in Saved Games\DCS.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$build = Join-Path (Split-Path $PSScriptRoot) 'build'
$mod = Join-Path $build 'BombCraters'
$version = [regex]::Match((Get-Content "$mod\entry.lua" -Raw), 'version = "([^"]+)"').Groups[1].Value
if (-not $version) { throw 'no version in entry.lua' }
$name = "Bomb_Craters_v$version"
$package = Join-Path $build "$name.zip"
$xml = @"
<?xml version="1.0" encoding="utf-8"?>
<Open_Mod_Manager_Package>
  <install>$name</install>
  <category>TECH</category>
  <description>Bomb Craters v$version. Bombs clear trees and leave 3D craters with thrown earth around them: 12 m for 500 lb, 18 m for 1,000 lb, 24 m for 2,000 lb and up. Works in every mission by itself. In multiplayer the server and every player need it.

Craters on airfield pavement go after one hour. On a server, craters and cleared trees come back when the same mission starts again; solo flights start clean. Settings: Saved Games\DCS\Config\BombCraters.lua (made at the first mission start). Reset: -craters reset in chat, for the player IDs in that file. Off switch for one mission, in a script at mission start: BombCraters = { off = true }

Target: Saved Games\DCS - installs to Mods\tech, plus one hook in Scripts\Hooks. Restart DCS after installing or removing.</description>
</Open_Mod_Manager_Package>
"@
if (Test-Path $package) { Remove-Item $package -Confirm:$false }
$zip = [IO.Compression.ZipFile]::Open($package, 'Create')
try {
    $writer = [IO.StreamWriter]::new($zip.CreateEntry('modpack.xml').Open(), [Text.UTF8Encoding]::new($false))
    $writer.Write($xml); $writer.Dispose()
    foreach ($file in Get-ChildItem $mod -Recurse -File) {
        $entry = "$name/Mods/tech/BombCraters/" + $file.FullName.Substring($mod.Length + 1).Replace('\', '/')
        $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $file.FullName, $entry, 'Optimal')
    }
    # The same hook the mod would copy there itself; in the package, so that OMM also removes it.
    $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$mod\Hooks\BombCraters_hook.lua", "$name/Scripts/Hooks/BombCraters_hook.lua", 'Optimal')
} finally { $zip.Dispose() }
"OMM PACKAGE $package"
