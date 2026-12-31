---Bomb Craters options database. DCS runs this file at startup in its GUI Lua state, where the globals lfs, io and log live.
---Its only job: keep <writedir>Scripts\Hooks\BombCraters_hook.lua, where DCS loads hooks, in step with the copy inside the mod,
---so that installing or updating the mod updates the hook and a removed mod leaves no live hook behind of its own accord.

---Read a whole file in binary mode.
---@param path string File path.
---@return string? text File contents, nil when the file cannot be read.
local function read_file(path)
    local file = io.open(path, "rb")
    if file == nil then
        return nil
    end
    local text = file:read("*a")
    file:close()
    return text
end

---Copy one file over another in binary mode.
---@param src string Source path.
---@param dst string Destination path.
---@return boolean ok True when the copy succeeded.
local function copy_file(src, dst)
    local text = read_file(src)
    if text == nil then
        return false
    end
    local file = io.open(dst, "wb")
    if file == nil then
        return false
    end
    file:write(text)
    file:close()
    return true
end

---Install or refresh the mission loader hook in the user Scripts\Hooks folder.
---@return nil
local function install_hook()
    local writedir = lfs.writedir()
    local src = writedir .. "Mods/tech/BombCraters/Hooks/BombCraters_hook.lua"
    local hooks_dir = writedir .. "Scripts/Hooks"
    local dst = hooks_dir .. "/BombCraters_hook.lua"

    local source = read_file(src)
    if source == nil then
        log.write("BombCraters", log.ERROR, "hook source missing, not installed: " .. src)
        return
    end

    if read_file(dst) == source then
        log.write("BombCraters", log.INFO, "hook up to date: " .. dst)
        return
    end

    lfs.mkdir(hooks_dir)
    if copy_file(src, dst) then
        log.write("BombCraters", log.INFO, "hook installed: " .. dst)
    else
        log.write("BombCraters", log.ERROR, "hook install failed: " .. dst)
    end
end

local ok, err = pcall(install_hook)
if not ok then
    log.write("BombCraters", log.ERROR, "hook install error: " .. tostring(err))
end

return {}
