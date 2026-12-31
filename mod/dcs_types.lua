---@meta

---Bomb Craters' own types and the DCS Lua API the mod calls, small and correct on purpose:
---only the members this mod uses. Not packaged with the mod, it is only for Lua language servers.
---The class pattern below is DCS's own: the name is both the global table and the class of its
---instances, because that is how the game's Lua presents these objects to scripts.

---@alias Vec3 { x: number, y: number, z: number }

---@alias DCS_Point { x: number, y: number }

---A DCS object of any category.
---@class Object
Object = {}

---The object is gone: destroyed, removed or out of the world.
---@return boolean exists
function Object:isExist() end
---@return string name Object name as the mission knows it.
function Object:getName() end
---@return number life Life left.
function Object:getLife() end
---@return Vec3 point Centre position.
function Object:getPoint() end
---@return { p: Vec3, x: Vec3, y: Vec3, z: Vec3 } position Position and axis vectors.
function Object:getPosition() end
---@return { box: { min: Vec3, max: Vec3 }?, life: number?, typeName: string? }? desc Static description of what the object is.
function Object:getDesc() end
---@return nil
function Object:destroy() end

---@class Weapon : Object
Weapon = {}

---@return string typeName Resource name of the weapon.
function Weapon:getTypeName() end
---@return Vec3 velocity Velocity in metres per second.
function Weapon:getVelocity() end

---@class Unit : Object
Unit = {}

---@class StaticObject : Object
StaticObject = {}

---Find a live static object by name, nil when it is gone.
---@param name string Name to look up.
---@return StaticObject? object The live object or nil.
function StaticObject.getByName(name) end

---The DCS object categories, argument of world.searchObjects.
---@class ObjectCategories
---@field SCENERY Object?
---@field UNIT Object?
---@field STATIC Object?

---@type ObjectCategories
Object.Category = {}

---@class Land
land = {}

---@class SurfaceTypes
---@field LAND number
---@field SHALLOW_WATER number
---@field WATER number
---@field ROAD number
---@field RUNWAY number
land.SurfaceType = {}

---Terrain height above sea level.
---@param where DCS_Point Place by north x and east y.
---@return number height Metres.
function land.getHeight(where) end

---What kind of surface lies at a place.
---@param where DCS_Point Place by north x and east y.
---@return number surfaceType One of land.SurfaceType.
function land.getSurfaceType(where) end

---First ground point a ray reaches, nil when it reaches none within the distance.
---@param from Vec3 Ray start.
---@param direction Vec3 Ray direction.
---@param max_distance number Metres.
---@return Vec3? point Ground point or nil.
function land.getIP(from, direction, max_distance) end

---@class Timer
timer = {}

---Mission time now.
---@return number seconds
function timer.getTime() end

---Run a function at a mission time; its return value is the time to run again, nil for never.
---@param func fun(params: any, now: number): number?
---@param params any First argument of func.
---@param time number Mission time to run at.
---@param from_sim? boolean Run on the server side too.
---@return number id Schedule number for timer.unscheduleFunction.
function timer.scheduleFunction(func, params, time, from_sim) end

---Cancel a scheduled function.
---@param id number Schedule number.
---@return nil
function timer.unscheduleFunction(id) end

---@class TriggerMisc
trigger = { misc = {} }

---Add a circle zone a trigger action can act on.
---@param params { name: string, x: number, y: number, radius: number, type: number, hidden: boolean, color: number[], properties: any } The zone.
---@return { zoneId: number } zone What DCS made of it.
function trigger.misc.addZone(params) end

---Add a trigger that runs actions while conditions hold.
---@param params { name?: string, actions: string, conditions: string, flag: any, func: string } The trigger.
---@return nil
function trigger.misc.addTrigger(params) end

---@class WorldEvents
world = { event = {} }

world.VolumeType = {}

---Event ids the mod reads.
world.event.S_EVENT_SHOT = 1

---Volume shapes for world.searchObjects.
world.VolumeType.SPHERE = 1

---@class Event
---@field id number world.event id.
---@field initator? Object Who did it.
---@field weapon? Weapon Weapon fired or dropped.
---@field time? number Mission time.

---@class EventHandler
---@field onEvent fun(self: EventHandler, event: Event)

---Remember an event handler; DCS calls it for every event.
---@param handler EventHandler What to call.
---@return nil
function world.addEventHandler(handler) end

---Walk every object of the categories inside a volume through the callback; the callback
---returning false stops the search. Objects are found by their centre.
---@param categories any[] Object categories (Object.Category members) to look through.
---@param volume { id: any, params: { point: Vec3, radius: number } } The volume.
---@param callback fun(object: Object): boolean? What to do with each object.
---@return nil
function world.searchObjects(categories, volume, callback) end

env = { mission = {} }

---What kind of world the mission plays in, e.g. "Caucasus".
env.mission.theatre = ""

---Write a line to dcs.log.
---@param text string The line.
---@param severity? number Severity level.
---@return nil
function env.info(text, severity) end

---Log an error; with false no message box appears.
---@param text string The message.
---@param as_message_box? boolean Pop a message box.
---@return nil
function env.error(text, as_message_box) end

coalition = { air = {}, ground = {}, static = {}, ship = {} }

---Add a static object to the world.
---@param country_id number Country of the object.
---@param params { name: string, type: string, shape_name?: string, category?: string, x: number, y: number, heading?: number, hidden?: boolean, dead?: boolean } What to add.
---@return StaticObject? object The new object.
function coalition.addStaticObject(country_id, params) end

country = { id = {} }

---The countries, by number: country.id.USA and so on.
---@type table<string, number>
country.id = country.id

DCS = {}

---True in the process that hosts the game.
---@return boolean server
function DCS.isServer() end

---True while the game is a multiplayer one.
---@return boolean multiplayer
function DCS.isMultiplayer() end

---Name of the mission running now.
---@return string? name
function DCS.getMissionName() end

---Seconds since DCS started, real time.
---@return number seconds
function DCS.getRealTime() end

---Install the hook callbacks: onSimulationStart, onSimulationFrame, onPlayerTrySendChat and others.
---@param callbacks table<string, fun(...)> Callbacks by event name.
---@return nil
function DCS.setUserCallbacks(callbacks) end

net = {}

---Run Lua in another Lua state of DCS and return what it returned, as text.
---@param state_name string "mission", "world", "holo", "client" or a client id.
---@param code string Lua source.
---@return any result The result, as text.
function net.dostring_in(state_name, code) end

---Information about a player.
---@param player_id number DCS player id.
---@param attribute string What to know, e.g. "ucid", "name", "ping".
---@return any info The answer, as text.
function net.get_player_info(player_id, attribute) end

---Send a private chat line to one player.
---@param text string The message.
---@param player_id number DCS player id.
---@return nil
function net.send_chat_to(text, player_id) end

lfs = {}

---The Saved Games folder of this DCS, with a trailing separator.
---@return string path
function lfs.writedir() end

---Create a folder.
---@param path string Folder path.
---@return number? ok One on success.
---@return string? err Reason.
function lfs.mkdir(path) end

---Remove an empty folder.
---@param path string Folder path.
---@return boolean? ok True on success, nil when the folder is missing or not empty.
---@return string? err Reason.
function lfs.rmdir(path) end

---Ask something about a path.
---@param path string File or folder.
---@param name? string "mode", "size", "modification" or "attributes".
---@return any result The attribute, a table of all of them, or nil when the path is gone.
function lfs.attributes(path, name) end

log = { INFO = 0, WARN = 1, ERROR = 2 }

---Write one line to dcs.log under a module tag.
---@param module string Tag, e.g. "BombCraters".
---@param level number log.INFO, log.WARN or log.ERROR.
---@param ... any The text parts.
---@return nil
function log.write(module, level, ...) end
