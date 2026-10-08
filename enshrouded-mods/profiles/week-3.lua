-- ShroudQuest progression profile: Week 3
-- Install as Ember/src/User_Config_Overrides.lua while the server is stopped.

Enable_ExpandedGameSettings = false

Enable_PlayerItemLevelTweaks = true
Enable_ItemLevelCapSync = false
-- Keep vanilla's formula ceiling; only move the actual XP cap.
PlayerLevelMax = 100
PlayerLevelCap = 39
-- Includes the native T6 armor/material band at level 40.
ItemLevelCap = 40

SkillPointsPerLevel = 2

-- 16 personal + 1 community + 1 sky base + 3 flexible = 21 total.
Enable_FlameAltarTweaks = true
MaxFlameAltars_Multiplier = 3.0
MaxFlameAltars_Cap = 21
