using System;
using System.Linq;
using System.Reflection;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using ScarletRCON.Shared;
using VampireCommandFramework;

namespace QuestLog.QL;

[BepInPlugin("com.casualheroes.questlog.ql", "QuestLog QL Admin Bridge", "0.3.1")]
[BepInDependency("markvaaz.ScarletRCON")]
[BepInDependency("gg.deca.VampireCommandFramework")]
[BepInDependency("trodi.Bloody.Core")]
public sealed class Plugin : BasePlugin
{
    internal static ManualLogSource BridgeLog { get; private set; } = null!;
    internal static ConfigFile BridgeConfig { get; private set; } = null!;

    internal static Assembly? FindLoadedAssembly(string simpleName) =>
        AppDomain.CurrentDomain.GetAssemblies().FirstOrDefault(assembly =>
            string.Equals(assembly.GetName().Name, simpleName, StringComparison.OrdinalIgnoreCase));

    internal static string? LoadedAssemblyVersion(Assembly? assembly)
    {
        if (assembly == null) return null;
        var informational = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()
            ?.InformationalVersion?.Split('+')[0];
        return string.IsNullOrWhiteSpace(informational)
            ? assembly.GetName().Version?.ToString()
            : informational;
    }

    public override void Load()
    {
        BridgeLog = Log;
        BridgeConfig = Config;
        RconCommandRegistrar.RegisterAll();
        CommandRegistry.RegisterAll();
        NearPlayerSchedule.Initialize();
        Log.LogInfo("QuestLog ql commands registered with ScarletRCON and VampireCommandFramework.");
    }

    public override bool Unload()
    {
        NearPlayerSchedule.Shutdown();
        RconCommandRegistrar.UnregisterAssembly();
        CommandRegistry.UnregisterAssembly();
        return true;
    }
}
