---Bomb Craters hook. DCS loads this file from <writedir>Scripts\Hooks in every Lua state it starts, so it keeps quiet
---until a simulation begins. The mission Lua state has no file access, so the mod's scripts reach it only as text:
---at simulation start the hook reads bombs.lua and craters.lua from the mod folder and sends both through one
---a_do_script call, because separate dostring_in calls would not share the globals the first one defined.
---Where saving applies the hook puts the state saved from an earlier run of the same mission in front of the chunk,
---writes the state back every ten seconds it changed, and answers the "-craters reset" and "-craters max" chat
---commands of an admin.

---What <writedir>Scripts/BombCraters/settings.lua holds.
---@class BombCratersSettings
---@field save_multiplayer boolean Keep craters between runs of a mission on a multiplayer server.
---@field save_singleplayer boolean Keep craters between runs of a mission in single player.
---@field max_craters number How many craters may stand; the oldest go first, 0 means no limit.
---@field admins string[] UCIDs allowed to write "-craters reset" and "-craters max" in chat.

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

---Write a file through a temporary name, so a crash cannot leave half a file.
---@param path string File path.
---@param text string File contents.
---@return boolean ok True when the file is in place.
local function write_file(path, text)
    local file = io.open(path .. ".tmp", "wb")
    if file == nil then
        return false
    end
    file:write(text)
    file:close()
    os.remove(path)
    return os.rename(path .. ".tmp", path) ~= nil
end

---The folder for the settings and the saved craters, outside the mod folder so that an update leaves them alone.
---@return string folder Path with a slash at the end.
local function data_folder()
    return lfs.writedir() .. "Scripts/BombCraters/"
end

---Move a file from the place used up to 0.3.1, unless the new one is there already.
---DCS logs an error for a rename that finds no file, so look first.
---@param old string Old path.
---@param new string New path.
---@return nil
local function move_old(old, new)
    if read_file(old) ~= nil and read_file(new) == nil then
        os.rename(old, new)
    end
end

---Ask one expression of the mission Lua state; the answer always comes back as text.
---@param expression string Lua to return, run in the mission state.
---@return string answer The value as text, empty when the mission has none.
local function ask_mission(expression)
    local answer = net.dostring_in("mission", string.format(
        "local a, b = a_do_script([[ return %s, %s ]]); return a or b or ''", expression, expression))
    return tostring(answer)
end

---The settings of the last simulation start.
---@type BombCratersSettings?
local settings = nil

---True while this mission's craters get saved.
local saving = false

---Save file of this mission, nil when nothing saves.
local save_file = nil

---Counter text the state last saved was taken at.
local last_change = nil

---Real time the counter was last asked at.
local last_ask = 0

---The settings of a fresh install, used when the file is missing or broken.
---@return BombCratersSettings settings The default settings.
local function defaults()
    return { save_multiplayer = true, save_singleplayer = false, max_craters = 500, admins = {} }
end

---One on/off setting that had another name up to 0.3.1.
---@param value any What the file says under the new name.
---@param old any What it says under the old name, used when the new one is missing.
---@param default boolean Used when both are missing.
---@return boolean on
local function choose(value, old, default)
    if value == nil then
        value = old
    end
    if value == nil then
        return default
    end
    return value == true
end

---Read the settings file, writing it with the defaults when it is not there.
---@return BombCratersSettings settings The settings, or the defaults after a broken file.
local function load_settings()
    local path = data_folder() .. "settings.lua"
    lfs.mkdir(data_folder())
    move_old(lfs.writedir() .. "Config/BombCraters.lua", path)
    local text = read_file(path)
    if text == nil then
        write_file(path, table.concat({
            "---Bomb Craters settings, used by the server, the host or single player. Edit, then restart the mission to apply.",
            "return {",
            "    -- keep craters and cleared trees between runs of a mission",
            "    save_multiplayer = true,    -- when you host or run a server",
            "    save_singleplayer = false,  -- when you fly alone",
            "",
            "    max_craters = 500,  -- the oldest craters go when there are more; 0 = no limit",
            "",
            "    -- Player IDs that may write \"-craters reset\" and \"-craters max 300\" in chat; the host always may.",
            "    -- A player who writes \"-craters max\" is told their ID; the server's dcs.log has the line to add here.",
            "    admins = {",
            "        -- \"0123456789abcdef0123456789abcdef\", -- player name",
            "    },",
            "}",
            "",
        }, "\n"))
        return defaults()
    end
    local chunk = loadstring(text)
    if chunk == nil then
        log.write("BombCraters", log.ERROR, "settings file is broken, using defaults: " .. path)
        return defaults()
    end
    local ok, loaded = pcall(setfenv(chunk, {}))
    if not ok or type(loaded) ~= "table" then
        log.write("BombCraters", log.ERROR, "settings file is not a table, using defaults: " .. path)
        return defaults()
    end
    -- settings files written before this release have no max_craters, so a missing or broken value falls back
    local max_craters = loaded.max_craters
    if type(max_craters) ~= "number" or max_craters < 0 or max_craters ~= math.floor(max_craters) then
        max_craters = 500
    end
    return {
        save_multiplayer = choose(loaded.save_multiplayer, loaded.save, true),
        save_singleplayer = choose(loaded.save_singleplayer, loaded.save_solo, false),
        max_craters = max_craters,
        admins = loaded.admins or {},
    }
end

---Put a new crater limit into the settings file, keeping the rest of it the way the user wrote it.
---@param max number The new limit, a whole number.
---@return boolean ok True when the changed file is in place.
local function save_max(max)
    local path = data_folder() .. "settings.lua"
    local text = read_file(path)
    if text == nil then
        return false
    end
    local entry = "max_craters = " .. string.format("%d", max)
    -- change the number where it stands; files from before the setting get the line after the first return {
    local changed_text, replaced = text:gsub("max_craters%s*=%s*%-?[%d%.]+", function()
        return entry
    end)
    if replaced == 0 then
        changed_text = changed_text:gsub("return%s*{", function()
            return "return {\n    " .. entry .. ","
        end, 1)
    end
    -- check the new text like load_settings does, so a bad edit never replaces a good file
    local chunk = loadstring(changed_text)
    if chunk == nil then
        return false
    end
    local ok, loaded = pcall(setfenv(chunk, {}))
    if not ok or type(loaded) ~= "table" or loaded.max_craters ~= max then
        return false
    end
    return write_file(path, changed_text)
end

---The save file of the mission DCS is running, named after it; one from the folder used up to 0.3.1 is moved here first.
---@return string path Save file path.
local function save_path()
    local name = (DCS.getMissionName() or "mission"):gsub("[^%w%-_]", "_")
    local path = data_folder() .. "craters_" .. name .. ".lua"
    local old_folder = lfs.writedir() .. "BombCraters"
    move_old(old_folder .. "/" .. name .. ".lua", path)
    lfs.rmdir(old_folder) -- goes only once it is empty
    return path
end

---Whether a UCID may command the mod.
---@param player_id number DCS player id.
---@return boolean allowed
local function is_admin(player_id)
    if player_id == 1 then
        return true
    end
    local ucid = net.get_player_info(player_id, "ucid")
    for _, admin in ipairs((settings or {}).admins or {}) do
        if admin == ucid then
            return true
        end
    end
    return false
end

---Simulation start callback: server and solo only, never raises, logs a failed start, returns nothing.
---@return nil
local function on_simulation_start()
    saving, save_file = false, nil
    local ok, err = pcall(function()
        if not (DCS.isServer() or not DCS.isMultiplayer()) then
            return
        end
        settings = load_settings()
        if DCS.isMultiplayer() then
            saving = settings.save_multiplayer
        else
            saving = settings.save_singleplayer
        end
        save_file = saving and save_path() or nil
        last_change = nil

        local scripts = lfs.writedir() .. "Mods/tech/BombCraters/Scripts/"

        local bombs = read_file(scripts .. "bombs.lua")
        if bombs == nil then
            log.write("BombCraters", log.INFO, "bombs.lua missing, mod removed, nothing injected")
            return
        end

        local craters = read_file(scripts .. "craters.lua")
        if craters == nil then
            log.write("BombCraters", log.INFO, "craters.lua missing, mod removed, nothing injected")
            return
        end

        -- the crater limit goes in front of the script, also when there is no save file to restore
        local chunk = "BombCratersMax = " .. string.format("%d", settings.max_craters) .. "\n"
            .. bombs .. "\n" .. craters
        local file = save_file
        local saved = file and read_file(file) or nil
        if file ~= nil and saved ~= nil then
            local check = loadstring(saved)
            local good, data
            if check ~= nil then
                good, data = pcall(setfenv(check, {}))
            end
            if good and type(data) == "table" then
                chunk = "BombCratersSaved = (function()\n" .. saved .. "\nend)()\n" .. chunk
                log.write("BombCraters", log.INFO, "restoring craters from " .. file)
            else
                os.rename(file, file .. ".broken")
                log.write("BombCraters", log.ERROR, "save file is broken, moved aside and starting clean: " .. file)
            end
        end

        local sent = net.dostring_in("mission", "a_do_script(" .. string.format("%q", chunk) .. ")")
        log.write("BombCraters", log.INFO, "injected " .. #chunk .. " bytes, dostring_in returned " .. tostring(sent))
    end)
    if not ok then
        log.write("BombCraters", log.ERROR, "simulation start failed: " .. tostring(err))
    end
end

---Every ten seconds ask the mission counter and save the state when it changed.
---@return nil
local function on_simulation_frame()
    local ok, err = pcall(function()
        local file = save_file
        if not saving or file == nil then
            return
        end
        local now = DCS.getRealTime()
        if now - last_ask < 10 then
            return
        end
        last_ask = now
        local change = ask_mission("BombCraters and BombCraters.changes")
        if change == "" or change == last_change then
            return
        end
        last_change = change
        if change == "0" then
            return
        end
        local state = ask_mission("BombCraters and BombCraters.state()")
        if write_file(file, state) then
            log.write("BombCraters", log.INFO, "saved " .. #state .. " bytes to " .. file)
        end
    end)
    if not ok then
        log.write("BombCraters", log.ERROR, "saving failed: " .. tostring(err))
    end
end

---Chat callback: "-craters reset" from the server player or an admin resets and clears the save file;
---"-craters max <n>" sets the crater limit and saves it, "-craters max" alone asks for the current limit.
---@param player_id number DCS player id.
---@param message string The chat message.
---@param to_all boolean? True when it went to everybody.
---@return string? swallow Empty string for the command, nothing for every other message.
local function on_player_try_send_chat(player_id, message, to_all)
    local command = false
    local ok, err = pcall(function()
        if not (DCS.isServer() or not DCS.isMultiplayer()) then
            return
        end
        local text = (message or ""):match("^%s*(.-)%s*$"):lower()
        -- "-craters maximum" and every other text are no commands and go through untouched
        if text ~= "-craters reset" and text ~= "-craters max" and text:find("^%-craters max%s") == nil then
            return
        end
        command = true
        if not is_admin(player_id) then
            -- DCS shows a player's id nowhere, so say it here; the log is where the server owner can copy it from
            local ucid = tostring(net.get_player_info(player_id, "ucid"))
            local name = tostring(net.get_player_info(player_id, "name"))
            log.write("BombCraters", log.INFO, "command refused, player \"" .. name .. "\" is not an admin. Line for admins in settings.lua: \""
                .. ucid .. "\", -- " .. name)
            net.send_chat_to("BombCraters: only admins may do that. Your player ID: " .. ucid, player_id)
            return
        end
        if text == "-craters reset" then
            net.dostring_in("mission", "a_do_script(" .. string.format("%q", "if BombCraters and BombCraters.reset then BombCraters.reset() end") .. ")")
            local file = save_file
            if file ~= nil then
                os.remove(file)
            end
            last_change = nil
            log.write("BombCraters", log.INFO, "craters reset by player " .. tostring(player_id))
            net.send_chat_to("BombCraters: craters reset, the save file is gone.", player_id)
            return
        end
        if text == "-craters max" then
            local current = (settings or {}).max_craters or 500
            net.send_chat_to(current == 0 and "BombCraters: no crater limit."
                or "BombCraters: limit is " .. current .. " craters.", player_id)
            return
        end
        local wanted = text:match("^%-craters max%s+(%d%d?%d?%d?%d?)$")
        if wanted == nil then
            net.send_chat_to("BombCraters: write -craters max 500, or 0 for no limit.", player_id)
            return
        end
        local n = tonumber(wanted)
        -- even when the file stays untouched the running mission gets the new limit
        local stored = save_max(n)
        settings.max_craters = n
        net.dostring_in("mission", "a_do_script(" .. string.format("%q", "if BombCraters and BombCraters.setMax then BombCraters.setMax(" .. wanted .. ") end") .. ")")
        if stored then
            net.send_chat_to(n == 0 and "BombCraters: no crater limit now."
                or "BombCraters: limit is now " .. n .. " craters.", player_id)
        else
            net.send_chat_to("BombCraters: limit is " .. n .. " until the next mission start, could not save it to settings.lua.", player_id)
        end
        log.write("BombCraters", log.INFO, "crater limit " .. n .. " set by player " .. tostring(player_id) .. ", saved: " .. tostring(stored))
    end)
    if not ok then
        log.write("BombCraters", log.ERROR, "chat command failed: " .. tostring(err))
    end
    if command then
        return ""
    end
end

-- write the settings file at the first DCS start, so it can be edited before the first mission
local written, problem = pcall(load_settings)
if not written then
    log.write("BombCraters", log.ERROR, "settings file not written: " .. tostring(problem))
end

DCS.setUserCallbacks({
    onSimulationStart = on_simulation_start,
    onSimulationFrame = on_simulation_frame,
    onPlayerTrySendChat = on_player_try_send_chat,
})
