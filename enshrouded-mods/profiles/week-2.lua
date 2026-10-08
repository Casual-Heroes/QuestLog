-- ShroudQuest progression profile: Week 2
-- Install as Ember/src/User_Config_Overrides.lua while the server is stopped.

Enable_ExpandedGameSettings = false

Enable_PlayerItemLevelTweaks = true
Enable_ItemLevelCapSync = false
-- Keep vanilla's formula ceiling; only move the actual XP cap.
PlayerLevelMax = 100
PlayerLevelCap = 28
-- Includes the native T5 armor band at level 30.
ItemLevelCap = 30

SkillPointsPerLevel = 2

-- 16 personal + 1 community + 1 sky base + 3 flexible = 21 total.
Enable_FlameAltarTweaks = true
MaxFlameAltars_Multiplier = 3.0
MaxFlameAltars_Cap = 21
