if not loader.features.export then
    error("ShroudQuest Item Level Audit requires EML's export capability")
end

local function csv(value)
    local text = tostring(value or "")
    return '"' .. text:gsub('"', '""') .. '"'
end

local balancing_rows = {
    "resource,guid,part,playerLevelMax,playerLevelCap,itemLevelCap,skillPointsPerLevel,altarsPerFlameLevel"
}

local balancing = game.assets.get_resources_by_type("keen::BalancingTable")
for _, resource in ipairs(balancing) do
    local data = resource.data
    local altars = {}
    for _, count in ipairs(data.altarsPerFlameLevel or {}) do
        table.insert(altars, tostring(count))
    end
    table.insert(balancing_rows, table.concat({
        csv("keen::BalancingTable"),
        csv(resource.guid),
        csv(resource.part),
        csv(data.playerLevelMax),
        csv(data.playerLevelCap),
        csv(data.itemLevelCap),
        csv(data.skillPointsPerLevel),
        csv(table.concat(altars, ";")),
    }, ","))
end

io.export("shroudquest/balancing.csv", table.concat(balancing_rows, "\n") .. "\n")

local item_rows = {
    "guid,part,debugName,category,rarity,generateRarity,minLevel,maxLevel"
}

local items = game.assets.get_resources_by_type("keen::ItemInfo")
for _, resource in ipairs(items) do
    local data = resource.data
    local range = data.itemLevelRange
    table.insert(item_rows, table.concat({
        csv(resource.guid),
        csv(resource.part),
        csv(data.debugName),
        csv(data.category),
        csv(data.rarity),
        csv(data.generateRarity),
        csv(range and range.minLevel),
        csv(range and range.maxLevel),
    }, ","))
end

io.export("shroudquest/item-level-ranges.csv", table.concat(item_rows, "\n") .. "\n")
print("[ShroudQuest Item Level Audit] Exported balancing and " .. tostring(#items) .. " item records")
