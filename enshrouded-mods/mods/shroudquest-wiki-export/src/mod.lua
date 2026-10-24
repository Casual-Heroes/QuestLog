if not loader.features.export then
    error("ShroudQuest Wiki Export requires EML's export capability")
end

-- This release is an intentional full icon-render capture. Most weapons,
-- armour, ammunition, consumables, and materials use RenderModel-backed
-- inventory icons rather than standalone UiTexture PNGs. Export their model
-- blobs and material textures so the offline renderer can create the exact
-- game icons instead of substituting unrelated artwork.
local EXPORT_RENDER_PAYLOADS = true

local function checkpoint(stage)
    print("[ShroudQuest Wiki Export] checkpoint=" .. stage)
end

local function csv(value)
    local text = tostring(value or "")
    return '"' .. text:gsub('"', '""'):gsub("\r", " "):gsub("\n", " ") .. '"'
end

local function row(values, column_count)
    local output = {}
    -- `ipairs` stops at the first nil value. Export records are sparse, so
    -- using it silently truncated every column after the first optional field.
    -- Walk the schema width instead so missing values become empty CSV cells
    -- and later stable-reference columns remain aligned with their headers.
    for index = 1, column_count do
        table.insert(output, csv(values[index]))
    end
    return table.concat(output, ",")
end

local function write_csv(path, header, rows)
    local output = { table.concat(header, ",") }
    for _, values in ipairs(rows) do
        table.insert(output, row(values, #header))
    end
    io.export("shroudquest-wiki/" .. path, table.concat(output, "\n") .. "\n")
end

local function get_translations()
    local collection_type = "keen::LocaTagCollectionResource"
    checkpoint("localization-resource-list")
    local resources = game.assets.get_resources_by_type(collection_type)
    if #resources == 0 then
        collection_type = "keen::ds::LocaTagCollectionResource"
        resources = game.assets.get_resources_by_type(collection_type)
    end
    if #resources == 0 then
        return {}
    end
    checkpoint("localization-resource-data")
    local localization = resources[1].data
    -- Localization content is stored as a ResourceContentReference. Pass its
    -- ContentHash directly to get_content; converting a missing/invalid value
    -- with from_content_hash causes EML's Rust bridge to abort the process.
    local content_reference = localization.keenglishData
    for _, language in ipairs(localization.languages or {}) do
        if tostring(language.language) == "En_Us" then
            content_reference = language.data
            break
        end
    end
    checkpoint("localization-content-reference")
    if not content_reference or not content_reference.hash then
        checkpoint("localization-content-missing")
        return {}
    end
    checkpoint("localization-content-read")
    local content = game.assets.get_content(content_reference.hash)
    if not content then
        checkpoint("localization-content-unavailable")
        return {}
    end
    local buffer = content:read_data()
    local data_type = collection_type == "keen::LocaTagCollectionResource"
        and "keen::LocaTagCollectionResourceData"
        or "keen::ds::LocaTagCollectionResourceData"
    checkpoint("localization-content-decode")
    local data = buffer:read_resource(data_type)
    checkpoint("localization-dictionary")
    local translations = {}
    for _, tag in ipairs(data.tags or {}) do
        translations[tag.id.value] = tag.text
    end
    return translations
end

checkpoint("localization-start")
local translations = get_translations()
checkpoint("localization-complete")
local translation_count = 0
for _ in pairs(translations) do
    translation_count = translation_count + 1
end

local resource_type_counts = {}
local resources_by_guid = {}
checkpoint("resource-index-start")
for _, resource in ipairs(game.assets.get_all_resources()) do
    local type_name = resource.type.qualified_name
    resource_type_counts[type_name] = (resource_type_counts[type_name] or 0) + 1
    local guid_key = tostring(resource.guid or "")
    if guid_key ~= "" then
        resources_by_guid[guid_key] = resources_by_guid[guid_key] or {}
        table.insert(resources_by_guid[guid_key], resource)
    end
end
checkpoint("resource-index-complete")
local resource_type_rows = {}
for type_name, count in pairs(resource_type_counts) do
    table.insert(resource_type_rows, { type_name, count })
end
table.sort(resource_type_rows, function(left, right) return left[1] < right[1] end)
write_csv("resource-types.csv", { "resource_type", "count" }, resource_type_rows)

local function resources_for(primary_type, server_type)
    local resources = game.assets.get_resources_by_type(primary_type)
    if #resources == 0 and server_type then
        resources = game.assets.get_resources_by_type(server_type)
    end
    return resources
end

local function localized(reference, fallback)
    if reference ~= nil then
        local value = translations[game.guid.hash(reference)]
        if value and value ~= "" then
            return value
        end
    end
    return fallback or ""
end

local function hash_localized(value, fallback)
    if value ~= nil then
        local key = value.value or value
        local text = translations[key]
        if text and text ~= "" then
            return text
        end
    end
    return fallback or ""
end

local item_rows = {}
local item_icon_sources = {}
local skill_icon_source_rows = {}
local item_icon_source_rows = {}
local item_icon_model_candidate_rows = {}
local item_icon_entity_candidate_rows = {}
local item_resources = {}
local seen_item_resources = {}

local ZERO_GUID = "00000000-0000-0000-0000-000000000000"

local function reference_present(value)
    local text = tostring(value or "")
    return text ~= "" and text ~= ZERO_GUID
end

local function safe_guid(value)
    return tostring(value or ""):gsub("[^0-9A-Fa-f%-]", "")
end

local function icon_source_kind(data)
    if reference_present(data.iconImage) then
        return "static_image"
    end
    if reference_present(data.iconModel) then
        return "render_model"
    end
    local equipment = data.equipment
    if equipment then
        if reference_present(equipment.visualModel) then
            return "derived_model"
        end
        if equipment.equipmentEntityModelSetup
            and reference_present(equipment.equipmentEntityModelSetup.model) then
            return "derived_model"
        end
        for _, visual in ipairs(equipment.visualModels or {}) do
            if reference_present(visual.model) then
                return "derived_model"
            end
        end
    end
    for _, override in ipairs(data.overridePickupModels or {}) do
        if reference_present(override.model) then
            return "derived_model"
        end
    end
    if reference_present(data.overridePickupEntity)
        or reference_present(data.pidEntity)
        or (equipment and (
            reference_present(equipment.visualEntity)
            or reference_present(equipment.placedEntity)
            or reference_present(equipment.voxelBlueprintConfig)
        )) then
        return "entity_or_voxel"
    end
    return "unresolved"
end

local function add_model_candidate(item_guid, role, position, model_ref)
    if reference_present(model_ref) then
        table.insert(item_icon_model_candidate_rows, {
            item_guid, role, position or 0, model_ref,
        })
    end
end

local function add_entity_candidate(item_guid, role, entity_ref)
    if reference_present(entity_ref) then
        table.insert(item_icon_entity_candidate_rows, {
            item_guid, role, entity_ref,
        })
    end
end

-- ItemRegistryResource is not a complete catalogue. Some ordinary player
-- items (including Plant Fibre in build 1265863) exist as ItemInfo resources
-- without an entry in itemRefs. Enumerate every ItemInfo first, then union in
-- registry references for compatibility with archives where type enumeration
-- is incomplete.
local function add_item_resource(resource)
    if not resource then
        return
    end
    local key = tostring(resource.guid or "") .. ":" .. tostring(resource.part or "")
    if not seen_item_resources[key] then
        seen_item_resources[key] = true
        table.insert(item_resources, resource)
    end
end

for _, resource in ipairs(resources_for("keen::ItemInfo", "keen::ds::ItemInfo")) do
    add_item_resource(resource)
end

-- SkillTreeResource contains the compiled, player-facing tree used by the
-- game. Keep the node coordinates and links intact: the website must render
-- the real constellation rather than arranging skills into invented rings.
local function skill_value_text(values, field)
    local output = {}
    for _, value in ipairs(values or {}) do
        local selected = value and value[field]
        if selected ~= nil then
            local value_ok, nested = pcall(function() return selected.value end)
            if value_ok and nested ~= nil then selected = nested end
            table.insert(output, tostring(selected))
        else
            table.insert(output, "")
        end
    end
    return table.concat(output, "|")
end

local function scalar(value)
    if value == nil then return "" end
    local value_ok, nested = pcall(function() return value.value end)
    if value_ok and nested ~= nil then return nested end
    return value
end

local skill_rows = {}
local skill_link_rows = {}
local skill_configuration_rows = {}
local skill_configuration_value_rows = {}
checkpoint("skill-tree-export-start")
local skill_tree_resources = game.assets.get_resources_by_type("keen::SkillTreeResource")
for _, resource in ipairs(skill_tree_resources) do
    for _, skill in ipairs(resource.data.nodes or {}) do
        local skill_id = skill.id and skill.id.value
        local inactive_icon_ref = skill.iconInactive and skill.iconInactive.image or ""
        local active_icon_ref = skill.iconActive and skill.iconActive.image or ""
        table.insert(skill_rows, {
            resource.guid, skill_id,
            hash_localized(skill.name, ""), hash_localized(skill.description, ""),
            hash_localized(skill.perLevelEffectDescription, ""),
            skill.type, skill.classAlignment, skill.costs, skill.maxLevel,
            skill.levelIndex,
            skill.uiPosition and skill.uiPosition.x or "",
            skill.uiPosition and skill.uiPosition.y or "",
            inactive_icon_ref, active_icon_ref,
            skill.activeSkillUnlockRef,
            skill.activeSkillUnlock and skill.activeSkillUnlock.value,
            skill_value_text(skill.uiValues, "locaId"),
            skill_value_text(skill.uiValues, "value"),
            skill_value_text(skill.uiValues, "valueFormat"),
            skill_value_text(skill.uiValues, "isSigned"),
        })
        for _, icon_source in ipairs({
            { "inactive", inactive_icon_ref }, { "active", active_icon_ref },
        }) do
            if reference_present(icon_source[2]) then
                table.insert(skill_icon_source_rows, {
                    resource.guid, skill_id, icon_source[1], icon_source[2],
                })
                table.insert(item_icon_sources, {
                    item_guid = "skill:" .. tostring(skill_id) .. ":" .. icon_source[1],
                    icon_ref = icon_source[2],
                })
            end
        end
    end
    for _, link in ipairs(resource.data.links or {}) do
        table.insert(skill_link_rows, {
            resource.guid,
            link.id and link.id.value,
            link.sourceNode and link.sourceNode.value,
            link.targetNode and link.targetNode.value,
            link.isBidirectional,
        })
    end
end
checkpoint("skill-tree-export-complete")
checkpoint("skill-configuration-export-start")
local function add_skill_configuration_values(tree_guid, skill_id, group_name, values)
    for index, variant in ipairs(values or {}) do
        local type_ok, variant_type = pcall(function() return variant.type end)
        local json_ok, value_json = pcall(function() return variant.json end)
        local status = "exported"
        local error_text = ""
        if not type_ok then
            status = "type_error"
            error_text = tostring(variant_type or "")
            variant_type = ""
        elseif not json_ok or value_json == nil then
            status = "value_unavailable"
            error_text = tostring(value_json or "")
            value_json = ""
        end
        table.insert(skill_configuration_value_rows, {
            tree_guid, skill_id, group_name, index, variant_type or "",
            value_json or "", status, error_text,
        })
    end
end
for _, resource in ipairs(skill_tree_resources) do
    for _, skill in ipairs(resource.data.nodes or {}) do
        -- Retain the original inventory/count record for compatibility, then
        -- ask the patched EML bridge for a fallible JSON representation of
        -- each concrete Rust-backed Variant. Stock EML reports the new field
        -- as unavailable instead of changing the rest of the export.
        local configurations = skill.configValues
        table.insert(skill_configuration_rows, {
            resource.guid, skill.id and skill.id.value,
            configurations and #((configurations.simple) or {}) or 0,
            configurations and #((configurations.scaled) or {}) or 0,
            configurations and tostring(configurations) or "",
        })
        if configurations then
            add_skill_configuration_values(
                resource.guid, skill.id and skill.id.value, "simple",
                configurations.simple
            )
            add_skill_configuration_values(
                resource.guid, skill.id and skill.id.value, "scaled",
                configurations.scaled
            )
        end
    end
end
checkpoint("skill-configuration-export-complete")
write_csv("skills.csv", {
    "tree_guid", "skill_id", "name", "description", "per_level_description",
    "node_type", "class_type", "cost", "max_level", "level_index",
    "position_x", "position_y", "inactive_icon_ref", "active_icon_ref",
    "active_item_ref", "active_item_id", "ui_value_localizations", "ui_values",
    "ui_value_formats", "ui_value_signed",
}, skill_rows)
write_csv("skill-links.csv", {
    "tree_guid", "link_id", "source_skill_id", "target_skill_id", "bidirectional",
}, skill_link_rows)
write_csv("skill-icon-sources.csv", {
    "tree_guid", "skill_id", "state", "icon_ref",
}, skill_icon_source_rows)
write_csv("skill-configurations.csv", {
    "tree_guid", "skill_id", "simple_count", "scaled_count", "opaque_value",
}, skill_configuration_rows)
write_csv("skill-configuration-values.csv", {
    "tree_guid", "skill_id", "group", "position", "variant_type",
    "value_json", "status", "error",
}, skill_configuration_value_rows)

local item_registry_resources = resources_for(
    "keen::ItemRegistryResource", "keen::ds::ItemRegistryResource"
)
if #item_registry_resources > 0 then
    local item_registry = item_registry_resources[1].data
    for _, item_ref in ipairs(item_registry.itemRefs or {}) do
        local resource = game.assets.get_resource(item_ref, "keen::ItemInfo")
        if not resource then
            resource = game.assets.get_resource(item_ref, "keen::ds::ItemInfo")
        end
        add_item_resource(resource)
    end
end


table.sort(item_resources, function(left, right)
    local left_data = left.data or {}
    local right_data = right.data or {}
    return tostring(left_data.debugName or left.guid)
        < tostring(right_data.debugName or right.guid)
end)

for _, resource in ipairs(item_resources) do
    if resource then
        local data = resource.data
        local level = data.itemLevelRange
        table.insert(item_rows, {
            resource.guid, resource.part, data.itemId and data.itemId.value,
            localized(data.name, data.debugName), localized(data.caption, ""),
            localized(data.description, ""), localized(data.lore, ""),
            localized(data.acquisitionHint, ""), data.debugName,
            data.category, data.rarity, data.generateRarity,
            level and level.minLevel, level and level.maxLevel,
            data.maxStackSize, data.ammunitionType, data.itemClassAlignment,
            data.weaponCategoryReference, data.equipment and data.equipment.slot,
            data.damageSetup and data.damageSetup.isSet,
            data.damageSetup and data.damageSetup.dmgMod,
            data.damageSetup and data.damageSetup.speedMod,
            data.armorSetup and data.armorSetup.isSet,
            data.armorSetup and data.armorSetup.distribution,
            data.blockSetup and data.blockSetup.isSet,
            data.blockSetup and data.blockSetup.quality,
            data.comfortSetup and data.comfortSetup.comfort,
            data.equipment and data.equipment.placedEntity,
            data.equipment and data.equipment.voxelBlueprintConfig,
            data.iconImage, data.iconModel, data.iconScene,
            data.iconRenderOffset, data.iconRenderCookingScale,
            data.iconRenderGlobalScale, data.overrideSceneExposure,
            data.fitToItemModelBoundingBox, icon_source_kind(data),
        })
        table.insert(item_icon_source_rows, {
            resource.guid, resource.part, data.itemId and data.itemId.value,
            localized(data.name, data.debugName), data.debugName, data.category,
            icon_source_kind(data), data.iconImage, data.iconModel, data.iconScene,
            data.iconRenderOffset, data.iconRenderCookingScale,
            data.iconRenderGlobalScale, data.overrideSceneExposure,
            data.fitToItemModelBoundingBox,
        })
        add_model_candidate(resource.guid, "icon_model", 0, data.iconModel)
        for position, override in ipairs(data.overridePickupModels or {}) do
            add_model_candidate(
                resource.guid, "pickup_model_override", position, override.model
            )
        end
        local equipment = data.equipment
        if equipment then
            add_model_candidate(
                resource.guid, "equipment_visual_model", 0, equipment.visualModel
            )
            for position, visual in ipairs(equipment.visualModels or {}) do
                add_model_candidate(
                    resource.guid, "equipment_visual_model_variant", position,
                    visual.model
                )
            end
            add_model_candidate(
                resource.guid, "equipment_entity_model", 0,
                equipment.equipmentEntityModelSetup
                    and equipment.equipmentEntityModelSetup.model
            )
            add_entity_candidate(
                resource.guid, "equipment_visual_entity", equipment.visualEntity
            )
            add_entity_candidate(
                resource.guid, "placed_entity", equipment.placedEntity
            )
            add_entity_candidate(
                resource.guid, "voxel_blueprint", equipment.voxelBlueprintConfig
            )
        end
        add_entity_candidate(
            resource.guid, "pickup_entity_override", data.overridePickupEntity
        )
        add_entity_candidate(resource.guid, "pid_entity", data.pidEntity)
        if reference_present(data.iconImage) then
            table.insert(item_icon_sources, {
                item_guid = resource.guid,
                icon_ref = data.iconImage,
            })
        end
    end
end
write_csv("items.csv", {
    "guid", "part", "item_id", "name", "caption", "description", "lore",
    "acquisition_hint", "debug_name", "category", "rarity", "generate_rarity",
    "min_level", "max_level", "max_stack", "ammunition_type", "class_alignment",
    "weapon_category_ref", "equipment_slot", "has_damage", "damage_modifier",
    "speed_modifier", "has_armor", "armor_distribution", "has_block",
    "block_quality", "comfort", "placed_entity_ref", "voxel_blueprint_ref",
    "icon_ref", "icon_model_ref", "icon_scene_ref", "icon_render_offset",
    "icon_render_cooking_scale", "icon_render_global_scale",
    "override_scene_exposure", "fit_to_model_bounds", "icon_source_kind",
}, item_rows)
write_csv("item-icon-sources.csv", {
    "item_guid", "part", "item_id", "name", "debug_name", "category",
    "source_kind", "icon_image_ref", "icon_model_ref", "icon_scene_ref",
    "icon_render_offset", "icon_render_cooking_scale",
    "icon_render_global_scale", "override_scene_exposure",
    "fit_to_model_bounds",
}, item_icon_source_rows)
write_csv("item-icon-model-candidates.csv", {
    "item_guid", "role", "position", "model_ref",
}, item_icon_model_candidate_rows)
write_csv("item-icon-entity-candidates.csv", {
    "item_guid", "role", "entity_ref",
}, item_icon_entity_candidate_rows)

-- Model-backed inventory icons are rendered by the game from a compiled
-- RenderModel plus ItemIconScene camera/lighting settings. EML cannot render
-- those scenes in export mode, but it can expose the complete stable-reference
-- map and compiled model descriptors required by the offline renderer.
local render_model_rows = {}
local render_model_mesh_rows = {}
local render_model_material_rows = {}
local render_model_count = 0
local seen_render_models = {}
local render_material_sources = {}
local exported_model_data_count = 0
checkpoint("icon-model-index-start")
for _, source in ipairs(item_icon_model_candidate_rows) do
    local item_guid = source[1]
    local model_ref = source[4]
    if reference_present(model_ref) then
        local model_key = tostring(model_ref)
        if not seen_render_models[model_key] then
            seen_render_models[model_key] = true
            local parts = game.assets.get_resource_parts(model_ref, "keen::RenderModel")
            local model_resource = parts[1]
            local model = model_resource and model_resource.data or nil
            local content = nil
            local content_hash = model and model.renderData and model.renderData.hash or nil
            if EXPORT_RENDER_PAYLOADS and content_hash ~= nil then
                local ok, result = pcall(function()
                    return game.assets.get_content(content_hash)
                end)
                if ok then
                    content = result
                end
            end
            table.insert(render_model_rows, {
                item_guid, model_ref,
                model_resource and model_resource.guid or "",
                #parts, model and model.debugName or "",
                model and model.boundingBox or "",
                model and model.boundingSphere or "",
                model and model.positionScale or "",
                model and model.positionOffset or "",
                model and model.globalScale or "",
                model and #((model.materials) or {}) or 0,
                model and #((model.meshes) or {}) or 0,
                model and #((model.lods) or {}) or 0,
                content_hash or "", content and content.size or "",
                model and model.indexData or "",
                model and model.vertexData or "",
                model and model.hierarchy or "",
                model_resource and "ready_for_offline_render" or "render_model_missing",
            })
            if model_resource then
                render_model_count = render_model_count + 1
                if EXPORT_RENDER_PAYLOADS and content then
                    local read_ok, raw = pcall(function() return content:read_data() end)
                    if read_ok and raw then
                        io.export(
                            "shroudquest-wiki/icon-render/model-data/"
                                .. safe_guid(model_ref) .. ".bin",
                            raw
                        )
                        exported_model_data_count = exported_model_data_count + 1
                    end
                end
                for material_position, material in ipairs(model.materials or {}) do
                    local material_ref = material.material
                    table.insert(render_model_material_rows, {
                        model_ref, material_position - 1, material_ref,
                        material.renderEffectId, material.materialFlags,
                    })
                    if reference_present(material_ref) then
                        local material_key = tostring(material_ref)
                        if not render_material_sources[material_key] then
                            render_material_sources[material_key] = {
                                model_ref = model_ref,
                                material_ref = material_ref,
                            }
                        end
                    end
                end
                for mesh_position, mesh in ipairs(model.meshes or {}) do
                    local lod_index = ""
                    for position, lod in ipairs(model.lods or {}) do
                        local zero_mesh_position = mesh_position - 1
                        if zero_mesh_position >= lod.meshOffset
                            and zero_mesh_position < lod.meshOffset + lod.meshCount then
                            lod_index = position - 1
                            break
                        end
                    end
                    table.insert(render_model_mesh_rows, {
                        model_ref, mesh_position - 1, lod_index,
                        mesh.materialIndex, mesh.vertexCount, mesh.indexOffset,
                        mesh.indexCount, mesh.vertexDataByteOffset,
                        mesh.skinVertexOffset, mesh.vertexFormat,
                        mesh.vertexStride, mesh.positionQuantization,
                        mesh.boundingSphere,
                    })
                end
            end
            if #render_model_rows % 250 == 0 then
                print(
                    "[ShroudQuest Wiki Export] model-progress="
                    .. tostring(#render_model_rows)
                    .. " raw=" .. tostring(exported_model_data_count)
                )
            end
        end
    end
end
checkpoint("icon-model-index-complete")
write_csv("icon-model-manifest.csv", {
    "sample_item_guid", "icon_model_ref", "render_model_guid", "part_count",
    "debug_name", "bounding_box", "bounding_sphere", "position_scale",
    "position_offset", "global_scale", "material_count", "mesh_count",
    "lod_count", "render_data_hash", "render_data_size", "index_data_range",
    "vertex_data_range", "hierarchy_ref", "status",
}, render_model_rows)
write_csv("icon-render/model-meshes.csv", {
    "model_ref", "mesh_index", "lod_index", "material_index",
    "vertex_count", "index_offset", "index_count",
    "vertex_data_byte_offset", "skin_vertex_offset", "vertex_format",
    "vertex_stride", "position_quantization", "bounding_sphere",
}, render_model_mesh_rows)
write_csv("icon-render/model-materials.csv", {
    "model_ref", "material_index", "material_ref", "render_effect",
    "material_flags",
}, render_model_material_rows)

local render_material_rows = {}
local render_material_image_rows = {}
local exported_material_texture_count = 0
local seen_texture_content = {}
checkpoint("icon-material-export-start")
for _, source in pairs(render_material_sources) do
    local parts = game.assets.get_resource_parts(
        source.material_ref, "keen::RenderMaterialResource"
    )
    local material_resource = parts[1]
    local material = material_resource and material_resource.data or nil
    table.insert(render_material_rows, {
        source.model_ref, source.material_ref,
        material_resource and material_resource.guid or "", #parts,
        material and material.debugName or "",
        material and material.effectId or "",
        material and material.flags or "",
        material and material.dataTypeSignature or "",
        material and #((material.images) or {}) or 0,
        material_resource and "material_found" or "material_missing",
    })
    if material then
        for image_position, material_image in ipairs(material.images or {}) do
            local texture = material_image.texture
            local content_reference = texture and texture.content or nil
            local content_hash = content_reference and content_reference.hash or nil
            local content_ok, content = false, nil
            if EXPORT_RENDER_PAYLOADS and content_hash ~= nil then
                content_ok, content = pcall(function()
                    return game.assets.get_content(content_hash)
                end)
            end
            local status = EXPORT_RENDER_PAYLOADS
                and "texture_content_missing" or "metadata_only"
            local output_path = ""
            local mip_level = ""
            if EXPORT_RENDER_PAYLOADS and content_ok and content and texture then
                local texture_key = tostring(content.guid or content_hash)
                local cached = seen_texture_content[texture_key]
                if cached then
                    status = cached.status
                    output_path = cached.path
                    mip_level = cached.mip_level
                else
                    local levels = tonumber(texture.levelCount) or 1
                    mip_level = math.min(2, math.max(0, levels - 1))
                    local read_ok, raw = pcall(function() return content:read_data() end)
                    local decode_ok, decoded = false, nil
                    if read_ok and raw then
                        decode_ok, decoded = pcall(function()
                            return image.decode_texture(
                                raw, texture.format, texture.width,
                                texture.height, mip_level
                            )
                        end)
                    end
                    -- Some streamed textures keep only the top mip levels in
                    -- the primary content blob. Retry level zero before
                    -- retaining the original GPU payload for offline decode.
                    if not decode_ok and mip_level ~= 0 then
                        mip_level = 0
                        read_ok, raw = pcall(function() return content:read_data() end)
                        if read_ok and raw then
                            decode_ok, decoded = pcall(function()
                                return image.decode_texture(
                                    raw, texture.format, texture.width,
                                    texture.height, mip_level
                                )
                            end)
                        end
                    end
                    if decode_ok and decoded then
                        local encode_ok, png = pcall(function()
                            return image.encode(decoded, "png")
                        end)
                        if encode_ok and png then
                            output_path = "icon-render/material-textures/"
                                .. safe_guid(content.guid) .. ".png"
                            io.export("shroudquest-wiki/" .. output_path, png)
                            status = "exported_png"
                            exported_material_texture_count =
                                exported_material_texture_count + 1
                        else
                            status = "png_encode_failed"
                        end
                    else
                        local fallback_ok, fallback_raw = pcall(function()
                            return content:read_data()
                        end)
                        if fallback_ok and fallback_raw then
                            output_path = "icon-render/texture-data/"
                                .. safe_guid(content.guid) .. ".bin"
                            io.export("shroudquest-wiki/" .. output_path, fallback_raw)
                            status = "exported_raw_texture"
                        else
                            status = "texture_decode_failed"
                        end
                    end
                    seen_texture_content[texture_key] = {
                        status = status, path = output_path,
                        mip_level = mip_level,
                    }
                end
            end
            table.insert(render_material_image_rows, {
                source.material_ref, image_position - 1,
                material_image.dataOffset,
                texture and texture.debugName or "",
                texture and texture.width or "",
                texture and texture.height or "",
                texture and texture.levelCount or "",
                texture and texture.format or "",
                content_hash or "", content and content.guid or "",
                content and content.size or "",
                mip_level, status, output_path,
            })
        end
    end
    if #render_material_rows % 250 == 0 then
        print(
            "[ShroudQuest Wiki Export] material-progress="
            .. tostring(#render_material_rows)
            .. " textures=" .. tostring(exported_material_texture_count)
        )
    end
end
checkpoint("icon-material-export-complete")
write_csv("icon-render/materials.csv", {
    "sample_model_ref", "material_ref", "material_guid", "part_count",
    "debug_name", "effect_id", "flags", "data_type_signature",
    "image_count", "status",
}, render_material_rows)
write_csv("icon-render/material-images.csv", {
    "material_ref", "image_index", "data_offset", "debug_name",
    "width", "height", "level_count", "format", "content_hash",
    "content_guid", "content_size", "exported_mip_level", "status", "path",
}, render_material_image_rows)

local icon_scene_rows = {}
local icon_scene_resource_rows = {}
local seen_icon_scenes = {}
checkpoint("icon-scene-index-start")
for _, source in ipairs(item_icon_source_rows) do
    local item_guid = source[1]
    local scene_ref = source[10]
    if reference_present(scene_ref) then
        local scene_key = tostring(scene_ref)
        if not seen_icon_scenes[scene_key] then
            seen_icon_scenes[scene_key] = true
            local same_guid_resources = resources_by_guid[scene_key] or {}
            local same_guid_types = {}
            for _, matching_resource in ipairs(same_guid_resources) do
                local matching_type = matching_resource.type.qualified_name
                table.insert(same_guid_types, matching_type)
                local data_ok, serialized_data = pcall(function()
                    return tostring(matching_resource.data or "")
                end)
                table.insert(icon_scene_resource_rows, {
                    item_guid, scene_ref, matching_type,
                    matching_resource.part,
                    data_ok and serialized_data or "",
                    data_ok and "exported" or "data_unavailable",
                })
            end
            table.sort(same_guid_types)
            local parts = game.assets.get_resource_parts(scene_ref, "keen::ItemIconScene")
            local scene_resource = parts[1]
            local scene = scene_resource and scene_resource.data or nil
            table.insert(icon_scene_rows, {
                item_guid, scene_ref,
                scene_resource and scene_resource.guid or "", #parts,
                scene and scene.fixedExposure or "",
                scene and scene.ibl or "",
                scene and scene.iblIntensity or "",
                scene and scene.worldSize or "",
                table.concat(same_guid_types, ";"),
                scene_resource and "scene_found" or "scene_resource_missing",
            })
        end
    end
end
checkpoint("icon-scene-index-complete")
write_csv("icon-scene-manifest.csv", {
    "sample_item_guid", "icon_scene_ref", "scene_guid", "part_count",
    "fixed_exposure", "ibl_ref", "ibl_intensity", "world_size",
    "same_guid_resource_types", "status",
}, icon_scene_rows)
write_csv("icon-render/scene-resources.csv", {
    "sample_item_guid", "icon_scene_ref", "resource_type", "part",
    "data", "status",
}, icon_scene_resource_rows)

-- ItemInfo points at source UiImage objects, but the client KFC stores their
-- compiled payloads as multipart UiTextureResource records. Part zero may
-- contain only the format while another part contains dimensions and pixels,
-- so assemble the descriptor across every part before decoding it.
local icon_manifest_rows = {}
local exported_icon_count = 0
local ui_texture_resource_count = #game.assets.get_resources_by_type("keen::UiTextureResource")
if ui_texture_resource_count > 0 then
    checkpoint("icon-export-start")
    local seen_icons = {}
    for _, source in ipairs(item_icon_sources) do
        local icon_key = tostring(source.icon_ref or "")
        if icon_key ~= "" and not seen_icons[icon_key] then
            seen_icons[icon_key] = true
            local icon_parts = game.assets.get_resource_parts(
                source.icon_ref, "keen::UiTextureResource"
            )
            local icon_resource = icon_parts[1]
            local icon_data = {
                data = nil, width = nil, height = nil, format = nil,
            }
            local data_part, width_part, height_part, format_part = "", "", "", ""
            for _, part_resource in ipairs(icon_parts) do
                local part_data = part_resource and part_resource.data or nil
                if part_data then
                    if icon_data.data == nil and part_data.data ~= nil then
                        icon_data.data = part_data.data
                        data_part = part_resource.part
                    end
                    -- UiTextureResource stores its dimensions as keen.uint2
                    -- (`size.x`, `size.y`) in current client archives rather
                    -- than as top-level width and height values.
                    if part_data.size ~= nil then
                        if icon_data.width == nil then
                            icon_data.width = part_data.size.x
                            if icon_data.width ~= nil then
                                width_part = part_resource.part
                            end
                        end
                        if icon_data.height == nil then
                            icon_data.height = part_data.size.y
                            if icon_data.height ~= nil then
                                height_part = part_resource.part
                            end
                        end
                    end
                    if icon_data.width == nil and part_data.width ~= nil then
                        icon_data.width = part_data.width
                        width_part = part_resource.part
                    end
                    if icon_data.height == nil and part_data.height ~= nil then
                        icon_data.height = part_data.height
                        height_part = part_resource.part
                    end
                    if icon_data.format == nil and part_data.format ~= nil then
                        icon_data.format = part_data.format
                        format_part = part_resource.part
                    end
                end
            end
            local status = icon_resource and "texture_data_incomplete" or "texture_resource_missing"
            local output_path = ""
            local content_size = ""
            if icon_data and icon_data.data and icon_data.width and icon_data.height
                and icon_data.format then
                local content_reference = icon_data.data
                local content_hash = content_reference and content_reference.hash
                local content_ok, content = false, nil
                if content_hash ~= nil then
                    content_ok, content = pcall(function()
                        return game.assets.get_content(content_hash)
                    end)
                end
                if content_ok and content and content.size and content.size > 0 then
                    content_size = content.size
                    local format_name = tostring(icon_data.format)
                    local minimum_size = icon_data.width * icon_data.height * 4
                    if format_name ~= "R8G8B8A8_unorm" then
                        status = "unsupported_content_format"
                    elseif content.size < minimum_size then
                        status = "texture_content_too_small"
                    else
                        local read_ok, raw = pcall(function() return content:read_data() end)
                        local decode_ok, decoded = false, nil
                        if read_ok and raw then
                            decode_ok, decoded = pcall(function()
                                return image.decode_texture(
                                    raw, icon_data.format, icon_data.width, icon_data.height, 0
                                )
                            end)
                        end
                        if decode_ok and decoded then
                            local encode_ok, png = pcall(function()
                                return image.encode(decoded, "png")
                            end)
                            if encode_ok and png then
                                local safe_guid = tostring(icon_resource.guid):gsub(
                                    "[^0-9A-Fa-f%-]", ""
                                )
                                output_path = "icons/" .. safe_guid .. ".png"
                                io.export("shroudquest-wiki/" .. output_path, png)
                                status = "exported_png"
                                exported_icon_count = exported_icon_count + 1
                            else
                                status = "png_encode_failed"
                            end
                        else
                            status = "texture_decode_failed"
                        end
                    end
                else
                    status = content_hash == nil
                        and "texture_content_reference_invalid"
                        or "texture_content_missing"
                end
            end
            table.insert(icon_manifest_rows, {
                source.item_guid, source.icon_ref,
                icon_resource and icon_resource.guid or "",
                #icon_parts, data_part, width_part, height_part, format_part,
                icon_data and icon_data.width or "",
                icon_data and icon_data.height or "",
                icon_data and icon_data.format or "",
                content_size, status, output_path,
            })
            if #icon_manifest_rows % 250 == 0 then
                print(
                    "[ShroudQuest Wiki Export] icon-progress="
                    .. tostring(#icon_manifest_rows)
                    .. " exported=" .. tostring(exported_icon_count)
                )
            end
        end
    end
    checkpoint("icon-export-complete")
end
write_csv("icon-manifest.csv", {
    "sample_item_guid", "icon_ref", "icon_guid", "part_count", "data_part",
    "width_part", "height_part", "format_part", "width", "height", "format",
    "content_size", "status", "path",
}, icon_manifest_rows)
io.export("shroudquest-wiki/asset-status.txt", table.concat({
    "render_payloads_enabled=" .. tostring(EXPORT_RENDER_PAYLOADS),
    "translations=" .. tostring(translation_count),
    "ui_texture_resources=" .. tostring(ui_texture_resource_count),
    "exported_icons=" .. tostring(exported_icon_count),
    "icon_source_rows=" .. tostring(#item_icon_source_rows),
    "unique_icon_models=" .. tostring(#render_model_rows),
    "resolved_render_models=" .. tostring(render_model_count),
    "unique_icon_scenes=" .. tostring(#icon_scene_rows),
    "icon_model_candidates=" .. tostring(#item_icon_model_candidate_rows),
    "icon_entity_candidates=" .. tostring(#item_icon_entity_candidate_rows),
    "exported_model_data=" .. tostring(exported_model_data_count),
    "render_model_meshes=" .. tostring(#render_model_mesh_rows),
    "render_materials=" .. tostring(#render_material_rows),
    "render_material_images=" .. tostring(#render_material_image_rows),
    "exported_material_textures=" .. tostring(exported_material_texture_count),
    "icon_scene_resources=" .. tostring(#icon_scene_resource_rows),
}, "\n") .. "\n")

local recipe_rows = {}
local recipe_registry = game.assets.get_resources_by_type("keen::RecipeRegistryResource")[1].data
for _, recipe in ipairs(recipe_registry.recipes or {}) do
    table.insert(recipe_rows, {
        recipe.recipeGuid, recipe.recipeId and recipe.recipeId.value,
        localized(recipe.recipeName, recipe.debugName), recipe.debugName,
        recipe.workshopGuid, recipe.workshopId and recipe.workshopId.value,
        recipe.level, recipe.comfortLevel, recipe.serverProgressLevel,
        recipe.craftingDuration, recipe.requiredHappyNpcCount, recipe.requiredEnergy,
        recipe.waterAmount, recipe.waterCharges, recipe.isCookingRecipe,
        recipe.isUpgrade, recipe.requiresSheltered,
    })
end
write_csv("recipes.csv", {
    "recipe_guid", "recipe_id", "name", "debug_name", "workshop_guid", "workshop_id",
    "level", "comfort_level", "server_progress_level", "crafting_duration",
    "required_happy_npcs", "required_energy", "water_amount", "water_charges",
    "is_cooking", "is_upgrade", "requires_sheltered",
}, recipe_rows)

local ingredient_rows = {}
for _, recipe in ipairs(recipe_registry.recipes or {}) do
    for index, input in ipairs(recipe.input or {}) do
        local stack = input.itemStack
        local category = input.inputItemCategory
        table.insert(ingredient_rows, {
            recipe.recipeGuid, "input", index,
            stack and stack.itemRef, stack and stack.item,
            stack and stack.count, category and category.categoryRef,
            category and category.category, category and category.count,
        })
    end
    for index, output in ipairs(recipe.output or {}) do
        table.insert(ingredient_rows, {
            recipe.recipeGuid, "output", index, output.itemRef, output.item,
            output.count, "", "", "",
        })
    end
end
write_csv("recipe-items.csv", {
    "recipe_guid", "direction", "position", "item_ref", "item_id", "count",
    "category_ref", "category_id", "category_count",
}, ingredient_rows)

local random_loot_rows = {}
for _, resource in ipairs(resources_for("keen::LootableItemsResource", "keen::ds::LootableItemsResource")) do
    for _, item in ipairs(resource.data.items or {}) do
        table.insert(random_loot_rows, {
            resource.guid, item.itemId and item.itemId.value, item.rarities,
            item.useUiRarity, item.uiRarity, item.stackSizeMin,
            item.stackSizeMax, item.stackSizeMaxScaled, item.stackSizeScalable,
            item.shufflebagType, item.weaponCategoryType,
            item.armorCategoryType, item.classAlignmentType,
        })
    end
end
write_csv("random-loot-items.csv", {
    "registry_guid", "item_id", "rarities", "uses_ui_rarity", "ui_rarity",
    "stack_min", "stack_max", "scaled_stack_max", "stack_scales",
    "shufflebag_type", "weapon_category", "armor_category", "class_alignment",
}, random_loot_rows)

-- Crafting props and NPC workshops are embedded in WorkshopRegistryResource;
-- they are not standalone CraftingPropResource assets in the release KFC.
local crafting_rows = {}
local workshop_rows = {}
local seen_workshops = {}
local function add_workshop(registry_guid, kind, data)
    local workshop_guid = tostring(data.workshopGuid or "")
    local workshop_id = scalar(data.workshopId)
    local key = kind .. ":" .. workshop_guid .. ":" .. tostring(workshop_id)
    if seen_workshops[key] then return end
    seen_workshops[key] = true
    table.insert(workshop_rows, {
        registry_guid, kind, data.isNpc, data.ignoreInJournalUi,
        workshop_guid, workshop_id, hash_localized(data.name, ""),
        data.itemRef, scalar(data.item), data.upgradeItemCategories,
        data.upgradeWeaponTypes, data.upgradeItemClassAlignments,
    })
end
for _, resource in ipairs(resources_for(
    "keen::WorkshopRegistryResource", "keen::ds::WorkshopRegistryResource"
)) do
    local data = resource.data or {}
    for _, workshop in ipairs(data.npcs or {}) do
        add_workshop(resource.guid, "npc", workshop)
    end
    for _, workshop in ipairs(data.workshops or {}) do
        add_workshop(resource.guid, "workshop", workshop)
    end
    for _, prop in ipairs(data.craftingProps or {}) do
        table.insert(crafting_rows, {
            resource.guid, prop.craftingPropIndex, prop.craftingPropGuid,
            scalar(prop.craftingPropId), hash_localized(prop.name, ""),
            prop.itemRef, scalar(prop.item),
        })
    end
end
write_csv("crafting-stations.csv", {
    "guid", "part", "crafting_prop_guid", "crafting_prop_id", "name",
    "item_ref", "item_id",
}, crafting_rows)
write_csv("workshops.csv", {
    "registry_guid", "kind", "is_npc", "hidden_in_journal",
    "workshop_guid", "workshop_id", "name", "item_ref", "item_id",
    "upgrade_item_categories", "upgrade_weapon_types",
    "upgrade_class_alignments",
}, workshop_rows)

local npc_rows = {}
for _, resource in ipairs(resources_for("keen::NpcCollection", "keen::ds::NpcCollection")) do
    for _, npc in ipairs((resource.data and resource.data.npcs) or {}) do
        table.insert(npc_rows, {
            resource.guid, scalar(npc.id), hash_localized(npc.name, npc.debugName),
            npc.debugName, npc.isCraftingAssistant, npc.npcRoamingRange,
            scalar(npc.workshopId), hash_localized(npc.workshopLabel, ""),
            npc.itemRef, scalar(npc.item), npc.characterPresetReference,
            scalar(npc.characterPresetId),
        })
    end
end
write_csv("npcs.csv", {
    "collection_guid", "npc_id", "name", "debug_name",
    "is_crafting_assistant", "roaming_range", "workshop_id",
    "workshop_label", "item_ref", "item_id", "character_preset_ref",
    "character_preset_id",
}, npc_rows)

local spawn_rows = {}
for _, resource in ipairs(game.assets.get_resources_by_type("keen::LogicSystemResource")) do
    for _, spawn in ipairs(resource.data.spawnable or {}) do
        table.insert(spawn_rows, {
            resource.guid, spawn.configId and spawn.configId.value,
            spawn.nameId and spawn.nameId.value,
            hash_localized(spawn.nameId, ""),
            spawn.categoryId and spawn.categoryId.value,
            spawn.categoryIndex, spawn.templateRef, spawn.mask,
        })
    end
end
write_csv("spawns.csv", {
    "logic_guid", "config_id", "name_id", "name", "category_id",
    "category_index", "template_ref", "flags",
}, spawn_rows)

local marker_rows = {}
for _, resource in ipairs(resources_for("keen::MapMarkerRegistryResource", "keen::ds::MapMarkerRegistryResource")) do
    local marker_map = resource.data and resource.data.mapMarkers or {}
    for _, marker in ipairs(marker_map.values or marker_map or {}) do
        table.insert(marker_rows, {
            resource.guid, marker.markerId and marker.markerId.value,
            localized(marker.typeName, ""), marker.sortingCategory,
            marker.sortingWeight, marker.isHighlightable,
            marker.isFastTravelDestination, marker.isCustomMarkerType,
            marker.showLabel, marker.showRange, marker.showAboveFogOfWar,
            marker.canBeFiltered, marker.icon and marker.icon.image,
            marker.mutedIcon and marker.mutedIcon.image,
            marker.iconDisplaySize, marker.minimizeAboveZoomStep,
            marker.hideAboveZoomStep, marker.scaleWithZoom,
        })
    end
end
write_csv("map-marker-types.csv", {
    "registry_guid", "marker_id", "name", "sorting_category",
    "sorting_weight", "highlightable", "fast_travel", "custom_marker",
    "show_label", "show_range", "show_above_fog", "filterable", "icon_ref",
    "muted_icon_ref", "icon_display_size", "minimize_above_zoom",
    "hide_above_zoom", "scale_with_zoom",
}, marker_rows)

local template_rows = {}
local enemy_stat_rows = {}
local acquisition_inventory_rows = {}
local acquisition_source_rows = {}

local function component_value(components, type_name)
    for _, component in ipairs(components or {}) do
        local component_type = component and (component.type or component["$type"])
        if component_type == type_name or component_type == type_name:gsub("keen::", "keen::ds::", 1) then
            return component.value or component
        end
    end
    return nil
end

local function array_text(values)
    local output = {}
    for _, value in ipairs(values or {}) do
        table.insert(output, tostring(value))
    end
    return table.concat(output, "|")
end

local function walk_inventory_group(inventory_guid, group, path)
    if not group then
        return
    end
    for index, stack in ipairs(group.stacks or {}) do
        table.insert(acquisition_inventory_rows, {
            inventory_guid, path, index, stack.itemRef,
            stack.item and stack.item.value, stack.countMin, stack.countMax,
            stack.spawnProbability, stack.weight, stack.lootLabelsId,
        })
    end
    for index, child in ipairs(group.groups or {}) do
        walk_inventory_group(inventory_guid, child, path .. "." .. tostring(index))
    end
end

for _, resource in ipairs(resources_for(
    "keen::ecs::DefaultInventoryResource", "keen::ds::ecs::DefaultInventoryResource"
)) do
    walk_inventory_group(resource.guid, resource.data.rootGroup, "root")
end

write_csv("acquisition-inventories.csv", {
    "inventory_guid", "group_path", "position", "item_ref", "item_id",
    "count_min", "count_max", "spawn_probability", "weight", "loot_labels_id",
}, acquisition_inventory_rows)

local terraforming_rows = {}
for _, resource in ipairs(resources_for(
    "keen::TerraformingEfficiencyRegistryResource",
    "keen::ds::TerraformingEfficiencyRegistryResource"
)) do
    for _, config in ipairs(resource.data.terrainConfigs or {}) do
        if config.terrainItem and tostring(config.terrainItem) ~= "00000000-0000-0000-0000-000000000000" then
            table.insert(terraforming_rows, {
                resource.guid, "terrain", config.terrainMaterial and config.terrainMaterial.value,
                config.terrainItem, config.terrainPerLootItemExchangeRate,
                config.hardness,
            })
        end
    end
    for _, config in ipairs(resource.data.buildingConfigs or {}) do
        if config.materialItem and tostring(config.materialItem) ~= "00000000-0000-0000-0000-000000000000" then
            table.insert(terraforming_rows, {
                resource.guid, "building", config.buildingMaterial and config.buildingMaterial.value,
                config.materialItem, config.blocksPerLootItemExchangeRate,
                config.hardness,
            })
        end
    end
end
write_csv("terraforming-items.csv", {
    "registry_guid", "source_type", "material_id", "item_ref",
    "units_per_item", "hardness",
}, terraforming_rows)

for _, resource in ipairs(resources_for("keen::ecs::TemplateResource", "keen::ds::ecs::TemplateResource")) do
    local data = resource.data
    local components = data.components or {}
    table.insert(template_rows, {
        resource.guid, resource.part, data.name, data.family,
        #components, data.predictEntity, data.farCulling,
    })

    local default_inventory = component_value(components, "keen::ecs::DefaultInventory")
    if default_inventory and default_inventory.defaultInventory then
        table.insert(acquisition_source_rows, {
            resource.guid, data.name, data.family, "default_inventory",
            default_inventory.defaultInventory, "", "", "", "",
        })
    end
    local loot_refill = component_value(components, "keen::ecs::InteractionLootRefill")
    if loot_refill then
        for _, item in ipairs(loot_refill.items or {}) do
            table.insert(acquisition_source_rows, {
                resource.guid, data.name, data.family, "interaction_refill", "",
                item.lootableItemRef, "", item.refillCount, item.maxCount,
            })
        end
    end
    local direct_loot = component_value(components, "keen::ecs::Loot")
    if direct_loot and direct_loot.itemId and direct_loot.itemId.value ~= 0 then
        table.insert(acquisition_source_rows, {
            resource.guid, data.name, data.family, "direct_loot", "", "",
            direct_loot.itemId.value, "", "",
        })
    end

    local name = tostring(data.name or "")
    if name:match("^Enemy_") or name:match("^Boss_Enemy_") then
        local health = component_value(components, "keen::ecs::Health")
        local stamina = component_value(components, "keen::ecs::Stamina")
        local level = component_value(components, "keen::ecs::Level")
        local strength = component_value(components, "keen::ecs::Strength")
        local dexterity = component_value(components, "keen::ecs::Dexterity")
        local intelligence = component_value(components, "keen::ecs::Intelligence")
        local damage_mod = component_value(components, "keen::ecs::DamageMod")
        local susceptibility = component_value(components, "keen::ecs::DamageSusceptibility")
        local armor = component_value(components, "keen::ecs::Armor")
        local armor_points = component_value(components, "keen::ecs::ArmorPoints")
        local scaling = component_value(components, "keen::ecs::EnemyScaling")
        local player_scaling = scaling and scaling.playerCountScaling or nil
        local level_scaling = scaling and scaling.enemyLevelScaling or nil
        local faction = component_value(components, "keen::ecs::Faction")
        local boss = component_value(components, "keen::ecs::Boss")
        local boss_bar = component_value(components, "keen::ecs::BossHealthBar")
        local arsenal = component_value(components, "keen::ecs::EnemyArsenalReference")
        table.insert(enemy_stat_rows, {
            resource.guid, name, boss ~= nil,
            boss_bar and localized(boss_bar.displayName, "") or "",
            faction and faction.faction or "",
            level and array_text(level.dataStorage) or "",
            health and array_text(health.dataStorage) or "",
            stamina and array_text(stamina.dataStorage) or "",
            strength and array_text(strength.dataStorage) or "",
            dexterity and array_text(dexterity.dataStorage) or "",
            intelligence and array_text(intelligence.dataStorage) or "",
            damage_mod and array_text(damage_mod.dataStorage) or "",
            susceptibility and array_text(susceptibility.dataStorage) or "",
            armor and array_text(armor.dataStorage) or "",
            armor_points and array_text(armor_points.dataStorage) or "",
            player_scaling and player_scaling.scaleHealth or "",
            player_scaling and player_scaling.healthScaling or "",
            player_scaling and player_scaling.scaleDamage or "",
            player_scaling and player_scaling.damageScaling or "",
            player_scaling and player_scaling.scaleStamina or "",
            player_scaling and player_scaling.staminaScaling or "",
            player_scaling and player_scaling.minPlayerCount or "",
            level_scaling and level_scaling.healthScaleFactor or "",
            level_scaling and level_scaling.staminaScaleFactor or "",
            arsenal and arsenal.arsenal or "",
        })
    end
end
write_csv("entity-templates.csv", {
    "guid", "part", "name", "family", "component_count", "predicted", "far_culling",
}, template_rows)
write_csv("acquisition-sources.csv", {
    "template_guid", "template_name", "family", "source_type",
    "inventory_ref", "item_ref", "item_id", "count_min", "count_max",
}, acquisition_source_rows)
write_csv("enemy-stats.csv", {
    "template_guid", "template_name", "is_boss", "boss_name", "faction",
    "level_values", "health_values", "stamina_values", "strength_values",
    "dexterity_values", "intelligence_values", "damage_modifier_values",
    "susceptibility_values", "armor_values", "armor_point_values",
    "scale_health_by_players", "health_per_extra_player",
    "scale_damage_by_players", "damage_per_extra_player",
    "scale_stamina_by_players", "stamina_per_extra_player", "minimum_players",
    "health_per_level", "stamina_per_level", "arsenal_ref",
}, enemy_stat_rows)

local attribute_rows = {}
for _, resource in ipairs(resources_for("keen::AttributeContainerResource", "keen::ds::AttributeContainerResource")) do
    for _, attribute in ipairs(resource.data.attributes or {}) do
        table.insert(attribute_rows, {
            resource.guid, attribute.type and attribute.type.value,
            array_text(attribute.debugNames),
        })
    end
end
write_csv("attribute-definitions.csv", {
    "registry_guid", "attribute_type", "debug_names",
}, attribute_rows)

local journal_rows = {}
local quest_entry_rows = {}
local quest_reward_rows = {}
local journal_item_set_rows = {}
local journal_item_set_entry_rows = {}
local journal_recipe_reward_rows = {}
for _, resource in ipairs(game.assets.get_resources_by_type("keen::JournalRegistryResource")) do
    for _, quest in ipairs(resource.data.quests or {}) do
        table.insert(journal_rows, {
            resource.guid, quest.entryId and quest.entryId.value,
            hash_localized(quest.name, ""),
            hash_localized(quest.referencedDocumentName, ""),
            quest.source, quest.type, quest.isMainQuest,
            quest.unlockForAllPlayers, quest.priority,
            #((quest.entries) or {}), #((quest.rewards) or {}),
        })
        for index, entry in ipairs(quest.entries or {}) do
            table.insert(quest_entry_rows, {
                resource.guid, quest.entryId and quest.entryId.value, index,
                entry.entryId and entry.entryId.value,
                hash_localized(entry.name, ""), hash_localized(entry.text, ""),
                entry.recommendedLevel, entry.itemIconId and entry.itemIconId.value,
                entry.mapMarkerReference and entry.mapMarkerReference.value,
            })
        end
        for index, reward in ipairs(quest.rewards or {}) do
            if reward.itemRef and tostring(reward.itemRef) ~= "00000000-0000-0000-0000-000000000000" then
                table.insert(quest_reward_rows, {
                    resource.guid, quest.entryId and quest.entryId.value,
                    quest.source, quest.type, quest.isMainQuest, index,
                    reward.itemRef, reward.itemId and reward.itemId.value,
                })
            end
        end
    end
    for category_index, category in ipairs(resource.data.itemSetCategories or {}) do
        for set_index, item_set in ipairs(category.entries or {}) do
            table.insert(journal_item_set_rows, {
                resource.guid, category_index,
                hash_localized(category.categoryName, ""), set_index,
                item_set.setId and item_set.setId.value,
                hash_localized(item_set.setName, ""),
                item_set.experienceValueId and item_set.experienceValueId.value,
                #((item_set.entries) or {}), #((item_set.recipeRewards) or {}),
            })
            for entry_index, entry in ipairs(item_set.entries or {}) do
                table.insert(journal_item_set_entry_rows, {
                    resource.guid, item_set.setId and item_set.setId.value,
                    entry_index, entry.entryId and entry.entryId.value,
                    entry.itemId and entry.itemId.value,
                    entry.questReference and entry.questReference.value,
                    entry.recipeId and entry.recipeId.value,
                })
            end
            for reward_index, recipe_id in ipairs(item_set.recipeRewards or {}) do
                table.insert(journal_recipe_reward_rows, {
                    resource.guid, item_set.setId and item_set.setId.value,
                    reward_index, recipe_id and recipe_id.value,
                })
            end
        end
    end
end
write_csv("journal-quests.csv", {
    "registry_guid", "quest_id", "name", "referenced_document_name",
    "source_ref", "quest_type", "is_main_quest", "unlock_for_all",
    "priority", "entry_count", "reward_count",
}, journal_rows)
write_csv("quest-entries.csv", {
    "registry_guid", "quest_id", "position", "entry_id", "name", "text",
    "recommended_level", "item_icon_id", "map_marker_id",
}, quest_entry_rows)
write_csv("quest-item-rewards.csv", {
    "registry_guid", "quest_id", "quest_source", "quest_type", "is_main_quest",
    "position", "item_ref", "item_id",
}, quest_reward_rows)
write_csv("journal-item-sets.csv", {
    "registry_guid", "category_position", "category_name", "set_position",
    "set_id", "set_name", "experience_value_id", "entry_count",
    "recipe_reward_count",
}, journal_item_set_rows)
write_csv("journal-item-set-entries.csv", {
    "registry_guid", "set_id", "position", "entry_id", "item_id",
    "quest_id", "recipe_id",
}, journal_item_set_entry_rows)
write_csv("quest-recipe-rewards.csv", {
    "registry_guid", "set_id", "position", "recipe_id",
}, journal_recipe_reward_rows)

local blueprint_rows = {}
for _, resource in ipairs(game.assets.get_resources_by_type("keen::VoxelBlueprintItemRegistryResource")) do
    for _, blueprint in ipairs(resource.data.blueprintItems or {}) do
        table.insert(blueprint_rows, {
            resource.guid, blueprint.itemId and blueprint.itemId.value,
            blueprint.size and blueprint.size.x, blueprint.size and blueprint.size.y,
            blueprint.size and blueprint.size.z, blueprint.isDataCompressed,
        })
    end
end
write_csv("building-blueprints.csv", {
    "registry_guid", "item_id", "size_x", "size_y", "size_z", "compressed",
}, blueprint_rows)

local summary = table.concat({
    "revision=" .. tostring(game.version or "unknown"),
    "render_payloads_enabled=" .. tostring(EXPORT_RENDER_PAYLOADS),
    "items=" .. tostring(#item_rows),
    "translations=" .. tostring(translation_count),
    "ui_texture_resources=" .. tostring(ui_texture_resource_count),
    "exported_icons=" .. tostring(exported_icon_count),
    "icon_source_rows=" .. tostring(#item_icon_source_rows),
    "unique_icon_models=" .. tostring(#render_model_rows),
    "resolved_render_models=" .. tostring(render_model_count),
    "unique_icon_scenes=" .. tostring(#icon_scene_rows),
    "icon_model_candidates=" .. tostring(#item_icon_model_candidate_rows),
    "icon_entity_candidates=" .. tostring(#item_icon_entity_candidate_rows),
    "exported_model_data=" .. tostring(exported_model_data_count),
    "render_model_meshes=" .. tostring(#render_model_mesh_rows),
    "render_materials=" .. tostring(#render_material_rows),
    "render_material_images=" .. tostring(#render_material_image_rows),
    "exported_material_textures=" .. tostring(exported_material_texture_count),
    "icon_scene_resources=" .. tostring(#icon_scene_resource_rows),
    "recipes=" .. tostring(#recipe_rows),
    "recipe_items=" .. tostring(#ingredient_rows),
    "random_loot_items=" .. tostring(#random_loot_rows),
    "crafting_stations=" .. tostring(#crafting_rows),
    "workshops=" .. tostring(#workshop_rows),
    "npcs=" .. tostring(#npc_rows),
    "spawns=" .. tostring(#spawn_rows),
    "map_marker_types=" .. tostring(#marker_rows),
    "entity_templates=" .. tostring(#template_rows),
    "acquisition_inventory_items=" .. tostring(#acquisition_inventory_rows),
    "acquisition_sources=" .. tostring(#acquisition_source_rows),
    "terraforming_items=" .. tostring(#terraforming_rows),
    "enemy_stats=" .. tostring(#enemy_stat_rows),
    "attribute_definitions=" .. tostring(#attribute_rows),
    "skills=" .. tostring(#skill_rows),
    "skill_links=" .. tostring(#skill_link_rows),
    "skill_icons=" .. tostring(#skill_icon_source_rows),
    "skill_configurations=" .. tostring(#skill_configuration_rows),
    "skill_configuration_values=" .. tostring(#skill_configuration_value_rows),
    "journal_quests=" .. tostring(#journal_rows),
    "quest_entries=" .. tostring(#quest_entry_rows),
    "quest_item_rewards=" .. tostring(#quest_reward_rows),
    "journal_item_sets=" .. tostring(#journal_item_set_rows),
    "journal_item_set_entries=" .. tostring(#journal_item_set_entry_rows),
    "quest_recipe_rewards=" .. tostring(#journal_recipe_reward_rows),
    "building_blueprints=" .. tostring(#blueprint_rows),
}, "\n") .. "\n"
io.export("shroudquest-wiki/summary.txt", summary)
print("[ShroudQuest Wiki Export] " .. summary:gsub("\n", " "))
