---Loader test for the Bomb Craters mod: the generated bomb table, the options database that installs
---the hook, and the hook that injects both scripts into the mission state. Fakes lfs, log, DCS and net,
---works in a temp folder, never touches Saved Games. Run from the repo root: lua tests\test_loader.lua
---The optional argument takes a copy of the hook under test, so the checks can be shown to fail.

local fails = 0

---The hook under test, the real one unless a copy is given.
local hook_file = arg and arg[1] or "mod/Hooks/BombCraters_hook.lua"

---Print the verdict of one check and count the failures.
---@param name string What the check proved.
---@param ok boolean The result.
---@return nil
local function check(name, ok)
    if ok then
        print("PASS " .. name)
    else
        fails = fails + 1
        print("FAIL " .. name)
    end
end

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

---Write a file in binary mode.
---@param path string File path.
---@param text string File contents.
---@return nil
local function write_file(path, text)
    local file = assert(io.open(path, "wb"))
    file:write(text)
    file:close()
end

---Create a folder and its parents; cmd mkdir makes the chain, its noise is dropped.
---@param path string Folder path, any separator.
---@return nil
local function make_dir(path)
    os.execute('mkdir "' .. path:gsub("/", "\\") .. '" >nul 2>nul')
end

---Delete a whole folder tree if it is there.
---@param path string Folder path, any separator.
---@return nil
local function remove_tree(path)
    os.execute('rmdir /s /q "' .. path:gsub("/", "\\") .. '" >nul 2>nul')
end

---One log line the faked DCS log caught.
---@class FakeLogLine
---@field module string Module the code logged under.
---@field level string Level the code logged at.
---@field text string Message text.
local log_lines = {}

log = {
    INFO = "INFO",
    ERROR = "ERROR",
    write = function(module, level, ...)
        local parts = {}
        for i = 1, select("#", ...) do
            parts[#parts + 1] = tostring(select(i, ...))
        end
        log_lines[#log_lines + 1] = { module = module, level = level, text = table.concat(parts, " ") }
    end,
}

---The temp folder that stands in for <writedir>; wd is it with the trailing backslash lfs.writedir adds.
local tmp = (os.getenv("TEMP") or ".") .. "\\crater-loader-test"
local wd = tmp .. "\\"

lfs = {
    writedir = function()
        return wd
    end,
    mkdir = function(path)
        make_dir(path)
        return 1
    end,
    rmdir = function(path)
        os.execute('rmdir "' .. path:gsub("/", "\\") .. '" >nul 2>nul')
    end,
}

---The role answers the faked DCS gives out.
local dcs_flags = { server = false, multiplayer = false }

---The callbacks the hook registered, nil until it is loaded.
local hook_callbacks = nil

---The mission name and real time the faked DCS answers with.
local dcs_mission_name = "Test Mission"
local dcs_real_time = 0

DCS = {
    setUserCallbacks = function(callbacks)
        hook_callbacks = callbacks
    end,
    isServer = function()
        return dcs_flags.server
    end,
    isMultiplayer = function()
        return dcs_flags.multiplayer
    end,
    getMissionName = function()
        return dcs_mission_name
    end,
    getRealTime = function()
        return dcs_real_time
    end,
}

---One net.dostring_in call the fake caught.
---@class FakeNetCall
---@field world string The Lua state the code was sent to.
---@field code string The code that was sent.
local net_calls = {}

---The fake mission Lua state behind the hook's queries.
local mission_env = {
    changes = "0",
    state_text = "return {\ncraters = {\n{ x = 1.00, z = 2.00, width = 12.00, heading = 0.50, look = \"dirt\" },\n}, clearings = {},\n}",
    resets = 0,
    setmaxes = {},
}

---The UCIDs the fake net answers per player id.
local ucids = { [2] = "ADMIN-UCID", [3] = "STRANGER-UCID" }

---Private chat lines the hook sent.
local chat_replies = {}

net = {
    dostring_in = function(target, code)
        net_calls[#net_calls + 1] = { world = target, code = code }
        local quoted = code:match("^a_do_script%((.*)%)$")
        if quoted ~= nil then
            local text = assert(loadstring("return " .. quoted))()
            -- DCS freezes behind an error window when this text is not valid Lua, so compile it for real
            local chunk = assert(loadstring(text))
            if text:find("BombCraters.reset()", 1, true) and #text < 200 then
                setfenv(chunk, { BombCraters = { reset = function()
                    mission_env.resets = mission_env.resets + 1
                end } })()
                return "nil"
            end
            if text:find("BombCraters.setMax(", 1, true) and #text < 200 then
                setfenv(chunk, { BombCraters = { setMax = function(max)
                    mission_env.setmaxes[#mission_env.setmaxes + 1] = max
                end } })()
                return "nil"
            end
            return "fake-net-ok"
        end
        local query = code:match("^local a, b = a_do_script%(%[%[(.-)%]%]%)")
        if query ~= nil then
            assert(loadstring(query))
            local expr = query:match("^%s*return%s+([^,]+),")
            if expr ~= nil and expr:find("changes", 1, true) then
                return mission_env.changes
            end
            if expr ~= nil and expr:find("state()", 1, true) then
                return mission_env.state_text
            end
        end
        return ""
    end,
    get_player_info = function(player_id, attribute)
        if attribute == "name" then
            return "Player " .. player_id
        end
        return ucids[player_id] or "UNKNOWN-UCID"
    end,
    send_chat_to = function(text, player_id)
        chat_replies[#chat_replies + 1] = { player = player_id, text = text }
    end,
}

---The script-chunk injections among net calls, without the reset command's a_do_script.
---@param calls FakeNetCall[] All net calls.
---@return FakeNetCall[] injected The injections.
local function injections(calls)
    local list = {}
    for _, one in ipairs(calls) do
        if one.code:match("^a_do_script%(") and #one.code > 200 then
            list[#list + 1] = one
        end
    end
    return list
end

---Count write opens of one path while a body runs.
---@param path string Path to watch.
---@param body fun():any Code to run, usually a dofile.
---@return integer writes How often the body opened the path for writing.
---@return boolean ok False when the body raised.
---@return any result What the body returned, or its error.
local function count_writes(path, body)
    local real_open = io.open
    local writes = 0
    io.open = function(open_path, mode)
        if open_path == path and type(mode) == "string" and mode:find("w", 1, true) then
            writes = writes + 1
        end
        return real_open(open_path, mode)
    end
    local ok, result = pcall(body)
    io.open = real_open
    return writes, ok, result
end

---Pull the script text back out of dostring_in code shaped a_do_script("...escaped...").
---@param code string The code net.dostring_in received.
---@return string? chunk The text a_do_script would have got, nil when code has the wrong shape.
local function extract_chunk(code)
    local quoted = code:match("^a_do_script%((.*)%)$")
    if quoted == nil then
        return nil
    end
    local decode = loadstring("return " .. quoted)
    if decode == nil then
        return nil
    end
    local ok, chunk = pcall(decode)
    if not ok or type(chunk) ~= "string" then
        return nil
    end
    return chunk
end

---Pretend DCS starts a simulation and report what the hook sent.
---@param server boolean The answer DCS.isServer gives.
---@param multiplayer boolean The answer DCS.isMultiplayer gives.
---@return FakeNetCall[] calls The net.dostring_in calls the callback made.
---@return boolean ok False when the callback raised.
local function start_simulation(server, multiplayer)
    dcs_flags.server = server
    dcs_flags.multiplayer = multiplayer
    net_calls = {}
    local callback = hook_callbacks and hook_callbacks.onSimulationStart
    if callback == nil then
        return net_calls, false
    end
    local ok = pcall(callback)
    return net_calls, ok
end

-- The bomb table the generator wrote.

dofile("mod/Scripts/bombs.lua")

local total, crater_count = 0, 0
for _, bomb in pairs(BombCratersBombs) do
    total = total + 1
    if bomb.crater then
        crater_count = crater_count + 1
    end
end
check("bombs.lua loads with 107 entries", total == 107)
check("bombs.lua has 83 entries with crater", crater_count == 83)

-- The options database installs the hook into Scripts\Hooks of the faked writedir.

remove_tree(tmp)
make_dir(tmp .. "/Mods/tech/BombCraters/Hooks")
make_dir(tmp .. "/Mods/tech/BombCraters/Scripts")
make_dir(tmp .. "/Scripts")

local hook_text = assert(read_file(hook_file), "mod hook file missing")
local mod_hook = wd .. "Mods/tech/BombCraters/Hooks/BombCraters_hook.lua"
local user_hook = wd .. "Scripts/Hooks/BombCraters_hook.lua"
write_file(mod_hook, hook_text)

local writes, ok_run, db_return = count_writes(user_hook, function()
    return dofile("mod/Options/optionsDb.lua")
end)
check("optionsDb runs and returns a table", ok_run and type(db_return) == "table")
check("optionsDb copies the hook to Scripts\\Hooks", read_file(user_hook) == hook_text and writes == 1)

writes = count_writes(user_hook, function()
    dofile("mod/Options/optionsDb.lua")
end)
check("optionsDb does not rewrite an identical hook", writes == 0)

write_file(user_hook, "some other hook content")
writes = count_writes(user_hook, function()
    dofile("mod/Options/optionsDb.lua")
end)
check("optionsDb replaces a changed hook", read_file(user_hook) == hook_text and writes == 1)

os.remove(mod_hook)
writes, ok_run = count_writes(user_hook, function()
    dofile("mod/Options/optionsDb.lua")
end)
check("optionsDb survives a missing source", ok_run)

-- The hook loads once, as DCS does from Scripts\Hooks, and answers simulation starts.

local bombs_text = assert(read_file("mod/Scripts/bombs.lua"), "generated bombs.lua missing")
local fake_craters = '---Fake crater script for the loader test.\nCRATERS_TEST_MARKER = "craters loaded"\n'
local mod_scripts = wd .. "Mods/tech/BombCraters/Scripts/"
write_file(mod_scripts .. "bombs.lua", bombs_text)
write_file(mod_scripts .. "craters.lua", fake_craters)

dofile(hook_file)
local fresh = read_file(wd .. "Scripts/BombCraters/settings.lua")
local fresh_settings = fresh and assert(loadstring(fresh))()
check("a new install has its settings file before the first mission, with the defaults",
    fresh_settings ~= nil and fresh_settings.save_multiplayer == true and fresh_settings.save_singleplayer == false
        and fresh_settings.max_craters == 500 and type(fresh_settings.admins) == "table" and #fresh_settings.admins == 0)
check("hook registers onSimulationStart", hook_callbacks ~= nil and type(hook_callbacks.onSimulationStart) == "function")

local calls = start_simulation(true, true)
local injected = injections(calls)
check("hook injects once as server", #injected == 1 and injected[1].world == "mission")

local chunk = injected[1] and extract_chunk(injected[1].code)
check("one chunk joins bombs.lua and craters.lua behind the default limit",
    chunk == "BombCratersMax = 500\n" .. bombs_text .. "\n" .. fake_craters)

BombCratersBombs = nil
CRATERS_TEST_MARKER = nil
if chunk ~= nil then
    local run = assert(loadstring(chunk))
    run()
end
check("the injected chunk defines BombCratersBombs", BombCratersBombs ~= nil)
check("the injected chunk defines the fake craters script", CRATERS_TEST_MARKER ~= nil)

calls = start_simulation(false, false)
check("hook injects once in solo", #injections(calls) == 1)

calls = start_simulation(false, true)
check("hook does nothing as a multiplayer client", #calls == 0)

os.remove(mod_scripts .. "craters.lua")
calls = start_simulation(true, true)
check("hook does nothing when craters.lua is missing", #calls == 0)

os.remove(mod_scripts .. "bombs.lua")
write_file(mod_scripts .. "craters.lua", fake_craters)
calls = start_simulation(true, true)
check("hook does nothing when bombs.lua is missing", #calls == 0)
write_file(mod_scripts .. "bombs.lua", bombs_text)
write_file(mod_scripts .. "craters.lua", fake_craters)

local real_writedir = lfs.writedir
lfs.writedir = function()
    error("writedir gone")
end
calls, ok_run = start_simulation(true, true)
check("the callback never raises an error", ok_run and #calls == 0)
local last_log = log_lines[#log_lines]
check("the callback logs a failed start with log.ERROR", ok_run and last_log ~= nil and last_log.module == "BombCraters" and last_log.level == "ERROR" and last_log.text:find("writedir gone", 1, true) ~= nil)
lfs.writedir = real_writedir

-- The settings file, the save file and the chat command.

local settings_path = wd .. "Scripts/BombCraters/settings.lua"
local save_path = wd .. "Scripts/BombCraters/craters_Test_Mission.lua"
local other_save_path = wd .. "Scripts/BombCraters/craters_Other_Mission.lua"

local settings_text = read_file(settings_path) or ""
write_file(settings_path, '---Bomb Craters settings.\nreturn { save = true, save_solo = false, admins = { "ADMIN-UCID" } }\n')
start_simulation(true, true)
check("settings written once with defaults and kept after",
    settings_text:find("save_multiplayer = true", 1, true) ~= nil and settings_text:find("save_singleplayer = false", 1, true) ~= nil
        and read_file(settings_path) == '---Bomb Craters settings.\nreturn { save = true, save_solo = false, admins = { "ADMIN-UCID" } }\n',
    string.format("defaults had both save settings, edited file kept: %s",
        tostring(read_file(settings_path) == '---Bomb Craters settings.\nreturn { save = true, save_solo = false, admins = { "ADMIN-UCID" } }\n')))

calls = start_simulation(true, true)
injected = injections(calls)
chunk = injected[1] and extract_chunk(injected[1].code) or ""
check("the chunk starts with BombCratersMax = 500 when the settings file lacks the setting",
    chunk:find("BombCratersMax = 500\n", 1, true) == 1 and chunk:find(bombs_text, 1, true) == 22,
    string.format("chunk starts: %s", chunk:sub(1, 21):gsub("\n", "\\n")))

local old_settings, old_save = wd .. "Config/BombCraters.lua", wd .. "BombCraters/Test_Mission.lua"
local kept_settings = read_file(settings_path)
make_dir(wd .. "Config")
make_dir(wd .. "BombCraters")
write_file(old_settings, "return { save = false }")
write_file(old_save, "return { craters = {}, clearings = {} }")
write_file(save_path, mission_env.state_text)
start_simulation(true, true)
check("old files never replace new ones", read_file(settings_path) == kept_settings and read_file(save_path) == mission_env.state_text)

os.remove(settings_path)
os.remove(save_path)
write_file(old_settings, kept_settings)
write_file(old_save, mission_env.state_text)
start_simulation(true, true)
check("settings and save of 0.3.1 move to the new folder",
    read_file(settings_path) == kept_settings and read_file(save_path) == mission_env.state_text
        and read_file(old_settings) == nil and read_file(old_save) == nil)
check("the empty old save folder goes", os.rename(wd .. "BombCraters", wd .. "BombCraters") == nil)

write_file(save_path, mission_env.state_text)
calls = start_simulation(true, true)
injected = injections(calls)
chunk = injected[1] and extract_chunk(injected[1].code) or ""
check("save of the same mission is restored in front of the chunk",
    chunk:find("BombCratersSaved = (function()", 1, true) ~= nil and chunk:find(mission_env.state_text, 1, true) ~= nil
        and chunk:find(bombs_text, 1, true) ~= nil,
    string.format("chunk %d bytes, saved state in front: %s", #chunk, tostring(chunk:find("BombCratersSaved", 1, true) ~= nil)))

dcs_mission_name = "Other Mission"
calls = start_simulation(true, true)
injected = injections(calls)
chunk = injected[1] and extract_chunk(injected[1].code) or ""
dcs_mission_name = "Test Mission"
check("another mission starts clean and saves nothing of its own",
    chunk:find("BombCratersSaved", 1, true) == nil and read_file(other_save_path) == nil,
    string.format("other mission chunk clean: %s, its save file there: %s",
        tostring(chunk:find("BombCratersSaved", 1, true) == nil), tostring(read_file(other_save_path) ~= nil)))

calls = start_simulation(false, false)
injected = injections(calls)
chunk = injected[1] and extract_chunk(injected[1].code) or ""
check("solo starts clean with save_solo false", chunk:find("BombCratersSaved", 1, true) == nil,
    string.format("solo chunk clean: %s", tostring(chunk:find("BombCratersSaved", 1, true) == nil)))

mission_env.changes = "0"
mission_env.resets = 0
dcs_real_time = 0
start_simulation(true, true)
write_file(save_path, "ORIGINAL SAVE")
hook_callbacks.onSimulationFrame()
dcs_real_time = 10
hook_callbacks.onSimulationFrame()
local untouched = read_file(save_path) == "ORIGINAL SAVE"
dcs_real_time = 20
hook_callbacks.onSimulationFrame()
untouched = untouched and read_file(save_path) == "ORIGINAL SAVE"
mission_env.changes = "1"
dcs_real_time = 30
hook_callbacks.onSimulationFrame()
check("saved only after the counter changed, not every ten seconds",
    untouched and read_file(save_path) == mission_env.state_text,
    string.format("kept through 2 idle frames: %s, written after change: %s",
        tostring(untouched), tostring(read_file(save_path) == mission_env.state_text)))

write_file(save_path, "HOSTED SAVE")
start_simulation(false, true)
mission_env.changes = "7"
dcs_real_time = 100
hook_callbacks.onSimulationFrame()
check("joining another server after hosting leaves the save alone", read_file(save_path) == "HOSTED SAVE")
os.remove(save_path)
dcs_real_time = 30

local kept = read_file(settings_path)
write_file(settings_path, "return { save = false, save_solo = true, admins = {} }")
write_file(save_path, "OLD SAVE")
start_simulation(true, true)
mission_env.changes = "9"
dcs_real_time = 200
hook_callbacks.onSimulationFrame()
check("save = false keeps a server from saving, whatever save_solo says", read_file(save_path) == "OLD SAVE")
for n, case in ipairs({
    { "save_multiplayer = false, save_singleplayer = true", true, false },
    { "save_multiplayer = true, save_singleplayer = false", true, true },
    { "save_multiplayer = false, save_singleplayer = true", false, true },
    { "save_multiplayer = true, save_singleplayer = false", false, false },
    { "save = false, save_solo = true", false, true },
    { "save = true, save_solo = false", true, true },
    { "save = false, save_multiplayer = true", true, true },
    { "admins = {}", true, true },
    { "admins = {}", false, false },
}) do
    write_file(settings_path, "return { " .. case[1] .. " }")
    write_file(save_path, "return { craters = {}, clearings = {} }")
    start_simulation(case[2], case[2])
    dcs_real_time = 200 + n * 20
    hook_callbacks.onSimulationFrame()
    check(string.format("{ %s } in %s: saves %s", case[1], case[2] and "multiplayer" or "single player", tostring(case[3])),
        read_file(save_path) == (case[3] and mission_env.state_text or "return { craters = {}, clearings = {} }"))
end
write_file(settings_path, kept)
dcs_real_time = 30

write_file(save_path, "return { this is not lua [[")calls = start_simulation(true, true)
injected = injections(calls)
chunk = injected[1] and extract_chunk(injected[1].code) or ""
check("a broken save file is moved aside and the mission starts clean",
    read_file(save_path) == nil and read_file(save_path .. ".broken") ~= nil
        and chunk:find("BombCratersSaved", 1, true) == nil,
    string.format("save gone: %s, .broken there: %s, chunk clean: %s",
        tostring(read_file(save_path) == nil), tostring(read_file(save_path .. ".broken") ~= nil),
        tostring(chunk:find("BombCratersSaved", 1, true) == nil)))

write_file(save_path, mission_env.state_text)
local reply_count, reset_count = #chat_replies, mission_env.resets
local answer = hook_callbacks.onPlayerTrySendChat(1, "-craters reset", true)
check("the server player may reset",
    answer == "" and mission_env.resets == reset_count + 1 and read_file(save_path) == nil
        and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].player == 1,
    string.format("swallowed: %s, resets %d, save gone: %s, answered: %s",
        tostring(answer), mission_env.resets - reset_count, tostring(read_file(save_path) == nil),
        chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

write_file(save_path, mission_env.state_text)
reply_count, reset_count = #chat_replies, mission_env.resets
answer = hook_callbacks.onPlayerTrySendChat(3, "  -CRATERS Reset ", true)
check("a stranger is refused the reset the same way",
    answer == "" and mission_env.resets == reset_count and read_file(save_path) ~= nil
        and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].text:find("only admins", 1, true) ~= nil,
    string.format("swallowed: %s, resets %d, save kept: %s, answered: %s",
        tostring(answer), mission_env.resets - reset_count, tostring(read_file(save_path) ~= nil),
        chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

reply_count, reset_count = #chat_replies, mission_env.resets
answer = hook_callbacks.onPlayerTrySendChat(2, "-craters reset", false)
check("an admin may reset by UCID",
    answer == "" and mission_env.resets == reset_count + 1 and read_file(save_path) == nil,
    string.format("swallowed: %s, resets %d, save gone: %s", tostring(answer),
        mission_env.resets - reset_count, tostring(read_file(save_path) == nil)))

reply_count, reset_count = #chat_replies, mission_env.resets
answer = hook_callbacks.onPlayerTrySendChat(2, "hello there", true)
check("every other chat goes untouched",
    answer == nil and #chat_replies == reply_count and mission_env.resets == reset_count,
    string.format("returned: %s, no private answers, resets %d",
        tostring(answer), mission_env.resets - reset_count))

-- The "-craters max" command: it edits the settings file in place and tells the mission.

local settings_before = read_file(settings_path)
reply_count = #chat_replies
local max_count = #mission_env.setmaxes
answer = hook_callbacks.onPlayerTrySendChat(2, "-craters max 300", true)
local settings_after = read_file(settings_path)
local decode = settings_after and loadstring(settings_after)
local loaded_after = decode and select(2, pcall(decode))
check("an admin sets the crater limit with -craters max 300",
    answer == "" and loaded_after ~= nil and loaded_after ~= false and loaded_after.max_craters == 300
        and settings_after:find("---Bomb Craters settings.", 1, true) ~= nil
        and settings_after:find('admins = { "ADMIN-UCID" }', 1, true) ~= nil
        and #mission_env.setmaxes == max_count + 1 and mission_env.setmaxes[#mission_env.setmaxes] == 300
        and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].text:find("limit is now 300", 1, true) ~= nil,
    string.format("swallowed: %s, file max_craters %s, setMax calls %d, answered: %s",
        tostring(answer), tostring(loaded_after and loaded_after.max_craters),
        #mission_env.setmaxes - max_count, chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

calls = start_simulation(true, true)
chunk = injections(calls)[1] and extract_chunk(injections(calls)[1].code) or ""
check("the next mission start injects BombCratersMax = 300",
    chunk:find("BombCratersMax = 300\n", 1, true) == 1,
    string.format("chunk starts: %s", chunk:sub(1, 21):gsub("\n", "\\n")))

reply_count, max_count = #chat_replies, #mission_env.setmaxes
answer = hook_callbacks.onPlayerTrySendChat(2, "-craters max 0", true)
settings_after = read_file(settings_path)
decode = settings_after and loadstring(settings_after)
loaded_after = decode and select(2, pcall(decode))
local entry_count = 0
if settings_after ~= nil then
    entry_count = select(2, settings_after:gsub("max_craters", ""))
end
check("-craters max 0 replaces the number instead of adding a second line",
    answer == "" and loaded_after ~= nil and loaded_after ~= false and loaded_after.max_craters == 0 and entry_count == 1
        and mission_env.setmaxes[#mission_env.setmaxes] == 0
        and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].text:find("no crater limit now", 1, true) ~= nil,
    string.format("max_craters lines %d, file max_craters %s, answered: %s",
        entry_count, tostring(loaded_after and loaded_after.max_craters),
        chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

settings_before = read_file(settings_path)
reply_count, max_count = #chat_replies, #mission_env.setmaxes
answer = hook_callbacks.onPlayerTrySendChat(3, "-craters max 999", true)
check("the refusal tells the player ID in chat and in the log",
    chat_replies[#chat_replies].text:find("STRANGER-UCID", 1, true) ~= nil
        and log_lines[#log_lines].text:find('"STRANGER-UCID", -- Player 3', 1, true) ~= nil)
check("a stranger is refused the limit change and the file stays",
    answer == "" and read_file(settings_path) == settings_before
        and #mission_env.setmaxes == max_count
        and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].text:find("only admins", 1, true) ~= nil,
    string.format("swallowed: %s, file unchanged: %s, setMax calls %d, answered: %s",
        tostring(answer), tostring(read_file(settings_path) == settings_before),
        #mission_env.setmaxes - max_count, chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

reply_count, max_count = #chat_replies, #mission_env.setmaxes
answer = hook_callbacks.onPlayerTrySendChat(2, "-craters max abc", true)
check("-craters max abc gives the usage and changes nothing",
    answer == "" and read_file(settings_path) == settings_before and #mission_env.setmaxes == max_count
        and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].text:find("write -craters max 500", 1, true) ~= nil,
    string.format("swallowed: %s, file unchanged: %s, answered: %s",
        tostring(answer), tostring(read_file(settings_path) == settings_before),
        chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

reply_count = #chat_replies
answer = hook_callbacks.onPlayerTrySendChat(2, "-craters maximum", true)
check("-craters maximum is no command and goes untouched",
    answer == nil and #chat_replies == reply_count,
    string.format("returned: %s, no new private answers", tostring(answer)))

reply_count = #chat_replies
answer = hook_callbacks.onPlayerTrySendChat(2, "-craters max", true)
check("-craters max alone names the current limit",
    answer == "" and #chat_replies == reply_count + 1 and chat_replies[#chat_replies].text == "BombCraters: no crater limit.",
    string.format("swallowed: %s, answered: %s", tostring(answer),
        chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

write_file(settings_path, 'return { save = true,, admins = {} }\n')
start_simulation(true, true)
local broken_before = read_file(settings_path)
reply_count, max_count = #chat_replies, #mission_env.setmaxes
-- a broken file also means default admins in memory, so the server player asks here
answer = hook_callbacks.onPlayerTrySendChat(1, "-craters max 700", true)
check("a broken settings file is left byte for byte and the reply says it could not save",
    answer == "" and read_file(settings_path) == broken_before
        and #mission_env.setmaxes == max_count + 1
        and #chat_replies == reply_count + 1
        and chat_replies[#chat_replies].text:find("could not save it to settings.lua", 1, true) ~= nil,
    string.format("swallowed: %s, file unchanged: %s, setMax applied to mission: %d, answered: %s",
        tostring(answer), tostring(read_file(settings_path) == broken_before),
        #mission_env.setmaxes - max_count, chat_replies[#chat_replies] and chat_replies[#chat_replies].text or "-"))

remove_tree(tmp)

if fails == 0 then
    print("LOADER RESULT PASS")
else
    print("LOADER RESULT FAIL")
    os.exit(1)
end
