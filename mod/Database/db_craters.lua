---Register the crater static types: dirt 12, 18 and 24 m with and without the thrown earth, and pavement
---12, 18 and 24 m. The names are capital letters of the shape names.

---Register a stationary surface crater type, patterned on the rough crater test static.
---Its life is so high that later bombs can't kill it: a dead crater stays drawn, but no longer exists for scripts.
---@param name string DCS static type name.
---@param label string Mission Editor display label.
---@param shape string EDM basename without extension.
---@return nil
local function add_static(name, label, shape)
    add_surface_unit({
        Name = name,
        DisplayName = label,
        ShapeName = shape,
        Life = 1000000,
        Rate = 1,
        positioning = "BYNORMAL",
        isPutToWater = false,
        mapclasskey = "P0091000076",
        attribute = {wsType_Static, wsType_Standing},
        category = "Fortification",
        shape_table_data = {{
            file = shape,
            life = 1000000,
            username = name,
            desrt = "self",
            classname = "lLandVehicle",
            positioning = "BYNORMAL",
        }},
    })
    GT = nil
end

add_static("CRATER_DIRT_12", "12 m dirt crater", "crater_dirt_12")

add_static("CRATER_DIRT_12_BARE", "12 m dirt crater, no thrown dirt", "crater_dirt_12_bare")

add_static("CRATER_DIRT_18", "18 m dirt crater", "crater_dirt_18")

add_static("CRATER_DIRT_18_BARE", "18 m dirt crater, no thrown dirt", "crater_dirt_18_bare")

add_static("CRATER_DIRT_24", "24 m dirt crater", "crater_dirt_24")

add_static("CRATER_DIRT_24_BARE", "24 m dirt crater, no thrown dirt", "crater_dirt_24_bare")

add_static("CRATER_PAVEMENT_12", "12 m pavement crater", "crater_pavement_12")

add_static("CRATER_PAVEMENT_18", "18 m pavement crater", "crater_pavement_18")

add_static("CRATER_PAVEMENT_24", "24 m pavement crater", "crater_pavement_24")
