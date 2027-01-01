"""
QuestLog - Module Configuration
Defines the available modules and their features.
"""
import os

# Module Definitions
MODULES = {
    'engagement': {
        'name': 'Engagement Suite',
        'short_name': 'Engagement',
        'description': 'Complete member engagement system with XP, flairs, leaderboards, raffles, and automated messages',
        'icon': 'fa-fire',
        'color': 'orange',
        'features': [
            'Free: XP & Leveling, Leaderboards, Level-Up Messages, Welcome/Goodbye, Member Profiles, Flairs Store (basic), Up to 3 Raffles with Entry Requirements',
            'Unlock: XP bulk editing/importing',
            'Unlock: Custom Flairs & Rewards Store',
            'Unlock: XP Boost Events (temporary XP multipliers for events/roles/channels)',
            'Unlock: Unlimited Raffles with scheduled auto-draw, multiple winners, prize tiers & analytics',
        ],
    },
    'roles': {
        'name': 'Role Management',
        'short_name': 'Roles',
        'description': 'Advanced role management with bulk operations, reaction roles, and templates',
        'icon': 'fa-user-tag',
        'color': 'purple',
        'features': [
            'Advanced Role Manager (bulk create, edit, delete)',
            'Role Import/Export (CSV)',
            'Unlimited Reaction Role Menus',
            'Role & Channel Templates',
            'Permission Template Presets',
            'Quick Server Setup',
        ],
    },
    'moderation': {
        'name': 'Moderation & Security',
        'short_name': 'Moderation',
        'description': 'Comprehensive moderation tools with verification, audit logs, and anti-raid protection',
        'icon': 'fa-shield-alt',
        'color': 'red',
        'features': [
            'Warning System with Auto-Escalation',
            'Temporary & Permanent Bans',
            'User Jailing & Timeout Management',
            'Comprehensive Audit Logs',
            'Verification System (CAPTCHA, Account Age)',
            'Anti-Raid Protection',
            'Bulk Moderation Tools',
        ],
    },
    'discovery': {
        'name': 'Discovery & Promotion',
        'short_name': 'Discovery',
        'description': 'Game and creator discovery with automated featuring and self-promotion management',
        'icon': 'fa-star',
        'color': 'yellow',
        'features': [
            'Game & Creator Discovery System',
            'Creator of the Week (COTW) Auto-Featuring',
            'Creator of the Month (COTM) Voting',
            'Found Games Tracking with IGDB',
            'Self-Promo Channel Management',
            'Featured Pool with Token Costs',
            'Customizable Schedules & Cooldowns',
        ],
    },
    'lfg': {
        'name': 'Events & Attendance',
        'short_name': 'LFG',
        'description': 'LFG system with attendance tracking, blacklist management, and event trackers',
        'icon': 'fa-calendar-check',
        'color': 'blue',
        'features': [
            'LFG Event Creation & Management',
            'Attendance Tracking (Check-in/Check-out)',
            'Blacklist & Reliability System',
            'Event History & Analytics',
            'Custom Event Trackers',
            'Attendance Export & Reports',
            'Global Pardon System',
        ],
    },
}

# Free tier limits
FREE_TIER_LIMITS = {
    'engagement': {
        'xp_max_users': None,  # No limit - all members gain XP regardless of tier
        'flairs_max': 0,  # Cannot create custom flairs (paid feature only)
        'raffles_max': 3,  # Up to 3 active raffles
        'description': 'XP for all members, basic flairs store, up to 3 raffles',
    },
    'roles': {
        'reaction_role_max_menus': 2,
        'templates_max': 3,
        'description': 'Up to 2 reaction role menus, 3 templates',
    },
    'moderation': {
        'audit_retention_days': 7,
        'description': 'Audit logs kept for 7 days',
    },
}

# Helper functions
def get_module(module_name):
    """Get module configuration by name."""
    return MODULES.get(module_name)

def get_all_modules():
    """Get all module configurations."""
    return MODULES
