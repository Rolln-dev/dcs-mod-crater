---Offline tests for mod\Scripts\craters.lua against tests\fake_dcs.lua: every bomb of the table
---clears the trees around its impact at once, sizes 12 / 18 / 24 m, roads take the dirt crater,
---plus the save, restore and reset checks (0.2.0 save files load; their damage and cleared lists
---are ignored). Run from the repo root:
---lua tests\test_craters.lua [path to another craters.lua]
---The optional argument takes a copy of the script under test, so the checks can be shown to fail.

package.path = "tests/?.lua;" .. package.path
local fake_dcs = require("fake_dcs")

local script_path = arg and arg[1] or "mod/Scripts/craters.lua"

local results = {}

---Remember one measured check.
---@param name string What the check proved.
---@param ok boolean The result.
---@param detail string Measured values.
---@return nil
local function record(name, ok, detail)
    results[#results + 1] = { ok = ok }
    print((ok and "ok   " or "FAIL ") .. name .. ": " .. detail)
end

---The script as a chunk.
local script_chunk = assert(loadfile(script_path))

---Load the bomb table into the globals; the chunk sets BombCratersBombs itself.
assert(loadfile("mod/Scripts/bombs.lua"))()

---Start a fresh fake world, run the script on it.
---@param options? table Fake world options, see fake_dcs.lua.
---@return FakeWorld world The fake and its handles.
local function run(options)
    local world = fake_dcs(options)
    ---@type BombCratersApi?
    BombCraters = nil
    BombCratersSaved = nil
    script_chunk()
    return world
end

---Start a fresh fake world and run the script over a saved state, as the hook does on a restart.
---@param options? table Fake world options.
---@param saved table The parsed save file.
---@return FakeWorld world The fake and its handles.
local function run_saved(options, saved)
    local world = fake_dcs(options)
    ---@type BombCratersApi?
    BombCraters = nil
    BombCratersSaved = saved
    script_chunk()
    BombCratersSaved = nil
    return world
end

---Read a state() string back as a table, like the hook's save file check does.
---@param text string The state source.
---@return table data The state table.
local function parse_state(text)
    return assert(loadstring(text))()
end

---Drop a bomb straight down at a place and let the script finish.
---@param w FakeWorld The fake world.
---@param type string DCS weapon type name.
---@param x number Metres north.
---@param z number Metres east.
---@param extra? { burst: number?, at: number?, y: number? } Burst height, release time or height.
---@return nil
local function bombDown(w, type, x, z, extra)
    extra = extra or {}
    w.drop({
        type = type, x = x, z = z, y = extra.y or 300,
        vx = 0, vy = -150, vz = 0, burst = extra.burst, at = extra.at,
    })
end

-- 1. widths and clear distances of all three sizes: one crater one second later at the impact,
--    one clearing circle with the class radius
do
    local ok, detail = true, {}
    for _, case in ipairs({
        { "weapons.bombs.Mk_84", 24, 24 },
        { "weapons.bombs.Mk_83", 18, 18 },
        { "weapons.bombs.Mk_82", 12, 12 },
    }) do
        local w = run()
        bombDown(w, case[1], 0, 0)
        w.advance(2.9)
        local early = #w.craters()
        w.advance(0.25)
        local standing = w.craters()
        local near = standing[1] and math.max(
            math.abs(standing[1].x - 0), math.abs(standing[1].z - 0)) or -1
        local good = early == 0 and #standing == 1
            and standing[1].shape == string.format("crater_dirt_%d", case[2])
            and near >= 0 and near <= 1
            and #w.circles() == 1 and w.circles()[1].radius == case[3]
        if not good then
            ok = false
        end
        detail[#detail + 1] = string.format("%s: %d craters at %.2f m (shape %s, one second %d), clearing %d at r%.0f",
            case[1]:match("[^%.]+$"), #standing, near, standing[1] and standing[1].shape or "-", early,
            #w.circles(), w.circles()[1] and w.circles()[1].radius or -1)
    end
    record("1 three sizes: crater width and clear distance", ok, table.concat(detail, "; "))
end

-- 1b. the same Mk-82 in a forest on three maps: one clearing circle and one crater on every map
do
    local ok, detail = true, {}
    for _, theatre in ipairs({ "Caucasus", "MarianaIslands", "Iraq" }) do
        local w = run({ theatre = theatre })
        bombDown(w, "weapons.bombs.Mk_82", 0, 0)
        w.advance(5)
        local standing = w.craters()
        local good = #standing == 1 and standing[1].shape == "crater_dirt_12"
            and #w.circles() == 1 and w.circles()[1].radius == 12
        if not good then
            ok = false
        end
        detail[#detail + 1] = string.format("%s: craters %d (%s), circles %d at r%.0f",
            theatre, #standing, standing[1] and standing[1].shape or "-",
            #w.circles(), w.circles()[1] and w.circles()[1].radius or -1)
    end
    record("1b one bomb clears everywhere, same on all maps", ok, table.concat(detail, "; "))
end

-- 1c a bomb whose getTypeName gives only the short name still craters (seen live in DCS)
do
    local w = run()
    bombDown(w, "Mk_83", 0, 0)
    w.advance(5)
    local standing = w.craters()
    record("1c short type name Mk_83 craters", #standing == 1 and standing[1].shape == "crater_dirt_18",
        string.format("craters %d, shape %s at %.2f,%.2f", #standing,
            standing[1] and standing[1].shape or "-", standing[1] and standing[1].x or -1,
            standing[1] and standing[1].z or -1))
end

-- 2. small bomb clears a 5 m circle without crater; a non-cratering table bomb clears its 24 m;
--    unknown bomb and rocket do nothing
do
    local w = run()
    bombDown(w, "weapons.bombs.AN_M57", 0, 0)
    bombDown(w, "weapons.bombs.GBU_43", 500, 0)
    bombDown(w, "weapons.bombs.Not_In_Table", 1000, 0)
    bombDown(w, "weapons.rockets.S-5Ko", 1500, 0)
    w.advance(5)
    local circles = w.circles()
    local ok = #w.craters() == 0 and #circles == 2
        and w.circlesAt(0, 0, 5) == 1 and w.circlesAt(500, 0, 24) == 1
    record("2 clear circles without crater, table misses silent", ok,
        string.format("craters %d, circles %d (r5 %d, r24 %d)", #w.craters(), #circles,
            w.circlesAt(0, 0, 5), w.circlesAt(500, 0, 24)))
end

-- 3. dirt craters on roads, pavement craters only on airfield runway, nothing on water
do
    local function shapeAt(surface, type)
        local w = run({ surface = function()
            return surface
        end })
        bombDown(w, type, 0, 0)
        w.advance(5)
        local standing = w.craters()
        return standing[1] and standing[1].shape or string.format("none (%d craters)", #standing)
    end

    local runway = shapeAt(land.SurfaceType.RUNWAY, "weapons.bombs.Mk_84")
    local road12 = shapeAt(land.SurfaceType.ROAD, "weapons.bombs.Mk_82")
    local road18 = shapeAt(land.SurfaceType.ROAD, "weapons.bombs.Mk_83")
    local w = run({ surface = function()
        return land.SurfaceType.WATER
    end })
    bombDown(w, "weapons.bombs.Mk_84", 0, 0)
    w.advance(5)
    local ok = runway == "crater_pavement_24" and road12 == "crater_dirt_12" and road18 == "crater_dirt_18"
        and #w.craters() == 0 and #w.circles() == 0
    record("3 dirt on roads, pavement on runway, water does nothing", ok,
        string.format("runway %s, road %s and %s, water: craters %d clearings %d",
            runway, road12, road18, #w.craters(), #w.circles()))
end

-- 4. runway craters go when DCS repairs, road and grass craters stay
do
    local function repairTest(surface, until_time)
        local w = run({ surface = function()
            return surface
        end })
        bombDown(w, "weapons.bombs.Mk_84", 0, 0)
        w.advance(until_time)
        return #w.craters()
    end

    local gone = repairTest(land.SurfaceType.RUNWAY, 3604)
    local kept = repairTest(land.SurfaceType.RUNWAY, 3602)
    local road = repairTest(land.SurfaceType.ROAD, 7200)
    local grass = repairTest(land.SurfaceType.LAND, 7200)
    record("4 runway repair, road and grass last", gone == 0 and kept == 1 and road == 1 and grass == 1,
        string.format("runway gone one second past 3601 s after the impact: %d, still there at 3590 s past it: %d, road after 2 h: %d, grass after 2 h: %d",
            gone, kept, road, grass))
end

-- 5. overlap rules between craters
do
    local ok, detail = true, {}

    ---Measure the crater set of one overlap case in its own world.
    ---@param spec { { type: string, x: number, z: number } }[] Drops in order.
    ---@param want fun(standing: FakeStatic[]): boolean, string What should stand and the measured text.
    ---@return nil
    local function overlaps(spec, want)
        local w = run()
        for _, one in ipairs(spec) do
            bombDown(w, one.type, one.x, one.z)
            w.advance(5)
        end
        local standing = w.craters()
        local good, text = want(standing)
        if not good then
            ok = false
        end
        detail[#detail + 1] = text
    end

    ---Text naming the standing craters.
    ---@param standing FakeStatic[] Craters.
    ---@return string text
    local function names(standing)
        local parts = {}
        for _, crater in ipairs(standing) do
            parts[#parts + 1] = string.format("%s@%.0f,%.0f", crater.shape:match("(%d+)$"), crater.x, crater.z)
        end
        return table.concat(parts, " ")
    end

    overlaps({
        { type = "weapons.bombs.Mk_84", x = 0, z = 0 },
        { type = "weapons.bombs.Mk_82", x = 1, z = 0 },
    }, function(s)
        return #s == 1 and s[1].shape == "crater_dirt_24", "Mk-82 inside a 24 m crater leaves: " .. names(s)
    end)
    overlaps({
        { type = "weapons.bombs.Mk_84", x = 300, z = 0 },
        { type = "weapons.bombs.Mk_82", x = 600, z = 0 },
        { type = "weapons.bombs.Mk_84", x = 600, z = 0 },
    }, function(s)
        return #s == 2 and s[2].shape == "crater_dirt_24" and math.abs(s[2].x - 600) < 1,
            "Mk-84 on a 12 m crater leaves: " .. names(s)
    end)
    overlaps({
        { type = "weapons.bombs.Mk_82", x = 1000, z = 0 },
        { type = "weapons.bombs.Mk_82", x = 1007, z = 0 },
    }, function(s)
        return #s == 2, "two Mk-82 7 m apart leave: " .. names(s)
    end)
    overlaps({
        { type = "weapons.bombs.Mk_82", x = 1200, z = 0 },
        { type = "weapons.bombs.Mk_82", x = 1205, z = 0 },
    }, function(s)
        return #s == 1 and math.abs(s[1].x - 1200) < 0.5, "two Mk-82 5 m apart leave: " .. names(s)
    end)
    overlaps({
        { type = "weapons.bombs.Mk_82", x = 1400, z = 0 },
        { type = "weapons.bombs.Mk_82", x = 1401, z = 0 },
    }, function(s)
        return #s == 1 and math.abs(s[1].x - 1400) < 0.5, "two Mk-82 1 m apart leave: " .. names(s)
    end)
    record("5 crater overlap rules", ok, table.concat(detail, "; "))
end

-- 6. a hit building gets a crater once it has collapsed, on its rubble too; none lies on the roof of one that still stands,
--    now or after a restart, when DCS has put the bombed houses up again
do
    ---Craters a Mk-84 leaves with one building or pole near its impact.
    ---@param object table The scenery, see addObject in fake_dcs.lua.
    ---@return number count
    local function with(object)
        local w = run()
        object.category, object.name, object.z, object.life = "scenery", "Building", 0, 150
        w.addObject(object)
        bombDown(w, "weapons.bombs.Mk_84", 0, 0)
        w.advance(5)
        return #w.craters()
    end
    -- the bomb hits at 2.0 s, the crater comes at 3.0 s
    local got = {
        with({ x = 0, l = 20, w = 10, roof = 5 }), with({ x = 0, l = 20, w = 10, roof = 5, dieAt = 2.5 }), with({ x = 0, l = 20, w = 10, roof = 1.9 }),
        with({ x = 12, l = 20, w = 10, roof = 5 }),
    }
    local w = fake_dcs()
    w.addObject({ category = "scenery", name = "House", x = 100, z = 0, life = 150, l = 20, w = 10, roof = 4.9 })
    BombCraters, BombCratersSaved = nil, { craters = { { x = 100, z = 0, width = 24, heading = 1 }, { x = 200, z = 0, width = 24, heading = 1 } }, clearings = {} }
    script_chunk()
    BombCratersSaved = nil
    local saved = parse_state(BombCraters.state() --[[@as string]])
    record("6 collapsed buildings get craters, standing ones none on their roof",
        table.concat(got, " ") == "0 1 1 1" and #w.craters() == 1 and w.craters()[1].x == 200 and #saved.craters == 1,
        string.format("building standing, collapsed, rubble 1.9 m high, 2 m beside: %s; restored %d of 2", table.concat(got, " "), #w.craters()))
end

-- 7. living things stop craters, dead ones and aircraft do not
do
    local w = run()
    w.addObject({ category = "unit", name = "Truck", x = 2, z = 0, life = 50, l = 6, w = 2.5 })
    bombDown(w, "weapons.bombs.Mk_84", 0, 0)
    w.advance(5)
    local blocked = #w.craters() == 0 and #w.circles() >= 1

    local w2 = run()
    w2.addObject({ category = "unit", name = "Dying Truck", x = 2, z = 0, life = 50, l = 6, w = 2.5, dieAt = 3 })
    bombDown(w2, "weapons.bombs.Mk_84", 0, 0)
    w2.advance(5)
    local died = #w2.craters()

    local w3 = run()
    w3.addObject({ category = "unit", name = "Jet", x = 0, z = 0, y = 50, life = 100, l = 15, w = 9 })
    bombDown(w3, "weapons.bombs.Mk_84", 0, 0)
    w3.advance(5)
    local flew = #w3.craters()
    record("7 vehicles and aircraft at the impact", blocked and died == 1 and flew == 1,
        string.format("living vehicle 2 m away: craters %d clearings %d; dead in the second after: craters %d; aircraft 50 m above: craters %d",
            #w.craters(), #w.circles(), died, flew))
end

-- 8. bursts: 15 m over open ground (a lone tree) is a hit right below, 100 m up is an air burst,
--    15 m over a house clears but builds no crater over the rubble
do
    local w = run()
    bombDown(w, "weapons.bombs.Mk_84", 0, 0, { burst = 15 })
    w.advance(5)
    local tops = #w.craters() == 1 and #w.circles() == 1 and w.circles()[1].radius == 24

    local w2 = run()
    bombDown(w2, "weapons.bombs.Mk_84", 0, 0, { burst = 100 })
    w2.advance(5)
    local quiet = #w2.craters() == 0 and #w2.circles() == 0

    local w3 = run()
    w3.addObject({ category = "scenery", name = "Roof House", x = 0, z = 0, life = 150, l = 20, w = 10, roof = 8 })
    bombDown(w3, "weapons.bombs.Mk_84", 0, 0, { burst = 15 })
    w3.advance(5)
    local roof = #w3.craters() == 0 and #w3.circles() == 1
    record("8 burst 15 m is a hit, 100 m is nothing, a roof stops the crater", tops and quiet and roof,
        string.format("15 m over open ground: craters %d circles %d (r%.0f); 100 m up: craters %d circles %d; 15 m over a house: craters %d circles %d",
            #w.craters(), #w.circles(), w.circles()[1] and w.circles()[1].radius or -1,
            #w2.craters(), #w2.circles(), #w3.craters(), #w3.circles()))
end

-- 9. off switch and double load
do
    local world = fake_dcs()
    BombCraters = { off = true }
    script_chunk()
    world.drop({ type = "weapons.bombs.Mk_84", x = 0, z = 0, y = 300, vy = -150 })
    world.advance(5)
    local off = #world.craters() == 0 and world.handlerCount() == 0

    local w = run()
    script_chunk()
    record("9 off switch and second load", off and w.handlerCount() == 1,
        string.format("off: craters %d handlers %d; loaded twice: handlers %d",
            #world.craters(), world.handlerCount(), w.handlerCount()))
end

-- 10. release from 6000 m at 250 m/s level speed, gravity 9.8: crater close to the true impact
do
    local w = run()
    local g = 9.8
    local fall = math.sqrt(2 * 6000 / g)
    local true_x = 250 * fall
    w.drop({ type = "weapons.bombs.Mk_84", x = 0, y = 6000, z = 0, vx = 250, vy = 0, vz = 0, ay = -g })
    w.advance(fall + 6)
    local standing = w.craters()
    local gap = standing[1] and math.sqrt((standing[1].x - true_x) ^ 2 + standing[1].z ^ 2) or -1
    record("10 gravity throw lands the crater near the impact", #standing == 1 and gap <= 3,
        string.format("true impact %.1f m, crater %s, distance %.2f m", true_x,
            standing[1] and string.format("%.1f", standing[1].x) or "missing", gap))
end

-- 11. stick of 84 Mk-82 in two seconds: no error, overlap rules hold between the craters
do
    local w = run()
    for n = 0, 83 do
        local x = 10000 + (n % 12) * 2.5
        local z = 10000 + math.floor(n / 12) * 3
        bombDown(w, "weapons.bombs.Mk_82", x, z, { at = w.clock() + n * 2 / 84 })
    end
    w.advance(30)
    local standing = w.craters()
    local bad = 0
    for i = 1, #standing do
        for j = i + 1, #standing do
            local d = math.sqrt((standing[i].x - standing[j].x) ^ 2 + (standing[i].z - standing[j].z) ^ 2)
            local wide = math.max(assert(tonumber(standing[i].shape:match("(%d+)$"))),
                assert(tonumber(standing[j].shape:match("(%d+)$"))))
            if d < wide / 2 - 0.01 then
                bad = bad + 1
            end
        end
    end
    record("11 stick of 84 Mk-82", #w.errors() == 0 and bad == 0 and #standing > 0,
        string.format("craters left %d of 84, overlap breaks %d, errors %d",
            #standing, bad, #w.errors()))
end

-- 12. state() holds only craters and clearings; a flown mission restores in a fresh world
do
    local w = run()
    bombDown(w, "weapons.bombs.Mk_84", -1000, 0)
    bombDown(w, "weapons.bombs.Mk_82", 300, 0)
    w.advance(5)
    local before = w.craters()
    local state_str = BombCraters.state() --[[@as string]]
    local saved = parse_state(state_str)

    local ok = #before == 2 and #saved.craters == 2 and #saved.clearings == 2
        and state_str:find("damage", 1, true) == nil and state_str:find("cleared", 1, true) == nil

    local w2 = run_saved({}, saved)
    local restored = w2.craters()
    local worst = 0
    for _, one in ipairs(before) do
        local nearest
        for _, other in ipairs(restored) do
            local d = math.sqrt((one.x - other.x) ^ 2 + (one.z - other.z) ^ 2)
            if nearest == nil or d < nearest then
                nearest = d
            end
        end
        if nearest == nil or nearest > worst then
            worst = nearest or -1
        end
    end
    local circles_ok = #w2.circles() == 2
    for _, circle in ipairs(w2.circles()) do
        if circle.radius ~= 24 and circle.radius ~= 12 then
            circles_ok = false
        end
    end
    ok = ok and worst <= 0.01 and #restored == 2 and circles_ok and BombCraters.changes == 0
    record("12 state only craters and clearings, restores whole", ok,
        string.format("state keys clean: %s, craters %d of %d (worst %.3f m), circles %d (r24/r12 %s), counter %d",
            tostring(state_str:find("damage", 1, true) == nil and state_str:find("cleared", 1, true) == nil),
            #restored, #before, worst, #w2.circles(), tostring(circles_ok), BombCraters.changes))
end

-- 13. a 0.2.0 save file loads: its damage and cleared lists are ignored, craters of other widths
--     are skipped and their clearings stay
do
    local old_save = {
        craters = {
            { x = 100, z = 0, width = 6, heading = 0.3, look = "dirt" },
            { x = 200, z = 0, width = 9, heading = 0.4, look = "dirt" },
            { x = 300, z = 0, width = 12, heading = 0.5, look = "dirt" },
            { x = 400, z = 0, width = 18, heading = 0.6, look = "pavement" },
        },
        damage = { { x = 0, z = 0, amount = 0.5 }, { x = 20, z = 0, amount = 0.5 } },
        cleared = { { x = 0, z = 0 } },
        clearings = { { x = 100, z = 0, radius = 8 }, { x = 300, z = 0, radius = 12 } },
    }
    local w = run_saved({}, old_save)
    local standing = w.craters()
    local by_place = {}
    for _, one in ipairs(standing) do
        by_place[math.floor(one.x / 100)] = one.shape
    end
    local ok = #standing == 2 and by_place[3] == "crater_dirt_12" and by_place[4] == "crater_dirt_18"
        and #w.circles() == 2 and #w.errors() == 0 and BombCraters.changes == 0
    record("13 old 0.2.0 save loads, unknown widths skipped, clearings stay", ok,
        string.format("craters %d of 4 (shapes %s, %s), circles %d, errors %d, counter %d",
            #standing, by_place[3] or "-", by_place[4] or "-", #w.circles(), #w.errors(), BombCraters.changes))
end

-- 14. temporary runway craters stay out of the state
do
    local w = run({ surface = function()
        return land.SurfaceType.RUNWAY
    end })
    bombDown(w, "weapons.bombs.Mk_84", 0, 0)
    w.advance(5)
    local standing_state = BombCraters.state() --[[@as string]]
    local data = parse_state(standing_state)
    record("14 runway craters not in the state", #w.craters() == 1 and #(data.craters or {}) == 0
        and #(data.clearings or {}) == 1,
        string.format("standing craters %d, state craters %d, state clearings %d",
            #w.craters(), #(data.craters or {}), #(data.clearings or {})))
end

-- 15. reset empties craters and clearings and raises the counter
do
    local w = run()
    bombDown(w, "weapons.bombs.Mk_84", 0, 0)
    bombDown(w, "weapons.bombs.Mk_82", 200, 0)
    w.advance(5)
    local changes = BombCraters.changes
    BombCraters.reset()
    local after_state = BombCraters.state() --[[@as string]]
    local after = parse_state(after_state)
    local empty = #w.craters() == 0 and #(after.craters or {}) == 0
        and #(after.clearings or {}) == 0 and #w.circles() == 2
    record("15 reset empties craters and clearings", empty and BombCraters.changes > changes,
        string.format("craters %d, drawn circles %d (stay drawn), state craters %d clearings %d, counter %d after %d",
            #w.craters(), #w.circles(), #(after.craters or {}), #(after.clearings or {}),
            BombCraters.changes, changes))
end

-- 16. where the ground bends up through the flat thrown earth the crater comes without it; an even slope and a runway keep it
do
    ---Shape of the crater a Mk-84 leaves at the centre of some terrain.
    ---@param height fun(x: number, z: number): number Terrain height.
    ---@param surface number? Surface type, LAND without.
    ---@return string shape
    local function shapeOn(height, surface)
        local w = run({ height = height, surface = function() return surface or 1 end })
        bombDown(w, "weapons.bombs.Mk_84", 0, 0, { y = 400 })
        w.advance(6)
        return w.craters()[1] and w.craters()[1].shape or "none"
    end
    local function flat() return 20 end
    local function slope(x, z) return 100 + 0.2 * x + 0.1 * z end
    local function bend(x) return 20 + math.max(0, x - 8) * 0.1 end
    local function edge(x) return 20 - math.max(0, x - 8) * 0.1 end
    local got = { shapeOn(flat), shapeOn(slope), shapeOn(bend), shapeOn(edge), shapeOn(bend, land.SurfaceType.RUNWAY) }
    local ok = table.concat(got, " ") == "crater_dirt_24 crater_dirt_24 crater_dirt_24_bare crater_dirt_24 crater_pavement_24"
    local w = run_saved({ height = bend }, { craters = { { x = 0, z = 0, width = 24, heading = 1 } }, clearings = {} })
    local restored = w.craters()[1] and w.craters()[1].shape or "none"
    record("16 no thrown earth where the ground would cut it off", ok and restored == "crater_dirt_24_bare",
        "flat, slope, bend up, bend down, runway: " .. table.concat(got, " ") .. "; restored on the bend " .. restored)
end

-- 17. every crater is placed dead, new and restored: the F10 map of a multiplayer client shows living ones
do
    ---How many standing craters there are and how many of them were placed dead.
    ---@param w any Fake world.
    ---@return integer standing
    ---@return integer dead
    local function count(w)
        local dead = 0
        for _, crater in ipairs(w.craters()) do if crater.dead == true then dead = dead + 1 end end
        return #w.craters(), dead
    end
    local w = run()
    bombDown(w, "weapons.bombs.Mk_84", 0, 0)
    bombDown(w, "weapons.bombs.Mk_82", 200, 0)
    w.advance(5)
    local fresh, fresh_dead = count(w)
    local restored, restored_dead = count(run_saved({}, { craters = { { x = 0, z = 0, width = 24, heading = 1 } }, clearings = {} }))
    record("17 craters stay off the F10 map", fresh == 2 and fresh_dead == 2 and restored == 1 and restored_dead == 1,
        string.format("new %d, dead %d; restored %d, dead %d", fresh, fresh_dead, restored, restored_dead))
end

-- verdict

local failed = 0
for _, one in ipairs(results) do
    if not one.ok then
        failed = failed + 1
    end
end
if failed == 0 then
    print("CRATERS RESULT PASS")
else
    print(string.format("CRATERS RESULT FAIL (%d of %d checks failed)", failed, #results))
    os.exit(1)
end
