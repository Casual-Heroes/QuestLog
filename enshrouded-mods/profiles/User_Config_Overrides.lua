-- ShroudQuest progression profile: Week 1
-- Install as Ember/src/User_Config_Overrides.lua while the server is stopped.

Enable_ExpandedGameSettings = false

Enable_PlayerItemLevelTweaks = true
Enable_ItemLevelCapSync = false
-- Keep vanilla's formula ceiling; only move the actual XP cap.
PlayerLevelMax = 100
PlayerLevelCap = 17
-- End of the native T3 item band (armor 15, weapons 16, ammo/materials 17-18).
ItemLevelCap = 18

SkillPointsPerLevel = 2

-- Keep the game's native Flame Altar limit and ownership rules.
Enable_FlameAltarTweaks = false
