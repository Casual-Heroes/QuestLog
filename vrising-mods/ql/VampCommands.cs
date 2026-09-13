using System.Text.Json;
using ScarletRCON.Shared;

namespace QuestLog.QL;

[RconCommandCategory("QuestLog - VAMP")]
public static class VampCommands
{
    [RconCommand("vamp.status", "Show whether the VAMP framework is loaded.")]
    public static string Status()
    {
        var assembly = Plugin.FindLoadedAssembly("VAMP");
        return JsonSerializer.Serialize(new
        {
            ok = true,
            data = new
            {
                available = assembly != null,
                version = Plugin.LoadedAssemblyVersion(assembly),
                role = "V Rising API Modding Platform"
            },
            message = assembly == null
                ? "VAMP is not loaded in the current server process."
                : "VAMP is loaded."
        });
    }
}
