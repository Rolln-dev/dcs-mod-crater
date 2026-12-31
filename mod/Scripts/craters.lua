---Bomb Craters, mission script. The mod's hook runs it once at the start of every hosted or solo mission, after bombs.lua.
---It follows every bomb of the table from its release, clears the trees around where it hits and places a solid crater there.
---A mission switches it off with BombCraters = { off = true } in a trigger at mission start.

---Settings a mission may set before this script runs, and what this script offers afterwards.
---@class BombCratersApi
---@field off boolean? True: the mission wants no craters.
---@field running boolean? True once this script runs, so that a second start does nothing.
---@field impact fun(typeName: string, point: Vec3)? Treat a point on the ground as the impact of this bomb type (for tests).
---@field craters BombCrater[]? The craters standing now.
---@field clearings Clearing[]? Every circle whose trees were cleared.
---@field changes number? Counts every change, so the hook can see cheaply whether anything changed.
---@field max number? How many craters may stand; the oldest go first, 0 means no limit.
---@field setMax fun(max: number)? Set the limit and drop the oldest craters over it.
---@field state fun(): string? The craters and clearings as Lua source for the save file.
---@field reset fun(): nil? Remove all craters and empty the clearings; trees come back only at the next mission start.
BombCraters = BombCraters or {}

if BombCraters.off or BombCraters.running then return end
BombCraters.running = true
BombCraters.changes = 0
-- the hook reads the limit from settings.lua and puts BombCratersMax in front of this script; without it there is no limit
BombCraters.max = BombCratersMax or 0

---A place on the ground.
---@class GroundPoint
---@field x number Metres north.
---@field z number Metres east.

---One crater that stands in the mission.
---@class BombCrater : GroundPoint
---@field id number Which bomb made it; the crater and the clearing of one hit share it, the lowest id is the oldest.
---@field name string Name of its static object.
---@field width number Outer width of the rim in metres.
---@field heading number Which way it faces in radians.
---@field temporary boolean? True on airfield pavement: a pavement crater, which goes when DCS repairs the runway.

---One circle whose trees were cleared.
---@class Clearing : GroundPoint
---@field id number Which bomb made it; the same id as the crater of that hit.
---@field radius number Metres.

---What a class of bombs does.
---@class BombSize
---@field width number? Crater width in metres, nil when the class leaves none.
---@field clear number Loose trees go within this distance in metres.

---A bomb on its way down.
---@class FallingBomb
---@field weapon Weapon The bomb.
---@field typeName string Its DCS type name.
---@field point Vec3 Where it was last seen.
---@field velocity Vec3 How it moved then.
---@field time number Mission time of that moment.
---@field look number Mission time from which it is worth looking at again.

---Effects by class of the bomb table: a 500 lb bomb leaves a 12 m crater, a 1,000 lb an 18 m one,
---2,000 lb and up 24 m; each clears the trees within its crater width, small bombs within 5 m.
---@type table<string, BombSize>
local SIZES = {
    ["2000"] = { width = 24, clear = 24 },
    ["1000"] = { width = 18, clear = 18 },
    ["500"] = { width = 12, clear = 12 },
    small = { clear = 5 },
}

---Crater widths this script knows, so a save file of older sizes restores only what it can.
---@type table<number, boolean>
local KNOWN_WIDTHS = {}
for _, size in pairs(SIZES) do
    if size.width then
        KNOWN_WIDTHS[size.width] = true
    end
end

---Below this many metres above the ground an explosion counts as a hit right below:
---the bomb struck a tree, a roof or a vehicle. Higher up it is an air burst and does nothing.
local TREE_TOPS = 40

---Craters on airfield pavement go after this many seconds, when DCS has repaired the runway.
local RUNWAY_REPAIR = 3600

---Thrown earth is a flat layer this many metres above the ground.
local EARTH_HEIGHT = 0.08

---DCS puts a static on the roof of a building that stands there: a crater this many metres above the ground is taken away again.
---The rubble of a collapsed building is lower.
local ROOF = 2.5

---@type BombCrater[]
local craters = {}

---@type Clearing[]
local clearings = {}

---@type FallingBomb[]
local falling = {}

---Number used for the last crater name.
local lastNumber = 0

---Id given to the last bomb hit; crater and clearing of one hit carry it, so the limit can drop both.
local lastId = 0

---True while a saved state is being put back, so restoring does not raise the counter.
local restoring = false

---Mark that something changed, so the hook may have to save.
---@return nil
local function changed()
    if not restoring then
        BombCraters.changes = BombCraters.changes + 1
    end
end

---Write one line to dcs.log.
---@param text string Format string.
---@param ... any Values for it.
---@return nil
local function note(text, ...)
    env.info("BombCraters: " .. string.format(text, ...))
end

---Run a function; an error goes to dcs.log instead of a message box in the middle of the mission.
---@param fn function What to run.
---@param ... any Its arguments.
---@return any result What the function returned, nil after an error.
local function guarded(fn, ...)
    local ok, result = pcall(fn, ...)
    if ok then return result end
    env.error("BombCraters: " .. tostring(result), false)
end

---Distance between two places on the ground.
---@param a GroundPoint One place.
---@param b GroundPoint The other place.
---@return number metres
local function distance(a, b)
    return math.sqrt((a.x - b.x) ^ 2 + (a.z - b.z) ^ 2)
end

---The point on the ground at a place.
---@param x number Metres north.
---@param z number Metres east.
---@return Vec3 point
local function onGround(x, z)
    return { x = x, y = land.getHeight({ x = x, y = z }), z = z }
end

---Horizontal distance from a place to the outline of an object, 0 inside it.
---@param object Object Unit, static or scenery.
---@param point GroundPoint The place.
---@return number metres
local function gapTo(object, point)
    local at = object:getPosition()
    local box = (object:getDesc() or {}).box
    if not box then return distance(point, at.p) end
    local dx, dz = point.x - at.p.x, point.z - at.p.z
    local along = dx * at.x.x + dz * at.x.z
    local across = dx * at.z.x + dz * at.z.z
    local outAlong = math.max(box.min.x - along, along - box.max.x, 0)
    local outAcross = math.max(box.min.z - across, across - box.max.z, 0)
    return math.sqrt(outAlong ^ 2 + outAcross ^ 2)
end

---Whether any wanted object reaches into a circle on the ground.
---@param categories any[] Object categories to look through.
---@param point Vec3 Centre on the ground.
---@param radius number Metres.
---@param wanted fun(object: Object): boolean Which objects count.
---@return boolean found
local function anythingWithin(categories, point, radius, wanted)
    local found = false
    -- objects are found by their centre, so look further out for big ones
    local volume = { id = world.VolumeType.SPHERE, params = { point = point, radius = radius + 60 } }
    world.searchObjects(categories, volume, function(object)
        local ok, hit = pcall(function() return wanted(object) and gapTo(object, point) < radius end)
        found = ok and hit
        return not found
    end)
    return found
end

---Whether a living unit on the ground or an intact static object of the mission reaches into a circle.
---@param point Vec3 Centre on the ground.
---@param radius number Metres.
---@return boolean found
local function livingWithin(point, radius)
    return anythingWithin({ Object.Category.UNIT, Object.Category.STATIC }, point, radius, function(object)
        if object:getName():find("^BombCrater ") then return false end
        return object:isExist() and object:getLife() >= 1 and object:getPoint().y - point.y < 10
    end)
end

---Remove the trees in a circle. DCS offers this only as a trigger action on a zone.
---@param point GroundPoint Centre.
---@param radius number Metres.
---@param id number Which bomb made this clearing.
---@return nil
local function clearCircle(point, radius, id)
    local zone = trigger.misc.addZone({
        name = string.format("BombCraters clearing %.0f %.0f %.2f", point.x, point.z, timer.getTime()),
        x = point.x, y = point.z, radius = radius, type = 0, hidden = true, color = { 1, 1, 1, 0.15 }, properties = {},
    })
    trigger.misc.addTrigger({
        actions = string.format("a_remove_scene_objects(%d, 1);", zone.zoneId),
        conditions = "return true",
        flag = true,
        func = "if mission.trig.conditions[*]() then mission.trig.actions[*]() end; mission.trig.func[*] = nil;",
    })
    clearings[#clearings + 1] = { id = id, x = point.x, z = point.z, radius = radius }
    changed()
end

---Take a crater away again.
---@param crater BombCrater The crater.
---@return nil
local function removeCrater(crater)
    for i, other in ipairs(craters) do
        if other == crater then
            table.remove(craters, i)
            local static = StaticObject.getByName(crater.name)
            if static then static:destroy() end
            changed()
            return
        end
    end
end

---The crater with the lowest id in a list, the oldest hit, and its position.
---@param list BombCrater[] The craters.
---@return BombCrater? oldest Nil when the list is empty.
---@return integer? at Its position in the list.
local function oldestCrater(list)
    local oldest, at = nil, nil
    for i, crater in ipairs(list) do
        if oldest == nil or crater.id < oldest.id then
            oldest, at = crater, i
        end
    end
    return oldest, at
end

---Take every clearing of that age or older out of a list, in place: every crater that old is gone,
---so those clearings are leftovers; their trees come back at the next mission start.
---@param list Clearing[] The clearings.
---@param id number The id of the youngest crater that went.
---@return nil
local function forgetOldClearings(list, id)
    for i = #list, 1, -1 do
        if list[i].id <= id then
            table.remove(list, i)
        end
    end
end

---Take away craters while there are more than the limit allows, the lowest id first: that is the oldest hit.
---Every clearing at least as old goes with it, so those trees come back at the next mission start.
---@return nil
local function trim()
    local removed = 0
    while BombCraters.max > 0 and #craters > BombCraters.max do
        local oldest = oldestCrater(craters)
        removeCrater(oldest)
        forgetOldClearings(clearings, oldest.id)
        removed = removed + 1
    end
    if removed > 0 then
        note("removed %d oldest craters and their clearings, the limit is %d", removed, BombCraters.max)
    end
end

---Whether the ground bends up through the flat layer of thrown earth around a crater: that would cut it off in a straight line.
---@param point GroundPoint Centre.
---@param width number Crater width in metres.
---@return boolean cut
local function groundCutsEarth(point, width)
    local function height(dx, dz) return land.getHeight({ x = point.x + dx, y = point.z + dz }) end
    -- DCS lays the crater along the slope at its centre
    local centre = height(0, 0)
    local north, east = (height(3, 0) - height(-3, 0)) / 6, (height(0, 3) - height(0, -3)) / 6
    local cut, looked = 0, 0
    for _, reach in ipairs({ 0.6 * width, 0.8 * width }) do
        for degrees = 0, 345, 15 do
            local dx, dz = reach * math.cos(math.rad(degrees)), reach * math.sin(math.rad(degrees))
            looked = looked + 1
            if height(dx, dz) > centre + north * dx + east * dz + EARTH_HEIGHT then cut = cut + 1 end
        end
    end
    return cut > 0.15 * looked
end

---Put a crater into the world: pavement on airfields, dirt everywhere else, roads included. None on the roof of a building that still stands.
---@param x number Metres north.
---@param z number Metres east.
---@param width number Outer width of the rim in metres.
---@param heading number Which way it faces in radians.
---@param id number Which bomb made it.
---@param airfield boolean? True on airfield pavement.
---@return BombCrater? crater Nil when it would lie on a roof.
local function standCrater(x, z, width, heading, id, airfield)
    repeat lastNumber = lastNumber + 1 until not StaticObject.getByName("BombCrater " .. lastNumber)
    local crater = { id = id, name = "BombCrater " .. lastNumber, x = x, z = z, width = width, heading = heading, temporary = airfield or nil }
    local shape = string.format(airfield and "crater_pavement_%d" or "crater_dirt_%d", width)
    if not airfield and groundCutsEarth(crater, width) then shape = shape .. "_bare" end
    -- dead: the F10 map of a multiplayer client shows every living static a script places, hidden or not
    coalition.addStaticObject(country.id.USA, {
        name = crater.name, type = shape:upper(), shape_name = shape, category = "Fortifications",
        x = x, y = z, heading = heading, hidden = true, dead = true,
    })
    local static = StaticObject.getByName(crater.name)
    local height = static and static:getPoint().y - land.getHeight({ x = x, y = z }) or 0
    if static and height > ROOF then
        static:destroy()
        return note("no crater at %.0f %.0f: on a roof, %.1f m up", x, z, height)
    end
    craters[#craters + 1] = crater
    changed()
    if not restoring then note("%s at %.1f %.1f", shape, x, z) end
    return crater
end

---Place a crater unless something living is in the way or a crater of this size or bigger is there already.
---@param point Vec3 Centre on the ground.
---@param width number Outer width of the rim in metres.
---@param surface number DCS surface type at the centre.
---@param id number Which bomb made it.
---@return nil
local function placeCrater(point, width, surface, id)
    if livingWithin(point, width / 2) then return note("no crater at %.0f %.0f: something living there", point.x, point.z) end
    local smaller = {}
    for _, crater in ipairs(craters) do
        if distance(crater, point) < math.max(crater.width, width) / 2 then
            if crater.width >= width then return end
            smaller[#smaller + 1] = crater
        end
    end
    for _, crater in ipairs(smaller) do removeCrater(crater) end
    local airfield = surface == land.SurfaceType.RUNWAY
    local crater = standCrater(point.x, point.z, width, math.random() * 2 * math.pi, id, airfield)
    trim() -- the crater just placed carries the highest id, so it is the last to go
    if airfield and crater then
        timer.scheduleFunction(function() guarded(removeCrater, crater) end, nil, timer.getTime() + RUNWAY_REPAIR)
    end
end

---Do everything a bomb does where it hit the ground.
---@param typeName string DCS type name of the bomb.
---@param point Vec3 The impact on the ground.
---@return nil
local function impact(typeName, point)
    local bomb = BombCratersBombs[typeName]
    local size = bomb and SIZES[bomb.class]
    if not size then return end
    local surface = land.getSurfaceType({ x = point.x, y = point.z })
    if surface == land.SurfaceType.WATER or surface == land.SurfaceType.SHALLOW_WATER then return end
    local width = bomb.crater and size.width
    -- one id for the whole hit: crater and clearing share it, and the limit pairs them up again with it
    lastId = lastId + 1
    local id = lastId
    guarded(clearCircle, point, size.clear, id)
    if not width then return end
    -- one second later, hidden by the explosion, a vehicle or a house that was hit is gone and no longer in the way
    timer.scheduleFunction(function() guarded(placeCrater, point, width, surface, id) end, nil, timer.getTime() + 1)
end

---Find where a bomb hit the ground after it disappeared.
---@param bomb FallingBomb The bomb as it was last seen.
---@param now number Mission time.
---@return Vec3? point The impact, nil when the bomb burst in the air.
local function findImpact(bomb, now)
    local point, velocity = bomb.point, bomb.velocity
    local height = point.y - land.getHeight({ x = point.x, y = point.z })
    if height < 3 then return onGround(point.x, point.z) end
    local speed = math.max(1, math.sqrt(velocity.x ^ 2 + velocity.y ^ 2 + velocity.z ^ 2))
    local direction = { x = velocity.x / speed, y = velocity.y / speed, z = velocity.z / speed }
    local hit = land.getIP(point, direction, speed * (now - bomb.time) + 1)
    if hit then return onGround(hit.x, hit.z) end
    -- it ended close above the ground: it struck a tree, a roof or a vehicle right below; DCS puts its own crater there
    if height < TREE_TOPS then return onGround(point.x, point.z) end
    note("%s burst %.0f m above the ground", bomb.typeName, height)
end

---Look at one falling bomb.
---@param bomb FallingBomb The bomb.
---@param now number Mission time.
---@return boolean? gone True when it has exploded or disappeared.
local function watch(bomb, now)
    if bomb.weapon:isExist() then
        if now < bomb.look then return end
        bomb.point, bomb.velocity, bomb.time = bomb.weapon:getPoint(), bomb.weapon:getVelocity(), now
        -- high up there is no hurry: no bomb falls faster than 400 m/s
        local height = bomb.point.y - land.getHeight({ x = bomb.point.x, y = bomb.point.z })
        bomb.look = now + math.max(0, height - 300) / 400
        return
    end
    local point = findImpact(bomb, now)
    if point then impact(bomb.typeName, point) end
    return true
end

---Look at all falling bombs, 50 times a second while there are any.
---@param _ any Not used.
---@param now number Mission time.
---@return number? next Mission time of the next look.
local function poll(_, now)
    for i = #falling, 1, -1 do
        local ok, gone = pcall(watch, falling[i], now)
        if not ok then env.error("BombCraters: " .. tostring(gone), false) end
        if gone then table.remove(falling, i) end
    end
    if #falling > 0 then return now + 0.02 end
end

---Follow a bomb that was just released.
---@param weapon Weapon The bomb.
---@return nil
local function follow(weapon)
    -- DCS calls a falling bomb just "Mk_83", while ammunition lists and the bomb table say "weapons.bombs.Mk_83"
    local typeName = weapon:getTypeName()
    if not BombCratersBombs[typeName] then typeName = "weapons.bombs." .. typeName end
    if not BombCratersBombs[typeName] then return end
    local now = timer.getTime()
    falling[#falling + 1] = {
        weapon = weapon, typeName = typeName, point = weapon:getPoint(), velocity = weapon:getVelocity(), time = now, look = now,
    }
    if #falling == 1 then timer.scheduleFunction(poll, nil, now + 0.02) end
end

world.addEventHandler({
    onEvent = function(_, event)
        if event.id == world.event.S_EVENT_SHOT and event.weapon then guarded(follow, event.weapon) end
    end,
})

---One number for the save file.
---@param value number The value.
---@return string text Two decimals.
local function num(value)
    return string.format("%.2f", value)
end

---The whole state as Lua source: craters without the temporary runway ones, and the clearings.
---@return string source A `return { ... }` chunk for the save file.
local function state()
    local out = { "return {", "craters = {" }
    for _, crater in ipairs(craters) do
        if not crater.temporary then
            out[#out + 1] = string.format("{ id = %d, x = %s, z = %s, width = %s, heading = %s },",
                crater.id, num(crater.x), num(crater.z), num(crater.width), num(crater.heading))
        end
    end
    out[#out + 1] = "}, clearings = {"
    for _, clearing in ipairs(clearings) do
        out[#out + 1] = string.format("{ id = %d, x = %s, z = %s, radius = %s },",
            clearing.id, num(clearing.x), num(clearing.z), num(clearing.radius))
    end
    out[#out + 1] = "} }"
    return table.concat(out, "\n")
end

---Put back the state an earlier run of this mission left: the clearings and the craters of a known
---width; save files of 0.2.0 also hold forest damage and cleared places, which this script ignores.
---@param saved table State as written by state(), or an older save file.
---@return nil
local function restore(saved)
    local saved_craters, saved_clearings = saved.craters or {}, saved.clearings or {}
    -- files up to 0.3.1 have no ids; both lists are in order of time and nearly every crater has a
    -- clearing, so number the clearings 1, 2, 3... and give each crater the id of the clearing at the
    -- same place; a crater without such a clearing gets id 0, which makes it the oldest
    local highest = 0
    for _, entry in ipairs(saved_craters) do
        if entry.id and entry.id > highest then highest = entry.id end
    end
    for _, entry in ipairs(saved_clearings) do
        if entry.id and entry.id > highest then highest = entry.id end
    end
    if highest == 0 then
        for n, clearing in ipairs(saved_clearings) do
            clearing.id = n
        end
        for _, crater in ipairs(saved_craters) do
            crater.id = 0
            for _, clearing in ipairs(saved_clearings) do
                if math.abs(crater.x - clearing.x) <= 0.02 and math.abs(crater.z - clearing.z) <= 0.02 then
                    crater.id = clearing.id
                    break
                end
            end
        end
        highest = #saved_clearings
    end
    lastId = highest -- new hits continue above every id of the file
    -- with a limit the lowest ids go here, before any tree is cleared and any crater placed,
    -- so those trees stand again in this very run
    local dropped = 0
    while BombCraters.max > 0 and #saved_craters > BombCraters.max do
        local oldest, at = oldestCrater(saved_craters)
        forgetOldClearings(saved_clearings, oldest.id)
        table.remove(saved_craters, at)
        dropped = dropped + 1
    end
    restoring = true
    for _, clearing in ipairs(saved_clearings) do
        clearCircle({ x = clearing.x, z = clearing.z }, clearing.radius, clearing.id)
    end
    local placed, skipped = 0, 0
    for _, old in ipairs(saved_craters) do
        -- a width this script no longer makes is skipped, its clearing stays; and after a restart bombed houses stand again, so theirs would lie on the roof
        local point = onGround(old.x, old.z)
        if KNOWN_WIDTHS[old.width or 0] and not livingWithin(point, old.width / 2) and standCrater(old.x, old.z, old.width, old.heading, old.id) then
            placed = placed + 1
        else
            skipped = skipped + 1
        end
    end
    restoring = false
    if dropped > 0 then
        changed() -- raise the counter so the hook writes the shortened save back
        note("dropped %d craters over the limit of %d, with their clearings", dropped, BombCraters.max)
    end
    note("restored %d craters, %d skipped, %d clearings", placed, skipped, #clearings)
end

---Empty one list in place, so tables already handed out stay true.
---@param list any[] The list.
---@return nil
local function empty(list)
    for i = #list, 1, -1 do
        list[i] = nil
    end
end

---Remove every crater and forget the clearings. Trees come back only at the next mission start.
---@return nil
local function reset()
    for i = #craters, 1, -1 do
        local static = StaticObject.getByName(craters[i].name)
        if static then static:destroy() end
        table.remove(craters, i)
    end
    empty(clearings)
    changed()
    note("reset by command")
end

---Set the crater limit and take away the oldest craters over it; 0 lifts the limit.
---@param max number The new limit.
---@return nil
local function setMax(max)
    BombCraters.max = max
    trim()
end

BombCraters.impact, BombCraters.craters = impact, craters
BombCraters.clearings, BombCraters.state, BombCraters.reset = clearings, state, reset
BombCraters.setMax = setMax
note("running on %s", tostring(env.mission.theatre))

if type(BombCratersSaved) == "table" then
    guarded(restore, BombCratersSaved)
end
