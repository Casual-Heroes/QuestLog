if not loader.features.export then
    error("ShroudQuest Discovery requires EML's export capability")
end

local resource_types = game.assets.get_resource_types()
table.sort(resource_types)

io.export(
    "shroudquest/resource-types.txt",
    table.concat(resource_types, "\n") .. "\n"
)

local balancing_resources = game.assets.get_resources_by_type("keen::BalancingTable")
if #balancing_resources == 0 then
    error("No keen::BalancingTable resource was found")
end

io.export(
    "shroudquest/balancing-table.txt",
    tostring(balancing_resources[1].data) .. "\n"
)

local summary = table.concat({
    "ShroudQuest EML discovery export",
    "resource_types=" .. tostring(#resource_types),
    "balancing_tables=" .. tostring(#balancing_resources),
}, "\n") .. "\n"

io.export("shroudquest/summary.txt", summary)
print("[ShroudQuest Discovery] Exported build metadata")
