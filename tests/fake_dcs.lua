---A fake DCS world for testing mod\Scripts\craters.lua offline: env, timer, land, world, Object,
---trigger, coalition, StaticObject and country, plus a helper that drops a fake bomb.
---Returns one function, fake(options), that makes a fresh world and sets the globals the script uses.
---Options: theatre (env.mission.theatre), height (fun(x, z): number terrain height, flat 0 without),
---surface (fun(x, z): land surface type, LAND without).

---What the fake hands back. Everything the test reads, never the fake's internals.
---@class FakeWorld
---@field clock fun(): number Mission time now.
---@field advance fun(seconds: number) Run due timer functions up to now plus seconds, in time order.
---@field drop fun(o: FakeBombSpec) Release a fake bomb and send its SHOT event.
---@field addObject fun(o: FakeObjectSpec) Add a scenery, unit or static object to the world.
---@field craters fun(): FakeStatic[] The crater statics standing now.
---@field circles fun(): FakeCircle[] The clearing circles the script asked trigger to draw.
---@field circlesAt fun(x: number, z: number, radius: number): number Circles that reach this place.
---@field handlerCount fun(): number World event handlers the script installed.
---@field errors fun(): string[] What env.error caught.
---@field groundHeight fun(x: number, z: number) Terrain height of the fake land.

---A bomb to drop.
---@class FakeBombSpec
---@field type string DCS weapon type name.
---@field x number Metres north at release.
---@field z number Metres east at release.
---@field y number? Metres above sea level at release, 3000 without.
---@field vx? number Metres per second north.
---@field vy? number Metres per second up (negative falls).
---@field vz? number Metres per second east.
---@field ax? number Metres per second squared north, 0 without.
---@field ay? number Metres per second squared up, 0 without.
---@field az? number Metres per second squared east, 0 without.
---@field burst? number Metres above the ground where the bomb dies short of it.
---@field at? number Mission time of release, now without.

---An object to place.
---@class FakeObjectSpec
---@field category "scenery" | "unit" | "static" Which DCS category.
---@field name string Object name.
---@field x number Metres north.
---@field z number Metres east.
---@field y? number Metres above sea level, terrain height without.
---@field life number Current life.
---@field w? number Box width across in metres, a point without.
---@field l? number Box length along in metres, a point without.
---@field roof? number Height of the roof in metres: a static placed on this building lies up there.
---@field dieAt? number Mission time the object stops existing.
---@field static? boolean True for crater statics, so they are not counted as restorations.

---One crater static of the fake world.
---@class FakeStatic
---@field name string Static name.
---@field shape string shape_name the script asked for.
---@field type string object type the script asked for.
---@field x number Metres north.
---@field z number Metres east.
---@field heading number Which way the script turned it, radians.
---@field dead boolean? True when the script placed it dead.
---@field exists boolean False once destroyed.

---One clearing circle the script drew.
---@class FakeCircle
---@field x number Metres north.
---@field z number Metres east.
---@field radius number Metres.

---One place a clearing circle may go near: its centre and radius.
---@class FakeCircleRef
---@field x number Metres north.
---@field z number Metres east.
---@field radius number Metres.

---Flat distance between two places given as components.
---@param ax number One north.
---@param az number One east.
---@param bx number The other north.
---@param bz number The other east.
---@return number metres
local function planar(ax, az, bx, bz)
    return math.sqrt((ax - bx) ^ 2 + (az - bz) ^ 2)
end

---Make the fake world and set the globals.
---@param options? { theatre: string?, height: fun(x: number, z: number)?, surface: fun(x: number, z: number)? }
---@return FakeWorld world The fake and its handles.
return function(options)
    options = options or {}

    ---Mission time of the fake clock.
    local clock = 0

    ---Queued timer calls in no special order.
    local queue = {}

    ---Queue number the next scheduleFunction answers.
    local nextId = 0

    ---Fake objects by name, each with a category and a state.
    ---@type table<string, any>
    local objects = {}

    ---Crater statics in creation order, entries die in place.
    ---@type FakeStatic[]
    local crater_list = {}

    ---Clearing circles the script drew, in order.
    ---@type FakeCircle[]
    local circle_list = {}

    ---Zones the script made, by their ids.
    local zones = {}
    ---World event handlers the script installed.
    local handlers = {}

    ---What env.error caught.
    ---@type string[]
    local errors = {}

    ---Terrain height of the fake land.
    local function ground(x, z)
        return options.height and options.height(x, z) or 0
    end

    ---Run one timer call the way DCS does: clock at its time first, then reschedule on a returned time.
    ---@param item { id: number, at: number, fn: function, params: any } One queue entry.
    ---@return nil
    local function run_due(item)
        clock = item.at
        local fn = item.fn
        item.fn = nil
        local next_at = fn(item.params, item.at)
        if type(next_at) == "number" then
            nextId = nextId + 1
            queue[#queue + 1] = { id = nextId, at = next_at, fn = fn, params = item.params }
        end
    end

    timer = {
        ---Mission time now.
        ---@return number seconds
        getTime = function()
            return clock
        end,
        ---Queue a function for a mission time.
        ---@param fn function What to run.
        ---@param params any Its first argument.
        ---@param at number Mission time to run it at.
        ---@return number id The queue number.
        scheduleFunction = function(fn, params, at)
            nextId = nextId + 1
            queue[#queue + 1] = { id = nextId, at = at, fn = fn, params = params }
            return nextId
        end,
        ---Unqueue a function by its number.
        ---@param id number The queue number.
        ---@return nil
        unscheduleFunction = function(id)
            for i = #queue, 1, -1 do
                if queue[i].fn and queue[i].id == id then
                    table.remove(queue, i)
                    return
                end
            end
        end,
    }

    ---Run every timer call due by a mission time, in time order; reschedule on a returned time.
    ---@param until_time number Mission time to run to.
    ---@return nil
    local function run_to(until_time)
        while true do
            ---@type { id: number, at: number, fn: function, params: any }?
            local next_item = nil
            for _, item in ipairs(queue) do
                if item.fn and item.at <= until_time and (next_item == nil or item.at < next_item.at) then
                    next_item = item
                end
            end
            if next_item == nil then
                break
            end
            run_due(next_item)
        end
        clock = until_time
    end

    ---Release a fake bomb: straight (or gravity-bent) path, gone at the ground or a burst height.
    ---@param spec FakeBombSpec Where, how fast and what kind.
    ---@return nil
    local function drop(spec)
        local x0, y0, z0 = spec.x, spec.y or 3000, spec.z
        local vx, vy, vz = spec.vx or 0, spec.vy or -150, spec.vz or 0
        local ax, ay, az = spec.ax or 0, spec.ay or 0, spec.az or 0
        local t0 = spec.at or clock

        ---North position at mission time.
        local function px(t)
            return x0 + vx * t + 0.5 * ax * t * t
        end

        ---Height above sea level at mission time.
        local function py(t)
            return y0 + vy * t + 0.5 * ay * t * t
        end

        ---East position at mission time.
        local function pz(t)
            return z0 + vz * t + 0.5 * az * t * t
        end

        -- find the moment the bomb reaches its burst height above the ground or the ground itself
        local limit = ground(x0, z0) + (spec.burst or 0)
        local hit = nil
        local steps = 4000
        local span = 120
        for step = 0, steps do
            local t = step * span / steps
            if py(t) <= limit then
                local lo = (step - 1) * span / steps
                for refine = 1, 40 do
                    local mid = (lo + t) / 2
                    if py(mid) <= limit then
                        t = mid
                    else
                        lo = mid
                    end
                end
                hit = t
                break
            end
        end

        ---@type any
        local weapon = {}
        local alive_from, alive_to = t0, t0 + (hit or span)

        function weapon:getTypeName()
            return spec.type
        end
        function weapon:isExist()
            return clock >= alive_from and clock < alive_to
        end
        function weapon:getPoint()
            local t = math.min(math.max(clock, alive_from), alive_to) - t0
            return { x = px(t), y = py(t), z = pz(t) }
        end
        function weapon:getVelocity()
            local t = math.min(math.max(clock, alive_from), alive_to) - t0
            return { x = vx + ax * t, y = vy + ay * t, z = vz + az * t }
        end

        ---Send the SHOT event the script follows.
        ---@return nil
        local function fire()
            for _, handler in ipairs(handlers) do
                handler:onEvent({ id = world.event.S_EVENT_SHOT, weapon = weapon, time = clock })
            end
        end

        if t0 > clock then
            timer.scheduleFunction(fire, nil, t0)
        else
            fire()
        end
    end

    ---Add a fake object with a box, life and an optional death time.
    ---@param spec FakeObjectSpec What to add.
    ---@return nil
    local function addObject(spec)
        local half_l, half_w = (spec.l or 0) / 2, (spec.w or 0) / 2
        ---@type any
        local object = {}
        local exists = true

        ---@return boolean
        function object:isExist()
            return exists and (spec.dieAt == nil or clock < spec.dieAt)
        end
        function object:getName()
            return spec.name
        end
        function object:getLife()
            return spec.life
        end
        function object:destroy()
            exists = false
        end
        function object:getPoint()
            return { x = spec.x, y = spec.y or ground(spec.x, spec.z), z = spec.z }
        end
        function object:getPosition()
            local point = object:getPoint()
            return { p = point, x = { x = 1, y = 0, z = 0 }, z = { x = 0, y = 0, z = 1 } }
        end
        function object:getDesc()
            if half_l == 0 and half_w == 0 then
                return { life = spec.life }
            end
            return {
                life = spec.life,
                box = {
                    min = { x = -half_l, y = -2, z = -half_w },
                    max = { x = half_l, y = 50, z = half_w },
                },
            }
        end
        ---Height at which this object carries a static placed here, 0 beside it.
        ---@param x number Metres north.
        ---@param z number Metres east.
        ---@return number height
        function object:roofAt(x, z)
            local on = spec.roof and object:isExist() and math.abs(x - spec.x) <= half_l and math.abs(z - spec.z) <= half_w
            return on and spec.roof or 0
        end
        object.category = spec.category
        object.static = spec.static
        objects[spec.name] = object
    end

    env = {
        mission = { theatre = options.theatre or "Caucasus" },
        info = function()
        end,
        error = function(text)
            errors[#errors + 1] = tostring(text)
        end,
    }

    land = {
        SurfaceType = { LAND = 1, SHALLOW_WATER = 2, WATER = 3, ROAD = 4, RUNWAY = 5 },
        ---@param where { x: number, y: number } Place by north and east.
        ---@return number height Metres above sea level.
        getHeight = function(where)
            return ground(where.x, where.y)
        end,
        ---@param where { x: number, y: number } Place by north and east.
        ---@return number type Surface type.
        getSurfaceType = function(where)
            return options.surface and options.surface(where.x, where.y) or land.SurfaceType.LAND
        end,
        ---Step along a ray and report where it first reaches the ground, nil when it does not.
        ---@param from { x: number, y: number, z: number } Ray start.
        ---@param dir { x: number, y: number, z: number } Ray direction.
        ---@param max_distance number Metres.
        ---@return { x: number, y: number, z: number }? hit Ground point or nil.
        getIP = function(from, dir, max_distance)
            local length = math.sqrt(dir.x ^ 2 + dir.y ^ 2 + dir.z ^ 2)
            if length == 0 then
                return nil
            end
            local ux, uy, uz = dir.x / length, dir.y / length, dir.z / length
            local walked = 0
            while walked <= max_distance do
                local x, y, z = from.x + ux * walked, from.y + uy * walked, from.z + uz * walked
                if y <= ground(x, z) then
                    return { x = x, y = y, z = z }
                end
                walked = walked + 0.05
            end
            return nil
        end,
    }

    world = {
        event = { S_EVENT_SHOT = 1 },
        ---@param handler { onEvent: fun(self: any, event: any) } Handler to remember.
        ---@return nil
        addEventHandler = function(handler)
            handlers[#handlers + 1] = handler
        end,
        ---Walk fake objects of these categories through a sphere, stop when the callback returns false.
        ---@param categories any[] Categories to look through.
        ---@param volume { id: any, params: { point: any, radius: number } } The sphere.
        ---@param callback fun(object: any): boolean? What to do with each object.
        ---@return nil
        searchObjects = function(categories, volume, callback)
            local radius = volume.params.radius
            local point = volume.params.point
            for _, object in pairs(objects) do
                local wanted = false
                for _, category in ipairs(categories) do
                    if object.category == category then
                        wanted = true
                    end
                end
                if wanted and object:isExist() then
                    local at = object:getPoint()
                    if planar(at.x, at.z, point.x, point.z) <= radius then
                        if callback(object) == false then
                            return
                        end
                    end
                end
            end
        end,
    }
    world.VolumeType = { SPHERE = 1 }

    Object = { Category = { SCENERY = "scenery", UNIT = "unit", STATIC = "static" } }


    trigger = {
        misc = {
            ---Make a clearing zone and keep its shape.
            ---@param params { name: string, x: number, y: number, radius: number } The zone the script draws.
            ---@return { zoneId: number } what DCS answers.
            addZone = function(params)
                local id = #zones + 1
                zones[id] = { x = params.x, z = params.y, radius = params.radius }
                return { zoneId = id }
            end,
            ---Record the clearing circle a trigger action takes out of the zone it names.
            ---@param params { actions: string } The trigger with an a_remove_scene_objects(zoneId, 1) action.
            ---@return nil
            addTrigger = function(params)
                local id = tonumber(params.actions:match("a_remove_scene_objects%((%d+)"))
                local zone = id and zones[id]
                if zone then
                    circle_list[#circle_list + 1] = { x = zone.x, z = zone.z, radius = zone.radius }
                end
            end,
        },
    }

    country = { id = { USA = 1 } }

    ---@param static_country number Country of the static.
    ---@param params { name: string, type: string, shape_name: string, x: number, y: number, dead: boolean? } The static the script asks for.
    ---@return any The new static object.
    coalition = {
        addStaticObject = function(static_country, params)
            local record = {
                name = params.name, shape = params.shape_name, type = params.type, x = params.x, z = params.y,
                heading = params.heading, dead = params.dead, exists = true,
            }
            crater_list[#crater_list + 1] = record
            local height = 0
            for _, object in pairs(objects) do height = math.max(height, object:roofAt(params.x, params.y)) end
            addObject({ category = "static", name = params.name, x = params.x, z = params.y, y = ground(params.x, params.y) + height, life = 1, static = true })
            return objects[params.name]
        end,
    }

    StaticObject = {
        ---@param name string Name to look up.
        ---@return any? object The live object, nil when gone.
        getByName = function(name)
            local object = objects[name]
            if object == nil or not object:isExist() then
                return nil
            end
            return object
        end,
    }

    ---All crater statics of this world that still exist, restorations from a saved state included.
    ---@return FakeStatic[] craters Standing crater statics.
    local function liveCraters()
        local standing = {}
        for _, record in ipairs(crater_list) do
            local object = objects[record.name]
            if object ~= nil and object:isExist() and object.static then
                standing[#standing + 1] = record
            end
        end
        return standing
    end

    ---How many clearing circles lie at a place with a radius.
    ---@param x number Metres north.
    ---@param z number Metres east.
    ---@param radius number Metres.
    ---@return integer count Circles found.
    local function circlesAt(x, z, radius)
        local found = 0
        for _, circle in ipairs(circle_list) do
            if planar(circle.x, circle.z, x, z) < 0.01 and math.abs(circle.radius - radius) < 0.01 then
                found = found + 1
            end
        end
        return found
    end

    ---Whether a circle covers a place: centre within its radius plus a metre.
    ---@param circle FakeCircle One clearing circle.
    ---@param x number Metres north.
    ---@param z number Metres east.
    ---@param radius number The radius the circle should have had.
    ---@return boolean covers
    local function covers(circle, x, z, radius)
        return planar(circle.x, circle.z, x, z) <= radius + 1 and math.abs(circle.radius - radius) < 0.01
    end

    return {
        clock = function()
            return clock
        end,
        advance = function(seconds)
            run_to(clock + seconds)
        end,
        drop = drop,
        addObject = addObject,
        craters = liveCraters,
        circles = function()
            return circle_list
        end,
        circlesAt = circlesAt,
        covers = covers,
        handlerCount = function()
            return #handlers
        end,
        errors = function()
            return errors
        end,
        groundHeight = ground,
    }
end
