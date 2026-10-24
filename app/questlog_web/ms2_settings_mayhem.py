"""QuestLink r22 fixed Mortal Shell II settings-mayhem contracts."""

SETTINGS_MAYHEM_ACTIONS = (
    ("ms2.hide_damage_numbers", "Where Did the Numbers Go?", "Hide all damage numbers temporarily.", 60, (30, 60, 120), 125, 300, "damage_numbers", ("DamageNumbers",), {"DamageNumbers": (0,)}, False),
    ("ms2.shuffle_damage_numbers", "Numbers Roulette", "Randomize the damage-number display mode.", 60, (30, 60, 120), 150, 360, "damage_numbers", ("DamageNumbers",), {"DamageNumbers": (0, 1, 2)}, False),
    ("ms2.hide_hud", "Vanishing HUD", "Hide the gameplay HUD temporarily.", 20, (10, 20, 30), 300, 600, "hud_visibility", ("HUDVisibility",), {"HUDVisibility": (0,)}, False),
    ("ms2.contextual_hud", "Minimalist Mode", "Switch the HUD to its contextual display mode.", 60, (30, 60, 120), 125, 300, "hud_visibility", ("HUDVisibility",), {"HUDVisibility": (2,)}, False),
    ("ms2.hide_ability_prompts", "Forgotten Abilities", "Hide ability prompts temporarily.", 45, (30, 45, 60), 100, 300, "ability_prompts", ("bShowAbilityPrompts",), {"bShowAbilityPrompts": (False,)}, False),
    ("ms2.hide_enemy_indicators", "Blind Spot", "Hide off-screen enemy indicators temporarily.", 45, (30, 45, 60), 150, 360, "enemy_indicators", ("bOffScreenEnemyIndicator",), {"bOffScreenEnemyIndicator": (False,)}, False),
    ("ms2.shuffle_controller_icons", "Wrong Controller", "Randomize the displayed controller icon set.", 60, (30, 60, 120), 100, 300, "controller_icons", ("ControllerIconSet",), {"ControllerIconSet": (0, 1, 2)}, False),
    ("ms2.swap_switch_glyphs", "Backwards Buttons", "Swap the displayed Switch controller glyph layout.", 60, (30, 60, 120), 125, 480, "controller_icons", ("bSwapSwitchControllerGlyphs",), {"bSwapSwitchControllerGlyphs": (False, True)}, False),
    ("ms2.shuffle_language", "Lost in Translation", "Temporarily switch the game's display language.", 20, (10, 20, 30), 300, 900, "language", ("CurrentCulture",), {"CurrentCulture": ("de", "en", "es", "es-419", "fr", "it", "ja", "ko", "pl", "pt", "pt-BR", "ru", "uk", "zh-Hans", "zh-Hant")}, False),
    ("ms2.flip_low_hp_vignette", "Red Alert Roulette", "Toggle the low-health warning vignette.", 60, (30, 60, 120), 100, 360, "low_hp_vignette", ("bLowHPVignette",), {"bLowHPVignette": (False, True)}, False),
    ("ms2.shuffle_night_ambience", "Mood Swing", "Randomize the presentation-only night ambience setting.", 30, (15, 30, 60), 200, 600, "night_ambience", ("NightModeAmbiance",), {"NightModeAmbiance": (0, 1, 2, 3)}, False),
    ("ms2.flip_camera_style", "Cinematic Confusion", "Switch the active camera style temporarily.", 20, (10, 20, 30), 250, 600, "camera_style", ("CameraStyle",), {"CameraStyle": (0, 1, "DefaultCameraStyle", "ActionCameraStyle")}, True),
    ("ms2.flip_camera_auto_align", "Camera Rebellion", "Toggle automatic camera alignment.", 20, (10, 20, 30), 225, 480, "camera_align", ("bCameraAutoAlign",), {"bCameraAutoAlign": (False, True)}, True),
    ("ms2.max_camera_shake", "Earthquake", "Maximize overall and sprint camera shake.", 10, (5, 10, 15), 400, 900, "camera_shake", ("OverallCameraShakeStrength", "SprintCameraShakeStrength"), {"OverallCameraShakeStrength": (1.0,), "SprintCameraShakeStrength": (0.25,)}, True),
    ("ms2.max_sprint_shake", "Sprintquake", "Maximize camera shake while sprinting.", 15, (10, 15, 30), 200, 480, "camera_shake", ("SprintCameraShakeStrength",), {"SprintCameraShakeStrength": (0.25,)}, True),
    ("ms2.invert_camera_y", "Wrong Way Up", "Invert vertical mouse and controller camera movement.", 15, (10, 15, 20), 300, 600, "camera_inversion", ("bInvertMouseY", "bInvertControllerY"), {"bInvertMouseY": (False, True), "bInvertControllerY": (False, True)}, True),
    ("ms2.invert_camera_x", "Mirror Controls", "Invert horizontal mouse and controller camera movement.", 15, (10, 15, 20), 350, 600, "camera_inversion", ("bInvertMouseX", "bInvertControllerX"), {"bInvertMouseX": (False, True), "bInvertControllerX": (False, True)}, True),
    ("ms2.invert_camera_xy", "Total Confusion", "Invert both camera axes for mouse and controller.", 10, (5, 10, 15), 500, 1200, "camera_inversion", ("bInvertMouseX", "bInvertMouseY", "bInvertControllerX", "bInvertControllerY"), {"bInvertMouseX": (False, True), "bInvertMouseY": (False, True), "bInvertControllerX": (False, True), "bInvertControllerY": (False, True)}, True),
    ("ms2.low_sensitivity", "Sluggish Aim", "Drop camera and aiming sensitivity to its fixed low setting.", 15, (10, 15, 20), 250, 600, "input_sensitivity", ("MouseSensitivity", "AimMouseSensitivity", "ControllerSensitivity", "AimControllerSensitivity"), {"MouseSensitivity": (0.2,), "AimMouseSensitivity": (0.2,), "ControllerSensitivity": (0.2,), "AimControllerSensitivity": (0.2,)}, True),
    ("ms2.high_sensitivity", "Twitchy Aim", "Raise camera and aiming sensitivity to its fixed high setting.", 15, (10, 15, 20), 300, 600, "input_sensitivity", ("MouseSensitivity", "AimMouseSensitivity", "ControllerSensitivity", "AimControllerSensitivity"), {"MouseSensitivity": (2.0,), "AimMouseSensitivity": (2.0,), "ControllerSensitivity": (2.0,), "AimControllerSensitivity": (2.0,)}, True),
    ("ms2.high_lock_on_sensitivity", "Lock-On Whiplash", "Raise lock-on target-switch sensitivity.", 20, (10, 20, 30), 225, 480, "input_sensitivity", ("LockOnTargetSwitchMouseSensitivity",), {"LockOnTargetSwitchMouseSensitivity": (2.0,)}, True),
)

SETTINGS_BY_ID = {
    row[0]: {
        "capability_id": row[0], "label": row[1], "description": row[2],
        "duration_seconds": row[3], "allowed_durations": row[4],
        "activation_hp_cost": row[5], "cooldown_seconds": row[6],
        "setting_group": row[7], "setting_keys": row[8],
        "allowed_applied_values": row[9], "hard_troll": row[10],
    }
    for row in SETTINGS_MAYHEM_ACTIONS
}
