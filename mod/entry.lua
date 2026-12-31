---Load the crater statics in the DCS plugin context.
declare_plugin("BombCraters", {
    installed = true,
    state = "installed",
    dirName = current_mod_path,
    displayName = "Bomb Craters",
    version = "0.4.0",
    Options = {
        {
            name = "Bomb Craters",
            nameId = "BombCraters",
            dir = "Options",
            CLSID = "{BombCraters options}",
        },
    },
})

---Mount the shape and texture folders so DCS finds the EDMs and the DDS files.
mount_vfs_model_path(current_mod_path .. "/Shapes")
mount_vfs_texture_path(current_mod_path .. "/Textures")
dofile(current_mod_path .. "/Database/db_craters.lua")
plugin_done()