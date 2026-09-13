using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using ScarletRCON.Shared;
using Unity.Entities;
using Unity.Mathematics;
using Unity.Transforms;

namespace QuestLog.QL;

[RconCommandCategory("QuestLog - BloodyBoss")]
public static class BloodyBossCommands
{
    private const BindingFlags StaticFlags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;
    private const BindingFlags InstanceFlags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;

    [RconCommand("status", "Show the ql bridge and BloodyBoss integration status.")]
    public static string Status()
    {
        var vampAssembly = Plugin.FindLoadedAssembly("VAMP");
        return Result(true, new
        {
            bridge = "ql",
            version = "0.3.1",
            bloodyBossAvailable = BossDatabaseType() != null,
            vampAvailable = vampAssembly != null,
            vampVersion = Plugin.LoadedAssemblyVersion(vampAssembly),
            commands = new[] {"ql.bb.list", "ql.bb.status", "ql.bb.reload", "ql.bb.spawn", "ql.bb.spawn-near-player", "ql.bb.random", "ql.bb.despawn", "ql.bb.pause", "ql.bb.resume", "ql.bb.near-schedule.status", "ql.bb.near-schedule.set-selected", "ql.bb.near-schedule.set-random", "ql.bb.near-schedule.disable", "ql.loc.scan", "ql.loc.status", "ql.loc.list", "ql.loc.validate", "ql.vamp.status"}
        });
    }

    [RconCommand("bb.list", "List every configured BloodyBoss encounter.")]
    public static string List()
    {
        try
        {
            var bosses = Bosses().Select(boss => Snapshot(boss)).ToArray();
            return Result(true, new {count = bosses.Length, bosses});
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    [RconCommand("bb.status", "Show one BloodyBoss encounter.", "<boss name>")]
    public static string BossStatus(List<string> bossName)
    {
        try
        {
            var boss = FindBoss(Join(bossName));
            return boss == null ? Result(false, error: "Encounter not found.") : Result(true, Snapshot(boss));
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    [RconCommand("bb.reload", "Reload Bosses.json and regenerate missing unit stats.")]
    public static string Reload()
    {
        try
        {
            var database = RequiredBossDatabaseType();
            InvokeStatic(database, "loadDatabase");
            var bossSystem = BossAssembly().GetType("BloodyBoss.Systems.BossSystem", true)!;
            InvokeStatic(bossSystem, "GenerateStats");
            return Result(true, new {count = Bosses().Count()}, "BloodyBoss encounters reloaded.");
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    [RconCommand("bb.spawn", "Spawn a configured BloodyBoss encounter now.", "<boss name>")]
    public static string Spawn(List<string> bossName)
    {
        try
        {
            var name = Join(bossName);
            var boss = FindBoss(name);
            if (boss == null) return Result(false, error: "Encounter not found.");
            if (Get<bool>(boss, "bossSpawn")) return Result(false, error: "Encounter is already active.");
            if (Get<float>(boss, "Lifetime") <= 0) return Result(false, error: "Encounter lifetime must be greater than zero.");
            var sender = FirstKnownUserEntity();
            var method = boss.GetType().GetMethods(InstanceFlags)
                .First(item => item.Name == "Spawn" && item.GetParameters().Length == 1);

            // BloodyBoss 2.1.3 parses Hour inside Spawn even for an immediate,
            // unscheduled encounter. Supply a temporary valid value so the
            // official spawn path can calculate its lifetime/despawn timestamp,
            // then restore the configured schedule without persisting a change.
            var configuredHour = Get<string>(boss, "Hour");
            if (string.IsNullOrWhiteSpace(configuredHour))
            {
                Set(boss, "Hour", DateTime.Now.ToString("HH:mm:ss"));
            }

            object? spawned;
            try
            {
                spawned = method.Invoke(boss, new[] {sender});
            }
            finally
            {
                if (string.IsNullOrWhiteSpace(configuredHour)) Set(boss, "Hour", configuredHour);
            }
            return Convert.ToBoolean(spawned)
                ? Result(true, Snapshot(boss), $"Spawn requested for {name}.")
                : Result(false, error: "BloodyBoss rejected the spawn request.");
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    [RconCommand("bb.random", "Spawn one random inactive BloodyBoss encounter.")]
    public static string SpawnRandom()
    {
        try
        {
            var eligible = Bosses()
                .Where(boss => !Get<bool>(boss, "bossSpawn") && Get<float>(boss, "Lifetime") > 0)
                .ToArray();
            if (eligible.Length == 0) return Result(false, error: "No inactive configured encounters are eligible.");
            var boss = eligible[System.Random.Shared.Next(eligible.Length)];
            return Spawn(new List<string> {Get<string>(boss, "name")});
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    [RconCommand("bb.spawn-near-player", "Spawn a configured encounter near a random online player.", "<boss name> <minimum distance> <maximum distance>")]
    public static string SpawnNearRandomPlayer(List<string> arguments)
    {
        try
        {
            if (arguments == null || arguments.Count < 3)
                return Result(false, error: "Provide an encounter name plus minimum and maximum distances.");
            if (!float.TryParse(arguments[^2], NumberStyles.Float, CultureInfo.InvariantCulture, out var minimumDistance) ||
                !float.TryParse(arguments[^1], NumberStyles.Float, CultureInfo.InvariantCulture, out var maximumDistance) ||
                !float.IsFinite(minimumDistance) || !float.IsFinite(maximumDistance) ||
                minimumDistance < 15f || minimumDistance > 80f ||
                maximumDistance < minimumDistance + 5f || maximumDistance > 120f)
                return Result(false, error: "Distances must use a safe 15-80m minimum and a maximum at least 5m higher, up to 120m.");

            var name = Join(arguments.Take(arguments.Count - 2).ToList());
            var boss = FindBoss(name);
            if (boss == null) return Result(false, error: "Encounter not found.");
            if (Get<bool>(boss, "bossSpawn")) return Result(false, error: "Encounter is already active.");
            if (Get<float>(boss, "Lifetime") <= 0) return Result(false, error: "Encounter lifetime must be greater than zero.");

            var bossPrefabGuid = Get<int>(boss, "PrefabGUID");
            var targets = OnlineTargets().OrderBy(_ => System.Random.Shared.Next()).ToArray();
            if (targets.Length == 0) return Result(false, error: "No online player with a live character position is available.");

            OnlineTarget? selectedTarget = null;
            LocationCommands.SafeSpawnLocation? selectedLocation = null;
            var failures = new List<string>();
            foreach (var target in targets)
            {
                try
                {
                    selectedLocation = LocationCommands.FindSafeSpawnNear(
                        target.Position, minimumDistance, maximumDistance, bossPrefabGuid
                    );
                    selectedTarget = target;
                    break;
                }
                catch (Exception exception)
                {
                    failures.Add($"{target.Name}: {exception.Message}");
                }
            }
            if (selectedTarget == null || selectedLocation == null)
                return Result(false, error: failures.FirstOrDefault() ?? "No safe near-player spawn point is available.");

            var method = boss.GetType().GetMethods(InstanceFlags).FirstOrDefault(item =>
            {
                var parameters = item.GetParameters();
                return item.Name == "Spawn" && parameters.Length == 4 &&
                       parameters[0].ParameterType == typeof(Entity);
            });
            if (method == null)
                return Result(false, error: "This BloodyBoss build does not expose safe coordinate-specific spawning.");

            var configuredHour = Get<string>(boss, "Hour");
            if (string.IsNullOrWhiteSpace(configuredHour)) Set(boss, "Hour", DateTime.Now.ToString("HH:mm:ss"));
            object? spawned;
            try
            {
                spawned = method.Invoke(boss, new object[]
                {
                    selectedTarget.Entity,
                    selectedLocation.point.x,
                    selectedLocation.point.y,
                    selectedLocation.point.z
                });
            }
            finally
            {
                if (string.IsNullOrWhiteSpace(configuredHour)) Set(boss, "Hour", configuredHour);
            }
            if (!Convert.ToBoolean(spawned)) return Result(false, error: "BloodyBoss rejected the near-player spawn request.");

            var placement = new
            {
                mode = "near-random-player",
                player = selectedTarget.Name,
                region = selectedLocation.region,
                distance = MathF.Round(selectedLocation.distance, 1),
                direction = CompassDirection(selectedTarget.Position, selectedLocation.point),
                x = MathF.Round(selectedLocation.point.x, 1),
                y = MathF.Round(selectedLocation.point.y, 1),
                z = MathF.Round(selectedLocation.point.z, 1),
                source = selectedLocation.source
            };
            return Result(true, Snapshot(boss, placement),
                $"Spawn requested for {name}, {placement.distance:F1}m {placement.direction} of " +
                $"{selectedTarget.Name} in {placement.region}. A VBlood map marker will appear within a few seconds.");
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    internal static bool EncounterExists(string name) => FindBoss(name) != null;

    internal static string SpawnScheduledNearPlayer(
        string mode, string bossName, float minimumDistance, float maximumDistance)
    {
        try
        {
            if (HasLiveActiveBoss())
                return Result(false, error: "Another BloodyBoss encounter is already active.");

            var name = bossName;
            if (string.Equals(mode, "random", StringComparison.OrdinalIgnoreCase))
            {
                var eligible = Bosses()
                    .Where(boss => !Get<bool>(boss, "bossSpawn") && Get<float>(boss, "Lifetime") > 0)
                    .ToArray();
                if (eligible.Length == 0)
                    return Result(false, error: "No inactive configured encounters are eligible.");
                name = Get<string>(eligible[System.Random.Shared.Next(eligible.Length)], "name");
            }

            return SpawnNearRandomPlayer(new List<string>
            {
                name,
                minimumDistance.ToString(CultureInfo.InvariantCulture),
                maximumDistance.ToString(CultureInfo.InvariantCulture)
            });
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    private static bool HasLiveActiveBoss()
    {
        var repairedStaleState = false;
        foreach (var boss in Bosses().Where(item => Get<bool>(item, "bossSpawn")))
        {
            try
            {
                var entityExists = Convert.ToBoolean(InvokeInstance(boss, "GetBossEntity"));
                if (!entityExists)
                {
                    Set(boss, "bossSpawn", false);
                    repairedStaleState = true;
                    Plugin.BridgeLog.LogWarning(
                        $"ql cleared stale active state for {Get<string>(boss, "name")}: the boss entity no longer exists.");
                    continue;
                }

                var lifetime = Get<float>(boss, "Lifetime");
                var lastSpawn = Get<DateTime>(boss, "LastSpawn");
                if (lifetime > 0 && lastSpawn > DateTime.MinValue &&
                    DateTime.Now >= lastSpawn.AddSeconds(lifetime + 5))
                {
                    var sender = FirstKnownUserEntity();
                    InvokeInstance(boss, "RemoveIcon", sender);
                    InvokeInstance(boss, "DespawnBoss", sender);
                    repairedStaleState = true;
                    Plugin.BridgeLog.LogWarning(
                        $"ql force-expired overdue encounter {Get<string>(boss, "name")} after its {lifetime:F0}s lifetime.");
                    continue;
                }

                if (repairedStaleState) InvokeStatic(RequiredBossDatabaseType(), "saveDatabase");
                return true;
            }
            catch (Exception exception)
            {
                Plugin.BridgeLog.LogError(
                    $"ql could not verify active encounter {Get<string>(boss, "name")}: {exception}");
                return true;
            }
        }
        if (repairedStaleState) InvokeStatic(RequiredBossDatabaseType(), "saveDatabase");
        return false;
    }

    [RconCommand("bb.despawn", "Despawn an active BloodyBoss encounter.", "<boss name>")]
    public static string Despawn(List<string> bossName)
    {
        try
        {
            var name = Join(bossName);
            var boss = FindBoss(name);
            if (boss == null) return Result(false, error: "Encounter not found.");
            if (!Get<bool>(boss, "bossSpawn")) return Result(false, error: "Encounter is not active.");
            var sender = FirstKnownUserEntity();
            InvokeInstance(boss, "RemoveIcon", sender);
            InvokeInstance(boss, "DespawnBoss", sender);
            Set(boss, "bossSpawn", false);
            InvokeStatic(RequiredBossDatabaseType(), "saveDatabase");
            return Result(true, Snapshot(boss), $"{name} despawned.");
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    [RconCommand("bb.pause", "Pause an encounter's scheduled timer.", "<boss name>")]
    public static string Pause(List<string> bossName) => SetPaused(Join(bossName), true);

    [RconCommand("bb.resume", "Resume an encounter's scheduled timer.", "<boss name>")]
    public static string Resume(List<string> bossName) => SetPaused(Join(bossName), false);

    private static string SetPaused(string name, bool paused)
    {
        try
        {
            var boss = FindBoss(name);
            if (boss == null) return Result(false, error: "Encounter not found.");
            Set(boss, "IsPaused", paused);
            Set(boss, "PausedAt", paused ? DateTime.Now : null);
            InvokeStatic(RequiredBossDatabaseType(), "saveDatabase");
            return Result(true, Snapshot(boss), paused ? $"{name} paused." : $"{name} resumed.");
        }
        catch (Exception exception)
        {
            return Failure(exception);
        }
    }

    private static Assembly BossAssembly() => AppDomain.CurrentDomain.GetAssemblies()
        .FirstOrDefault(item => string.Equals(item.GetName().Name, "BloodyBoss", StringComparison.OrdinalIgnoreCase))
        ?? throw new InvalidOperationException("BloodyBoss is not loaded.");

    private static Type? BossDatabaseType()
    {
        try { return BossAssembly().GetType("BloodyBoss.DB.Database", false); }
        catch { return null; }
    }

    private static Type RequiredBossDatabaseType() => BossDatabaseType()
        ?? throw new InvalidOperationException("BloodyBoss database is unavailable.");

    private static IEnumerable<object> Bosses()
    {
        var value = RequiredBossDatabaseType().GetProperty("BOSSES", StaticFlags)?.GetValue(null) as IEnumerable
            ?? throw new InvalidOperationException("BloodyBoss encounters are not initialized.");
        return value.Cast<object>();
    }

    private static object? FindBoss(string name) => Bosses().FirstOrDefault(item =>
        string.Equals(Get<string>(item, "name"), name, StringComparison.OrdinalIgnoreCase));

    private static object FirstKnownUserEntity()
    {
        var core = AppDomain.CurrentDomain.GetAssemblies()
            .FirstOrDefault(item => string.Equals(item.GetName().Name, "Bloody.Core", StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidOperationException("Bloody.Core is not loaded.");
        var gameData = core.GetType("Bloody.Core.GameData.v1.GameData", true)!;
        var users = gameData.GetProperty("Users", StaticFlags)?.GetValue(null)
            ?? throw new InvalidOperationException("Bloody.Core users are unavailable.");
        var all = users.GetType().GetProperty("All", InstanceFlags)?.GetValue(users) as IEnumerable
            ?? throw new InvalidOperationException("Bloody.Core user records are unavailable.");
        var first = all.Cast<object>().FirstOrDefault()
            ?? throw new InvalidOperationException("BloodyBoss requires at least one known server character before an encounter can spawn.");
        return first.GetType().GetProperty("Entity", InstanceFlags)?.GetValue(first)
            ?? throw new InvalidOperationException("The stored server character has no entity reference.");
    }

    private static IEnumerable<OnlineTarget> OnlineTargets()
    {
        var core = AppDomain.CurrentDomain.GetAssemblies()
            .FirstOrDefault(item => string.Equals(item.GetName().Name, "Bloody.Core", StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidOperationException("Bloody.Core is not loaded.");
        var gameData = core.GetType("Bloody.Core.GameData.v1.GameData", true)!;
        var users = gameData.GetProperty("Users", StaticFlags)?.GetValue(null)
            ?? throw new InvalidOperationException("Bloody.Core users are unavailable.");
        var online = users.GetType().GetProperty("Online", InstanceFlags)?.GetValue(users) as IEnumerable
            ?? throw new InvalidOperationException("Bloody.Core online users are unavailable.");
        var entityManager = ServerWorld().EntityManager;
        foreach (var record in online.Cast<object>())
        {
            var entityValue = record.GetType().GetProperty("Entity", InstanceFlags)?.GetValue(record);
            if (entityValue is not Entity entity || entity == Entity.Null || !entityManager.Exists(entity) ||
                !entityManager.HasComponent<LocalToWorld>(entity)) continue;
            var nameValue = record.GetType().GetProperty("CharacterName", InstanceFlags)?.GetValue(record);
            var name = nameValue?.ToString()?.Trim();
            if (string.IsNullOrWhiteSpace(name)) name = "online player";
            yield return new OnlineTarget(entity, name, entityManager.GetComponentData<LocalToWorld>(entity).Position);
        }
    }

    private static World ServerWorld() => World.s_AllWorlds.ToArray()
        .FirstOrDefault(world => world.Name == "Server")
        ?? throw new InvalidOperationException("The V Rising server world is not initialized.");

    private static object Snapshot(object boss, object? placement = null) => new Dictionary<string, object?>
    {
        ["name"] = Get<string>(boss, "name"),
        ["prefabGuid"] = Get<int>(boss, "PrefabGUID"),
        ["level"] = Get<int>(boss, "level"),
        ["multiplier"] = Get<int>(boss, "multiplier"),
        ["lifetime"] = Get<float>(boss, "Lifetime"),
        ["hour"] = Get<string>(boss, "Hour"),
        ["x"] = Get<float>(boss, "x"),
        ["y"] = Get<float>(boss, "y"),
        ["z"] = Get<float>(boss, "z"),
        ["active"] = Get<bool>(boss, "bossSpawn"),
        ["paused"] = Get<bool>(boss, "IsPaused"),
        ["consecutiveSpawns"] = Get<int>(boss, "ConsecutiveSpawns"),
        ["difficultyMultiplier"] = Get<float>(boss, "CurrentDifficultyMultiplier"),
        ["placement"] = placement
    };

    private sealed record OnlineTarget(Entity Entity, string Name, float3 Position);

    private static T Get<T>(object target, string name)
    {
        var property = target.GetType().GetProperty(name, InstanceFlags)
            ?? throw new MissingMemberException(target.GetType().FullName, name);
        var value = property.GetValue(target);
        if (value == null) return default!;
        return (T)Convert.ChangeType(value, typeof(T));
    }

    private static void Set(object target, string name, object? value)
    {
        var property = target.GetType().GetProperty(name, InstanceFlags)
            ?? throw new MissingMemberException(target.GetType().FullName, name);
        property.SetValue(target, value);
    }

    private static object? InvokeStatic(Type type, string name, params object?[] arguments)
    {
        var method = type.GetMethods(StaticFlags).FirstOrDefault(item =>
            item.Name == name && item.GetParameters().Length == arguments.Length)
            ?? throw new MissingMethodException(type.FullName, name);
        return method.Invoke(null, arguments);
    }

    private static object? InvokeInstance(object target, string name, params object?[] arguments)
    {
        var method = target.GetType().GetMethods(InstanceFlags).FirstOrDefault(item =>
            item.Name == name && item.GetParameters().Length == arguments.Length)
            ?? throw new MissingMethodException(target.GetType().FullName, name);
        return method.Invoke(target, arguments);
    }

    private static string CompassDirection(float3 origin, float3 destination)
    {
        var angle = Math.Atan2(destination.x - origin.x, destination.z - origin.z);
        var index = ((int)Math.Round(angle / (Math.PI / 4)) % 8 + 8) % 8;
        return new[] {"north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"}[index];
    }

    private static string Join(List<string> parts) => string.Join(" ", parts ?? new List<string>()).Trim();

    private static string Result(bool ok, object? data = null, string? message = null, string? error = null) =>
        JsonSerializer.Serialize(new {ok, data, message, error});

    private static string Failure(Exception exception)
    {
        var cause = exception is TargetInvocationException && exception.InnerException != null
            ? exception.InnerException : exception;
        Plugin.BridgeLog.LogError($"ql BloodyBoss command failed: {cause}");
        return Result(false, error: "The BloodyBoss command failed. Check the server log for details.");
    }
}
