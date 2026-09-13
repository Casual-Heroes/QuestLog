using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using VampireCommandFramework;

namespace QuestLog.QL;

/// <summary>
/// Admin-only VCF chat aliases over the same validated methods exposed through
/// ScarletRCON. This deliberately does not expose an arbitrary console-command
/// passthrough.
/// </summary>
[CommandGroup("ql", "QuestLog server administration")]
public static class InGameCommands
{
    [Command("status", description: "Show the QuestLog bridge and integrations.", adminOnly: true)]
    public static void Status(ICommandContext ctx) => Reply(ctx, BloodyBossCommands.Status(), "status");

    [Command("list", description: "List configured BloodyBoss encounters.", adminOnly: true)]
    public static void List(ICommandContext ctx) => Reply(ctx, BloodyBossCommands.List(), "list");

    [Command("info", usage: "<boss name>", description: "Show one configured encounter.", adminOnly: true)]
    public static void Info(ICommandContext ctx, [Remainder] string bossName) =>
        Reply(ctx, BloodyBossCommands.BossStatus(One(Normalize(bossName))), "info");

    [Command("reload", description: "Reload deployed BloodyBoss encounters.", adminOnly: true)]
    public static void Reload(ICommandContext ctx) => Reply(ctx, BloodyBossCommands.Reload(), "reload");

    [Command("spawn", usage: "<boss name>", description: "Spawn a configured encounter now.", adminOnly: true)]
    public static void Spawn(ICommandContext ctx, [Remainder] string bossName) =>
        Reply(ctx, BloodyBossCommands.Spawn(One(Normalize(bossName))), "spawn");

    [Command("spawnnear", "snp", usage: "<boss name> <minimum distance> <maximum distance>", description: "Spawn near a random online player.", adminOnly: true)]
    public static void SpawnNear(ICommandContext ctx, [Remainder] string arguments) =>
        Reply(ctx, BloodyBossCommands.SpawnNearRandomPlayer(Tokenize(arguments)), "spawnnear");

    [Command("random", description: "Spawn one random inactive encounter.", adminOnly: true)]
    public static void Random(ICommandContext ctx) => Reply(ctx, BloodyBossCommands.SpawnRandom(), "random");

    [Command("despawn", usage: "<boss name>", description: "Despawn an active encounter.", adminOnly: true)]
    public static void Despawn(ICommandContext ctx, [Remainder] string bossName) =>
        Reply(ctx, BloodyBossCommands.Despawn(One(Normalize(bossName))), "despawn");

    [Command("pause", usage: "<boss name>", description: "Pause an encounter schedule.", adminOnly: true)]
    public static void Pause(ICommandContext ctx, [Remainder] string bossName) =>
        Reply(ctx, BloodyBossCommands.Pause(One(Normalize(bossName))), "pause");

    [Command("resume", usage: "<boss name>", description: "Resume an encounter schedule.", adminOnly: true)]
    public static void Resume(ICommandContext ctx, [Remainder] string bossName) =>
        Reply(ctx, BloodyBossCommands.Resume(One(Normalize(bossName))), "resume");

    [Command("locscan", description: "Scan the live map for encounter locations.", adminOnly: true)]
    public static void LocationScan(ICommandContext ctx) => Reply(ctx, LocationCommands.Scan(), "locscan");

    [Command("locstatus", description: "Show the encounter-location scan status.", adminOnly: true)]
    public static void LocationStatus(ICommandContext ctx) => Reply(ctx, LocationCommands.Status(), "locstatus");

    [Command("loclist", description: "List top ranked encounter locations.", adminOnly: true)]
    public static void LocationList(ICommandContext ctx) => Reply(ctx, LocationCommands.List(), "loclist");

    [Command("locvalidate", usage: "<location id>", description: "Validate one cached location.", adminOnly: true)]
    public static void LocationValidate(ICommandContext ctx, string locationId) =>
        Reply(ctx, LocationCommands.Validate(locationId), "locvalidate");

    [Command("vamp", description: "Show whether VAMP is loaded.", adminOnly: true)]
    public static void Vamp(ICommandContext ctx) => Reply(ctx, VampCommands.Status(), "vamp");

    private static List<string> One(string value) => new() {value};

    private static string Normalize(string value)
    {
        var normalized = (value ?? string.Empty).Trim();
        if (normalized.Length >= 2 && normalized[0] == '"' && normalized[^1] == '"')
            normalized = normalized[1..^1].Trim();
        return normalized;
    }

    private static List<string> Tokenize(string value) => Regex
        .Matches(value ?? string.Empty, "\\\"([^\\\"]*)\\\"|(\\S+)")
        .Select(match => match.Groups[1].Success ? match.Groups[1].Value : match.Groups[2].Value)
        .Where(part => !string.IsNullOrWhiteSpace(part))
        .ToList();

    private static void Reply(ICommandContext ctx, string payload, string command)
    {
        using var document = JsonDocument.Parse(payload);
        var root = document.RootElement;
        if (!root.TryGetProperty("ok", out var ok) || !ok.GetBoolean())
        {
            var error = Text(root, "error") ?? "The command failed. Check the server log.";
            throw ctx.Error(error);
        }

        var message = Text(root, "message");
        if (!string.IsNullOrWhiteSpace(message))
        {
            ctx.Reply(message);
            return;
        }

        if (!root.TryGetProperty("data", out var data) || data.ValueKind is JsonValueKind.Null or JsonValueKind.Undefined)
        {
            ctx.Reply($"ql {command} completed.");
            return;
        }

        ctx.Reply(Summarize(command, data));
    }

    private static string Summarize(string command, JsonElement data)
    {
        if (command == "status")
        {
            return $"ql v{Text(data, "version") ?? "unknown"} | BloodyBoss: {YesNo(data, "bloodyBossAvailable")} | VAMP: {YesNo(data, "vampAvailable")}";
        }
        if (command == "list" && data.TryGetProperty("bosses", out var bosses) && bosses.ValueKind == JsonValueKind.Array)
        {
            var names = bosses.EnumerateArray().Select(item => Text(item, "name")).Where(name => !string.IsNullOrWhiteSpace(name)).ToArray();
            return names.Length == 0 ? "No BloodyBoss encounters are configured." : $"Encounters ({names.Length}): {string.Join(", ", names)}";
        }
        if (command == "info")
        {
            return $"{Text(data, "name") ?? "Encounter"} | Level {Number(data, "level")} | Active: {YesNo(data, "active")} | Paused: {YesNo(data, "paused")}";
        }
        if (command == "vamp")
        {
            return $"VAMP loaded: {YesNo(data, "available")} | Version: {Text(data, "version") ?? "unknown"}";
        }
        if (data.TryGetProperty("count", out var count)) return $"ql {command} completed: {count} result(s).";
        return $"ql {command} completed successfully.";
    }

    private static string? Text(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static string Number(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) ? value.ToString() : "?";

    private static string YesNo(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind is JsonValueKind.True or JsonValueKind.False && value.GetBoolean() ? "yes" : "no";
}
