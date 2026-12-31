---Bomb Craters hook. DCS loads this file from <writedir>Scripts\Hooks in every Lua state it starts, so it keeps quiet
---until a simulation begins. The mission Lua state has no file access, so the mod's scripts reach it only as text:
---at simulation start the hook reads bombs.lua and craters.lua from the mod folder and sends both through one
---a_do_script call, because separate dostring_in calls would not share the globals the first one defined.
---Where saving applies the hook puts the state saved from an earlier run of the same mission in front of the chunk,
---writes the state back every ten seconds it changed, and answers the "-craters reset" chat command of an admin.

---What <writedir>Config/BombCraters.lua holds.
---@class BombCratersSettings
---@field save boolean Keep craters between runs of a mission on a multiplayer server.
---@field save_solo boolean Keep craters between runs of a mission in single player.
---@field admins string[] UCIDs allowed to write "-craters reset" in chat.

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

---Read the settings file, writing it with the defaults when it is not there.
---@return BombCratersSettings settings The settings, or the defaults after a broken file.
local function load_settings()
    local path = lfs.writedir() .. "Config/BombCraters.lua"
    local text = read_file(path)
    if text == nil then
        lfs.mkdir(lfs.writedir() .. "Config")
        write_file(path, table.concat({
            "---Bomb Craters settings. Edit, then restart the mission to apply.",
            "return {",
            "    save = true,        -- a multiplayer server keeps craters between runs of a mission",
            "    save_solo = false,  -- keep craters in single player too",
            "    admins = {},        -- UCIDs allowed to write \"-craters reset\" in chat",
            "}",
            "",
        }, "\n"))
        return { save = true, save_solo = false, admins = {} }
    end
    local chunk = loadstring(text)
    if chunk == nil then
        log.write("BombCraters", log.ERROR, "settings file is broken, using defaults: " .. path)
        return { save = true, save_solo = false, admins = {} }
    end
    local ok, loaded = pcall(setfenv(chunk, {}))
    if not ok or type(loaded) ~= "table" then
        log.write("BombCraters", log.ERROR, "settings file is not a table, using defaults: " .. path)
        return { save = true, save_solo = false, admins = {} }
    end
    return { save = loaded.save == true, save_solo = loaded.save_solo == true, admins = loaded.admins or {} }
end

---The save file of the mission DCS is running, named after it.
---@return string path Save file path.
local function save_path()
    local name = (DCS.getMissionName() or "mission"):gsub("[^%w%-_]", "_")
    return lfs.writedir() .. "BombCraters/" .. name .. ".lua"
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
        saving = DCS.isMultiplayer() and settings.save or settings.save_solo
        save_file = saving and save_path() or nil
        if saving then
            lfs.mkdir(lfs.writedir() .. "BombCraters")
        end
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

        local chunk = bombs .. "\n" .. craters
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

---Chat callback: "-craters reset" from the server player or an admin resets and clears the save file.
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
        if text ~= "-craters reset" then
            return
        end
        command = true
        if not is_admin(player_id) then
            net.send_chat_to("BombCraters: only admins may reset the craters.", player_id)
            return
        end
        net.dostring_in("mission", "a_do_script(" .. string.format("%q", "if BombCraters and BombCraters.reset then BombCraters.reset() end") .. ")")
        local file = save_file
        if file ~= nil then
            os.remove(file)
        end
        last_change = nil
        log.write("BombCraters", log.INFO, "craters reset by player " .. tostring(player_id))
        net.send_chat_to("BombCraters: craters reset, the save file is gone.", player_id)
    end)
    if not ok then
        log.write("BombCraters", log.ERROR, "chat command failed: " .. tostring(err))
    end
    if command then
        return ""
    end
end

DCS.setUserCallbacks({
    onSimulationStart = on_simulation_start,
    onSimulationFrame = on_simulation_frame,
    onPlayerTrySendChat = on_player_try_send_chat,
})
