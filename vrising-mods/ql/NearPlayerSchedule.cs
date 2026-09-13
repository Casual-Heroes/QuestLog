using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Text.Json;
using BepInEx.Configuration;
using ScarletRCON.Shared;

namespace QuestLog.QL;

internal static class NearPlayerSchedule
{
    private const int MinimumIntervalMinutes = 1;
    private const int MaximumIntervalMinutes = 1440;
    private static ConfigEntry<bool> _enabled = null!;
    private static ConfigEntry<string> _mode = null!;
    private static ConfigEntry<string> _bossName = null!;
    private static ConfigEntry<int> _intervalMinutes = null!;
    private static ConfigEntry<float> _minimumDistance = null!;
    private static ConfigEntry<float> _maximumDistance = null!;
    private static ConfigEntry<long> _nextRunUnix = null!;
    private static IDisposable? _timer;
    private static long _retryNotBeforeUnix;

    internal static void Initialize()
    {
        var config = Plugin.BridgeConfig;
        _enabled = config.Bind("Near Player Schedule", "Enabled", false,
            "Spawn BloodyBoss encounters near a random online player on an interval.");
        _mode = config.Bind("Near Player Schedule", "Mode", "selected",
            "Encounter selection mode: selected or random.");
        _bossName = config.Bind("Near Player Schedule", "BossName", "",
            "Encounter name used in selected mode.");
        _intervalMinutes = config.Bind("Near Player Schedule", "IntervalMinutes", 60,
            "Minutes between successful scheduled spawns.");
        _minimumDistance = config.Bind("Near Player Schedule", "MinimumDistance", 25f,
            "Minimum distance from the selected online player.");
        _maximumDistance = config.Bind("Near Player Schedule", "MaximumDistance", 120f,
            "Maximum distance from the selected online player.");
        _nextRunUnix = config.Bind("Near Player Schedule", "NextRunUnix", 0L,
            "UTC Unix timestamp for the next scheduled attempt.");

        try
        {
            var core = Plugin.FindLoadedAssembly("Bloody.Core")
                ?? throw new InvalidOperationException("Bloody.Core is not loaded.");
            var scheduler = core.GetType("Bloody.Core.Patch.Server.ActionScheduler", true)!;
            var method = scheduler.GetMethods(BindingFlags.Public | BindingFlags.Static)
                .First(item => item.Name == "RunActionEveryInterval" && item.GetParameters().Length == 2);
            _timer = method.Invoke(null, new object[] {(Action)Tick, 10d}) as IDisposable;
            Plugin.BridgeLog.LogInfo("ql near-player encounter scheduler initialized.");
        }
        catch (Exception exception)
        {
            Plugin.BridgeLog.LogError($"ql could not initialize the near-player scheduler: {exception}");
        }
    }

    internal static void Shutdown()
    {
        _timer?.Dispose();
        _timer = null;
    }

    internal static object Snapshot()
    {
        var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        var next = _nextRunUnix.Value;
        return new
        {
            enabled = _enabled.Value,
            mode = NormalizedMode(),
            bossName = _bossName.Value,
            intervalMinutes = _intervalMinutes.Value,
            minimumDistance = _minimumDistance.Value,
            maximumDistance = _maximumDistance.Value,
            nextRunUtc = next > 0 ? DateTimeOffset.FromUnixTimeSeconds(next).UtcDateTime.ToString("O") : null,
            secondsUntilNextRun = next > 0 ? Math.Max(0, next - now) : 0
        };
    }

    internal static object Configure(
        string mode, string bossName, int intervalMinutes, float minimumDistance, float maximumDistance)
    {
        Validate(mode, bossName, intervalMinutes, minimumDistance, maximumDistance);
        _mode.Value = mode;
        _bossName.Value = mode == "selected" ? bossName : "";
        _intervalMinutes.Value = intervalMinutes;
        _minimumDistance.Value = minimumDistance;
        _maximumDistance.Value = maximumDistance;
        _enabled.Value = true;
        _retryNotBeforeUnix = 0;
        SetNextRun(DateTimeOffset.UtcNow.ToUnixTimeSeconds() + intervalMinutes * 60L, true);
        return Snapshot();
    }

    internal static object Disable()
    {
        _enabled.Value = false;
        _nextRunUnix.Value = 0;
        _retryNotBeforeUnix = 0;
        Plugin.BridgeConfig.Save();
        return Snapshot();
    }

    private static void Validate(
        string mode, string bossName, int intervalMinutes, float minimumDistance, float maximumDistance)
    {
        if (mode != "selected" && mode != "random")
            throw new ArgumentException("Schedule mode must be selected or random.");
        if (mode == "selected" && !BloodyBossCommands.EncounterExists(bossName))
            throw new ArgumentException("The selected encounter does not exist.");
        if (intervalMinutes < MinimumIntervalMinutes || intervalMinutes > MaximumIntervalMinutes)
            throw new ArgumentException("Schedule interval must be between 1 and 1440 minutes.");
        if (!float.IsFinite(minimumDistance) || !float.IsFinite(maximumDistance) ||
            minimumDistance < 15f || minimumDistance > 80f ||
            maximumDistance < minimumDistance + 5f || maximumDistance > 120f)
            throw new ArgumentException("Distances must use a safe 15-80m minimum and a maximum at least 5m higher, up to 120m.");
    }

    private static string NormalizedMode() =>
        string.Equals(_mode.Value, "random", StringComparison.OrdinalIgnoreCase) ? "random" : "selected";

    private static void Tick()
    {
        if (!_enabled.Value) return;
        var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        if (_retryNotBeforeUnix > now) return;

        var interval = Math.Clamp(_intervalMinutes.Value, MinimumIntervalMinutes, MaximumIntervalMinutes);
        if (_nextRunUnix.Value <= 0)
        {
            SetNextRun(now + interval * 60L, true);
            return;
        }
        if (_nextRunUnix.Value > now) return;

        try
        {
            var response = BloodyBossCommands.SpawnScheduledNearPlayer(
                NormalizedMode(), _bossName.Value, _minimumDistance.Value, _maximumDistance.Value);
            using var document = JsonDocument.Parse(response);
            var root = document.RootElement;
            if (root.TryGetProperty("ok", out var ok) && ok.GetBoolean())
            {
                var message = root.TryGetProperty("message", out var messageValue)
                    ? messageValue.GetString() : "Scheduled near-player encounter spawned.";
                Plugin.BridgeLog.LogInfo($"ql near-player schedule: {message}");
                SetNextRun(now + interval * 60L, true);
                _retryNotBeforeUnix = 0;
                return;
            }

            var error = root.TryGetProperty("error", out var errorValue)
                ? errorValue.GetString() : "Spawn attempt was rejected.";
            Plugin.BridgeLog.LogWarning($"ql near-player schedule will retry: {error}");
        }
        catch (Exception exception)
        {
            Plugin.BridgeLog.LogError($"ql near-player schedule tick failed: {exception}");
        }
        _retryNotBeforeUnix = now + 60;
    }

    private static void SetNextRun(long value, bool save)
    {
        _nextRunUnix.Value = value;
        if (save) Plugin.BridgeConfig.Save();
    }
}

[RconCommandCategory("QuestLog - BloodyBoss Near Player Schedule")]
public static class NearPlayerScheduleCommands
{
    [RconCommand("bb.near-schedule.status", "Show the recurring near-player spawn schedule.")]
    public static string Status() => Result(true, NearPlayerSchedule.Snapshot());

    [RconCommand("bb.near-schedule.set-selected", "Schedule one selected encounter near a random online player.", "<boss name> <interval minutes> <minimum distance> <maximum distance>")]
    public static string SetSelected(List<string> arguments) => Configure("selected", arguments);

    [RconCommand("bb.near-schedule.set-random", "Schedule random encounters near a random online player.", "<interval minutes> <minimum distance> <maximum distance>")]
    public static string SetRandom(List<string> arguments) => Configure("random", arguments);

    [RconCommand("bb.near-schedule.disable", "Disable the recurring near-player spawn schedule.")]
    public static string Disable() => Result(true, NearPlayerSchedule.Disable(), "Near-player schedule disabled.");

    private static string Configure(string mode, List<string> arguments)
    {
        try
        {
            var required = mode == "selected" ? 4 : 3;
            if (arguments == null || arguments.Count < required)
                return Result(false, error: "Provide an interval plus minimum and maximum distances.");
            if (!int.TryParse(arguments[^3], NumberStyles.Integer, CultureInfo.InvariantCulture, out var interval) ||
                !float.TryParse(arguments[^2], NumberStyles.Float, CultureInfo.InvariantCulture, out var minimum) ||
                !float.TryParse(arguments[^1], NumberStyles.Float, CultureInfo.InvariantCulture, out var maximum))
                return Result(false, error: "Schedule interval and distances must be numbers.");
            var name = mode == "selected"
                ? string.Join(" ", arguments.Take(arguments.Count - 3)).Trim() : "";
            var snapshot = NearPlayerSchedule.Configure(mode, name, interval, minimum, maximum);
            return Result(true, snapshot,
                $"Near-player {mode} schedule enabled every {interval} minutes. The first spawn is due after one interval.");
        }
        catch (Exception exception)
        {
            return Result(false, error: exception.Message);
        }
    }

    private static string Result(bool ok, object? data = null, string? message = null, string? error = null) =>
        JsonSerializer.Serialize(new {ok, data, message, error});
}
