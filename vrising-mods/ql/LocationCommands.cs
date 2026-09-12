using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using BepInEx;
using ProjectM;
using ProjectM.CastleBuilding;
using ProjectM.Pathfinding;
using ProjectM.Terrain;
using ProjectM.Tiles;
using ScarletRCON.Shared;
using Stunlock.Core;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Unity.Transforms;
using CollisionFilter = Unity.Physics.CollisionFilter;
using PhysicsWorldSingleton = Unity.Physics.PhysicsWorldSingleton;
using QueryInteraction = Unity.Physics.QueryInteraction;
using RaycastInput = Unity.Physics.RaycastInput;

namespace QuestLog.QL;

[RconCommandCategory("QuestLog - Encounter Locations")]
public static class LocationCommands
{
    private const int SchemaVersion = 1;
    private const int MaximumLocations = 300;
    // Structures and teleporters are ordinary parts of the playable world.
    // Keep encounter bodies off their immediate footprint without treating the
    // surrounding roads and wilderness as a giant no-spawn zone.
    private const float CastleStructureClearance = 14f;
    private const float CastleHeartClearance = 20f;
    private const float WaypointClearance = 12f;
    private const float StartExitClearance = 16f;
    private const float CandidateSeparation = 65f;
    private const float LiveTerrainAnchorRadius = 45f;
    private const float LiveTerrainNearestAnchor = 25f;
    private const string RelativeCatalogPath = "QuestLogQL/EncounterLocations.json";
    private const EntityQueryOptions SpawnQueryOptions =
        EntityQueryOptions.IncludeDisabledEntities |
        EntityQueryOptions.IgnoreComponentEnabledState |
        EntityQueryOptions.IncludeSpawnTag;
    private static readonly object CatalogLock = new();

    [RconCommand("loc.scan", "Scan game-authored spawn regions for ranked encounter locations.")]
    public static string Scan()
    {
        try
        {
            var catalog = BuildCatalog();
            SaveCatalog(catalog);
            return Result(true, new
            {
                catalog.generatedUtc,
                catalog.scannedSpawnRegions,
                catalog.scannedSpawnPoints,
                catalog.scanDiagnostics,
                count = catalog.locations.Count,
                grades = catalog.locations.GroupBy(item => item.grade)
                    .ToDictionary(group => group.Key, group => group.Count())
            }, $"Found {catalog.locations.Count} ranked encounter locations.");
        }
        catch (Exception exception)
        {
            return Failure("scan", exception);
        }
    }

    [RconCommand("loc.status", "Show the cached encounter-location scan status.")]
    public static string Status()
    {
        try
        {
            var catalog = LoadCatalog();
            return Result(true, catalog == null
                ? new {available = false, count = 0, path = RelativeCatalogPath}
                : new
                {
                    available = true,
                    count = catalog.locations.Count,
                    catalog.generatedUtc,
                    catalog.scannedSpawnRegions,
                    catalog.scannedSpawnPoints,
                    catalog.scanDiagnostics,
                    path = RelativeCatalogPath
                });
        }
        catch (Exception exception)
        {
            return Failure("status", exception);
        }
    }

    [RconCommand("loc.list", "List a compact summary of the highest-ranked encounter locations.")]
    public static string List()
    {
        try
        {
            var catalog = LoadCatalog();
            if (catalog == null) return Result(false, error: "No location scan exists. Run ql.loc.scan first.");
            return Result(true, new
            {
                count = catalog.locations.Count,
                catalog.generatedUtc,
                locations = catalog.locations.Take(25).Select(Snapshot).ToArray()
            });
        }
        catch (Exception exception)
        {
            return Failure("list", exception);
        }
    }

    [RconCommand("loc.validate", "Revalidate a cached encounter location against the live world.", "<location id>")]
    public static string Validate(string locationId)
    {
        try
        {
            var id = (locationId ?? string.Empty).Trim();
            if (id.Length is < 8 or > 32 || id.Any(character =>
                    !((character >= 'a' && character <= 'z') || (character >= 'A' && character <= 'Z') ||
                      (character >= '0' && character <= '9') || character == '-')))
                return Result(false, error: "Invalid location identifier.");
            var catalog = LoadCatalog();
            var location = catalog?.locations.FirstOrDefault(item => string.Equals(item.id, id, StringComparison.Ordinal));
            if (location == null) return Result(false, error: "Location was not found. Run a new scan and retry.");

            var exclusions = LoadExclusions(ServerWorld().EntityManager);
            var point = new float3(location.x, location.y, location.z);
            var block = FindBlockingExclusion(point, exclusions);
            if (block != null)
                return Result(false, error: $"Location is now too close to {block.label}. Run a new scan and choose another location.");

            return Result(true, Snapshot(location), "Location passed the live castle and waypoint safety check.");
        }
        catch (Exception exception)
        {
            return Failure("validate", exception);
        }
    }

    internal static SafeSpawnLocation FindSafeSpawnNear(
        float3 center,
        float minimumDistance,
        float maximumDistance,
        int bossPrefabGuid)
    {
        if (!IsFinite(center)) throw new InvalidOperationException("The selected player's position is unavailable.");
        if (!float.IsFinite(minimumDistance) || !float.IsFinite(maximumDistance) ||
            minimumDistance < 15f || maximumDistance < minimumDistance + 5f || maximumDistance > 120f)
            throw new ArgumentOutOfRangeException(nameof(maximumDistance), "The requested player-distance range is invalid.");

        var entityManager = ServerWorld().EntityManager;
        var exclusions = LoadExclusions(entityManager);
        var regions = LoadRegions(entityManager);
        var spawnData = LoadSpawnPoints(entityManager);
        var pointIndex = new PointIndex(spawnData.points, 30f);
        var navigation = LoadAiNavigation(entityManager, bossPrefabGuid);
        var candidates = new List<(float3 point, WorldRegionType region, float distance)>();

        foreach (var point in spawnData.points)
        {
            var distance = HorizontalDistance(center, point);
            if (distance < minimumDistance || distance > maximumDistance || Math.Abs(center.y - point.y) > 8f) continue;
            var region = RegionAt(point, regions);
            if (region is WorldRegionType.None or WorldRegionType.Other or WorldRegionType.StartCave) continue;
            if (FindBlockingExclusion(point, exclusions) != null) continue;

            // A game-authored point surrounded by nearby authored points is much
            // less likely to sit on a cliff edge, wall, or narrow transition.
            var nearby = pointIndex.Nearby(point, 30f, 4f);
            if (nearby.Length < 5 || OccupiedSectors(point, nearby) < 4) continue;
            if (nearby.Max(item => item.y) - nearby.Min(item => item.y) > 4.5f) continue;
            candidates.Add((point, region, distance));
        }

        // SpawnRegion points describe where the world may place many kinds of
        // entities; they are not a guarantee that this particular boss can
        // walk there. Test the boss prefab's own collision radius and terrain
        // preferences against the live tile world, and require a complete path
        // back toward the selected player. This rejects shallow water, isolated
        // islands, and pockets cut off by cliffs or scenery.
        foreach (var selected in candidates.OrderBy(_ => System.Random.Shared.Next()).Take(64))
        {
            if (!CanBossReach(navigation, selected.point, center)) continue;
            return new SafeSpawnLocation(
                selected.point, RegionDisplay(selected.region), selected.distance,
                "AI-reachable game-authored spawn anchor"
            );
        }

        var terrainCandidate = FindLiveTerrainSpawn(
            entityManager, center, minimumDistance, maximumDistance, regions, exclusions, pointIndex, navigation
        );
        if (terrainCandidate != null) return terrainCandidate;

        throw new InvalidOperationException(
            "No playable spawn area was found around the selected player's live position in that " +
            "distance range. Try a wider range or move away from a castle, shoreline, or start area."
        );
    }

    private static SafeSpawnLocation? FindLiveTerrainSpawn(
        EntityManager entityManager,
        float3 center,
        float minimumDistance,
        float maximumDistance,
        List<RegionPolygon> regions,
        ExclusionIndex exclusions,
        PointIndex pointIndex,
        AiNavigationContext navigation)
    {
        var physicsQuery = entityManager.CreateEntityQuery(ComponentType.ReadOnly<PhysicsWorldSingleton>());
        try
        {
            if (physicsQuery.IsEmptyIgnoreFilter) return null;
            var physics = physicsQuery.GetSingleton<PhysicsWorldSingleton>();
            var candidates = new List<SafeSpawnLocation>();
            for (var attempt = 0; attempt < 72; attempt++)
            {
                var angle = System.Random.Shared.NextDouble() * Math.PI * 2;
                var radius = Math.Sqrt(
                    minimumDistance * minimumDistance + System.Random.Shared.NextDouble() *
                    (maximumDistance * maximumDistance - minimumDistance * minimumDistance)
                );
                var guess = new float3(
                    center.x + (float)(Math.Cos(angle) * radius),
                    center.y,
                    center.z + (float)(Math.Sin(angle) * radius)
                );
                if (!TryProjectToGround(physics, guess, out var point, out var normal)) continue;
                if (normal.y < 0.82f || Math.Abs(point.y - center.y) > 12f) continue;
                var region = RegionAt(point, regions);
                if (region is WorldRegionType.None or WorldRegionType.Other or WorldRegionType.StartCave) continue;
                if (FindBlockingExclusion(point, exclusions) != null) continue;

                // Collision geometry and broad world-region polygons extend past
                // the playable shoreline. Require a dense, multi-directional
                // cluster of game-authored spawn anchors before accepting a live
                // terrain projection so ocean floors and map-edge geometry cannot
                // masquerade as safe ground.
                var anchors = pointIndex.Nearby(point, LiveTerrainAnchorRadius, 6f);
                if (anchors.Length < 4 ||
                    anchors.Min(anchor => HorizontalDistance(point, anchor)) > LiveTerrainNearestAnchor ||
                    OccupiedSectors(point, anchors) < 3) continue;
                if (!HasStableGround(physics, point, region, regions)) continue;

                // Test the standing volume above the ground, not the ground surface itself.
                if (physics.CheckCapsule(
                    point + new float3(0f, 1.1f, 0f),
                    point + new float3(0f, 3.8f, 0f),
                    0.8f,
                    CollisionFilter.Default,
                    QueryInteraction.IgnoreTriggers
                )) continue;
                if (!CanBossReach(navigation, point, center)) continue;

                candidates.Add(new SafeSpawnLocation(
                    point,
                    RegionDisplay(region),
                    HorizontalDistance(center, point),
                    "AI-reachable live terrain projection"
                ));
            }
            return candidates.Count == 0
                ? null
                : candidates[System.Random.Shared.Next(candidates.Count)];
        }
        finally
        {
            physicsQuery.Dispose();
        }
    }

    private static AiNavigationContext LoadAiNavigation(EntityManager entityManager, int bossPrefabGuid)
    {
        // TileWorldSingleton is owned by an unmanaged ECS system entity in the
        // dedicated server world. Default queries intentionally exclude system
        // entities, which made the navigation world appear absent at runtime.
        var tileWorldQuery = entityManager.CreateEntityQuery(new EntityQueryDesc
        {
            All = new[] {ComponentType.ReadOnly<TileWorldSingleton>()},
            Options = EntityQueryOptions.IncludeSystems
        });
        try
        {
            if (tileWorldQuery.IsEmptyIgnoreFilter)
                throw new InvalidOperationException("The live AI navigation world is unavailable.");
            var tileWorld = tileWorldQuery.GetSingleton<TileWorldSingleton>().GetTileWorld();

            var profileQuery = entityManager.CreateEntityQuery(new EntityQueryDesc
            {
                All = new[]
                {
                    ComponentType.ReadOnly<PrefabGUID>(),
                    ComponentType.ReadOnly<MapCollision>(),
                    ComponentType.ReadOnly<Pathfinder>()
                },
                Options = SpawnQueryOptions | EntityQueryOptions.IncludePrefab
            });
            var entities = profileQuery.ToEntityArray(Allocator.Temp);
            try
            {
                foreach (var entity in entities)
                {
                    if (entityManager.GetComponentData<PrefabGUID>(entity).GuidHash != bossPrefabGuid) continue;
                    return new AiNavigationContext(
                        tileWorld,
                        entityManager.GetComponentData<MapCollision>(entity),
                        entityManager.GetComponentData<Pathfinder>(entity)
                    );
                }
            }
            finally
            {
                entities.Dispose();
                profileQuery.Dispose();
            }
        }
        finally
        {
            tileWorldQuery.Dispose();
        }

        throw new InvalidOperationException(
            "The selected encounter prefab has no walking-navigation profile and cannot be placed safely."
        );
    }

    private static bool CanBossReach(AiNavigationContext context, float3 startPoint, float3 targetPoint)
    {
        var tileWorld = context.tileWorld;
        var mapCollision = context.mapCollision;
        var terrainData = context.pathfinder.TerrainData;
        var start = startPoint;
        NativeList<TileCoordinate> waypoints = default;
        try
        {
            if (!PathfindingUtility.TryFindValidTile(
                    start, mapCollision.Radius, ref terrainData, ref tileWorld, out _))
                return false;

            return PathfindingUtility.TryPathSynchronously(
                ref tileWorld,
                ref start,
                ref mapCollision,
                targetPoint,
                Math.Max(context.pathfinder.MaxExpansions, 2048),
                context.pathfinder.UseSmoothing,
                ref terrainData,
                out waypoints
            ) && waypoints.IsCreated && waypoints.Length > 0;
        }
        catch (Exception exception)
        {
            Plugin.BridgeLog.LogWarning($"ql rejected an encounter point after AI path validation failed: {exception.Message}");
            return false;
        }
        finally
        {
            if (waypoints.IsCreated) waypoints.Dispose();
        }
    }

    private static bool TryProjectToGround(
        PhysicsWorldSingleton physics, float3 guess, out float3 point, out float3 normal)
    {
        var input = new RaycastInput
        {
            Start = guess + new float3(0f, 35f, 0f),
            End = guess - new float3(0f, 45f, 0f),
            Filter = CollisionFilter.Default
        };
        if (physics.CastRay(input, out var hit))
        {
            point = hit.Position;
            normal = hit.SurfaceNormal;
            return IsFinite(point) && IsFinite(normal);
        }
        point = default;
        normal = default;
        return false;
    }

    private static bool HasStableGround(
        PhysicsWorldSingleton physics,
        float3 center,
        WorldRegionType expectedRegion,
        List<RegionPolygon> regions)
    {
        var heights = new List<float> {center.y};
        foreach (var offset in new[]
        {
            new float3(2.5f, 0f, 0f), new float3(-2.5f, 0f, 0f),
            new float3(0f, 0f, 2.5f), new float3(0f, 0f, -2.5f)
        })
        {
            if (!TryProjectToGround(physics, center + offset, out var point, out var normal) ||
                normal.y < 0.78f || RegionAt(point, regions) != expectedRegion)
                return false;
            heights.Add(point.y);
        }
        return heights.Max() - heights.Min() <= 1.75f;
    }

    private static LocationCatalog BuildCatalog()
    {
        var entityManager = ServerWorld().EntityManager;
        var regions = LoadRegions(entityManager);
        var exclusions = LoadExclusions(entityManager);
        var spawnData = LoadSpawnPoints(entityManager);
        var diagnostics = new ScanDiagnostics
        {
            spawnRegionEntities = CountEntities<SpawnRegion>(entityManager),
            spawnPointBuffers = spawnData.bufferCount,
            rawSpawnPoints = spawnData.rawPointCount,
            uniqueSpawnPoints = spawnData.points.Length,
            regionPolygons = regions.Count,
            protectedEntities = exclusions.Count
        };
        var rawCandidates = new List<LocationCandidate>();
        var pointIndex = new PointIndex(spawnData.points, 40f);
        foreach (var point in spawnData.points)
        {
            var region = RegionAt(point, regions);
            if (region is WorldRegionType.None or WorldRegionType.Other or WorldRegionType.StartCave)
            {
                diagnostics.rejectedUnmappedRegion++;
                continue;
            }
            var block = FindBlockingExclusion(point, exclusions);
            if (block != null)
            {
                diagnostics.rejectedProtectedArea++;
                continue;
            }

            var nearby = pointIndex.Nearby(point, 38f, 5f);
            if (nearby.Length < 5)
            {
                diagnostics.rejectedLowDensity++;
                continue;
            }
            var sectors = OccupiedSectors(point, nearby);
            if (sectors < 4)
            {
                diagnostics.rejectedNarrowLayout++;
                continue;
            }
            var elevationSpread = nearby.Max(item => item.y) - nearby.Min(item => item.y);
            if (elevationSpread > 4.5f)
            {
                diagnostics.rejectedUnevenTerrain++;
                continue;
            }

            var nearestExclusion = exclusions.NearestDistance(point, 1200f);
            var arenaRadius = Math.Clamp(18f + sectors * 2f + Math.Min(nearby.Length, 12), 28f, 46f);
            var score = (int)Math.Clamp(
                46 + sectors * 5 + Math.Min(nearby.Length, 14) * 2 - elevationSpread * 5 + Math.Min(nearestExclusion / 150f, 8f),
                0,
                100
            );
            if (score < 70)
            {
                diagnostics.rejectedLowScore++;
                continue;
            }
            rawCandidates.Add(new LocationCandidate
            {
                id = StableId(region.ToString(), point),
                region = RegionDisplay(region),
                x = Round(point.x),
                y = Round(point.y),
                z = Round(point.z),
                score = score,
                grade = score >= 88 ? "A" : score >= 78 ? "B" : "C",
                arenaRadius = Round(arenaRadius),
                nearbySpawnPoints = nearby.Length,
                elevationSpread = Round(elevationSpread),
                nearestProtectedDistance = Round(nearestExclusion),
                source = "game-authored spawn point buffer",
                adminApproved = false
            });
        }
        diagnostics.rankedBeforeSeparation = rawCandidates.Count;

        var selected = new List<LocationCandidate>();
        foreach (var candidate in rawCandidates
            .OrderByDescending(item => item.score)
            .ThenBy(item => item.region)
            .ThenBy(item => item.id))
        {
            var point = new float3(candidate.x, candidate.y, candidate.z);
            if (selected.Any(existing => HorizontalDistance(point, new float3(existing.x, existing.y, existing.z)) < CandidateSeparation))
                continue;
            selected.Add(candidate);
            if (selected.Count >= MaximumLocations) break;
        }
        diagnostics.selectedLocations = selected.Count;

        return new LocationCatalog
        {
            schemaVersion = SchemaVersion,
            generatedUtc = DateTime.UtcNow.ToString("O"),
            scannedSpawnRegions = diagnostics.spawnRegionEntities,
            scannedSpawnPoints = diagnostics.uniqueSpawnPoints,
            scanDiagnostics = diagnostics,
            locations = selected
        };
    }

    private static int CountEntities<T>(EntityManager entityManager) where T : unmanaged
    {
        var query = CreateSpawnQuery<T>(entityManager);
        var entities = query.ToEntityArray(Allocator.Temp);
        try { return entities.Length; }
        finally { entities.Dispose(); query.Dispose(); }
    }

    private static EntityQuery CreateSpawnQuery<T>(EntityManager entityManager) where T : unmanaged =>
        entityManager.CreateEntityQuery(new EntityQueryDesc
        {
            All = new[] {ComponentType.ReadOnly<T>()},
            Options = SpawnQueryOptions
        });

    private static SpawnPointScan LoadSpawnPoints(EntityManager entityManager)
    {
        var points = new List<float3>();
        var unique = new HashSet<(int x, int y, int z)>();
        var rawPointCount = 0;
        var query = CreateSpawnQuery<SpawnPointBuffer>(entityManager);
        var entities = query.ToEntityArray(Allocator.Temp);
        var bufferCount = entities.Length;
        try
        {
            foreach (var entity in entities)
            {
                var nativePoints = entityManager.GetBuffer<SpawnPointBuffer>(entity, true).ToNativeArray(Allocator.Temp);
                try
                {
                    foreach (var item in nativePoints)
                    {
                        rawPointCount++;
                        var point = item.WorldPosition;
                        if (!IsFinite(point)) continue;
                        var key = (
                            (int)MathF.Round(point.x * 10f),
                            (int)MathF.Round(point.y * 10f),
                            (int)MathF.Round(point.z * 10f)
                        );
                        if (unique.Add(key)) points.Add(point);
                    }
                }
                finally { nativePoints.Dispose(); }
            }
        }
        finally { entities.Dispose(); query.Dispose(); }
        return new SpawnPointScan(bufferCount, rawPointCount, points.ToArray());
    }

    private static List<RegionPolygon> LoadRegions(EntityManager entityManager)
    {
        var result = new List<RegionPolygon>();
        var query = entityManager.CreateEntityQuery(
            ComponentType.ReadOnly<WorldRegionPolygon>(),
            ComponentType.ReadOnly<WorldRegionPolygonVertex>()
        );
        var entities = query.ToEntityArray(Allocator.Temp);
        try
        {
            foreach (var entity in entities)
            {
                var polygon = entityManager.GetComponentData<WorldRegionPolygon>(entity);
                var nativeVertices = entityManager.GetBuffer<WorldRegionPolygonVertex>(entity, true).ToNativeArray(Allocator.Temp);
                float2[] vertices;
                try { vertices = nativeVertices.ToArray().Select(item => item.VertexPos).ToArray(); }
                finally { nativeVertices.Dispose(); }
                if (vertices.Length >= 3) result.Add(new RegionPolygon(polygon.WorldRegion, polygon.PolygonBounds.Min, polygon.PolygonBounds.Max, vertices));
            }
        }
        finally { entities.Dispose(); query.Dispose(); }
        return result;
    }

    private static ExclusionIndex LoadExclusions(EntityManager entityManager)
    {
        var result = new ExclusionIndex(128f);
        AddWorldTransformExclusions<CastleFloor>(entityManager, result, CastleStructureClearance, "a castle floor");
        AddExclusions<CastleHeartConnection>(entityManager, result, CastleStructureClearance, "a player castle");
        AddExclusions<CastleHeart>(entityManager, result, CastleHeartClearance, "a castle heart");
        AddExclusions<CastleWaypoint>(entityManager, result, WaypointClearance, "a waygate");
        AddExclusions<ReturnToNetherWaypoint>(entityManager, result, WaypointClearance, "a protected waypoint");
        AddExclusions<StartGraveyardExitWaypoint>(entityManager, result, StartExitClearance, "the starting exit");
        return result;
    }

    private static void AddExclusions<T>(EntityManager entityManager, ExclusionIndex output, float radius, string label) where T : unmanaged
    {
        var query = entityManager.CreateEntityQuery(ComponentType.ReadOnly<T>(), ComponentType.ReadOnly<Translation>());
        var entities = query.ToEntityArray(Allocator.Temp);
        try
        {
            foreach (var entity in entities)
            {
                var position = entityManager.GetComponentData<Translation>(entity).Value;
                if (IsFinite(position)) output.Add(new Exclusion(position, radius, label));
            }
        }
        finally { entities.Dispose(); query.Dispose(); }
    }

    private static void AddWorldTransformExclusions<T>(
        EntityManager entityManager,
        ExclusionIndex output,
        float radius,
        string label) where T : unmanaged
    {
        var query = entityManager.CreateEntityQuery(
            ComponentType.ReadOnly<T>(), ComponentType.ReadOnly<LocalToWorld>()
        );
        var entities = query.ToEntityArray(Allocator.Temp);
        try
        {
            foreach (var entity in entities)
            {
                var position = entityManager.GetComponentData<LocalToWorld>(entity).Position;
                if (IsFinite(position)) output.Add(new Exclusion(position, radius, label));
            }
        }
        finally { entities.Dispose(); query.Dispose(); }
    }

    private static Exclusion? FindBlockingExclusion(float3 point, ExclusionIndex exclusions) => exclusions.FindBlock(point);

    private static WorldRegionType RegionAt(float3 point, List<RegionPolygon> regions)
    {
        foreach (var region in regions)
        {
            if (point.x < region.min.x || point.x > region.max.x || point.z < region.min.z || point.z > region.max.z) continue;
            if (PointInPolygon(point.xz, region.vertices)) return region.type;
        }
        return WorldRegionType.None;
    }

    private static bool PointInPolygon(float2 point, float2[] vertices)
    {
        var inside = false;
        for (var index = 0; index < vertices.Length; index++)
        {
            var previous = index == 0 ? vertices.Length - 1 : index - 1;
            var a = vertices[index];
            var b = vertices[previous];
            if ((a.y > point.y) == (b.y > point.y)) continue;
            if (point.x < (b.x - a.x) * (point.y - a.y) / (b.y - a.y) + a.x) inside = !inside;
        }
        return inside;
    }

    private static int OccupiedSectors(float3 center, IEnumerable<float3> points)
    {
        var sectors = new bool[8];
        foreach (var point in points)
        {
            var dx = point.x - center.x;
            var dz = point.z - center.z;
            if (dx * dx + dz * dz < 16f) continue;
            var angle = Math.Atan2(dz, dx);
            var sector = (int)Math.Floor((angle + Math.PI) / (Math.PI * 2) * sectors.Length) % sectors.Length;
            sectors[Math.Clamp(sector, 0, sectors.Length - 1)] = true;
        }
        return sectors.Count(value => value);
    }

    private static World ServerWorld() => World.s_AllWorlds.ToArray()
        .FirstOrDefault(world => world.Name == "Server")
        ?? throw new InvalidOperationException("The V Rising server world is not initialized.");

    private static string CatalogPath()
    {
        var path = Path.Combine(Paths.ConfigPath, RelativeCatalogPath.Replace('/', Path.DirectorySeparatorChar));
        var root = Path.GetFullPath(Paths.ConfigPath) + Path.DirectorySeparatorChar;
        var full = Path.GetFullPath(path);
        if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Invalid location catalog path.");
        return full;
    }

    private static void SaveCatalog(LocationCatalog catalog)
    {
        lock (CatalogLock)
        {
            var path = CatalogPath();
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            var temporary = path + ".tmp";
            File.WriteAllText(temporary, JsonSerializer.Serialize(catalog, new JsonSerializerOptions {WriteIndented = true}), Encoding.UTF8);
            File.Move(temporary, path, true);
        }
    }

    private static LocationCatalog? LoadCatalog()
    {
        lock (CatalogLock)
        {
            var path = CatalogPath();
            if (!File.Exists(path)) return null;
            var info = new FileInfo(path);
            if (info.Length <= 0 || info.Length > 2 * 1024 * 1024) throw new InvalidDataException("Location catalog size is invalid.");
            var catalog = JsonSerializer.Deserialize<LocationCatalog>(File.ReadAllText(path, Encoding.UTF8));
            if (catalog?.schemaVersion != SchemaVersion || catalog.locations == null) throw new InvalidDataException("Location catalog schema is invalid.");
            return catalog;
        }
    }

    private static object Snapshot(LocationCandidate item) => new
    {
        item.id, item.region, item.x, item.y, item.z, item.score, item.grade,
        item.arenaRadius, item.nearbySpawnPoints, item.elevationSpread,
        item.nearestProtectedDistance, item.source, item.adminApproved
    };

    private static string StableId(string region, float3 point)
    {
        var input = $"{region}:{Math.Round(point.x, 1)}:{Math.Round(point.y, 1)}:{Math.Round(point.z, 1)}";
        return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(input))).ToLowerInvariant()[..16];
    }

    private static string RegionDisplay(WorldRegionType region) => region switch
    {
        WorldRegionType.FarbaneWoods => "Farbane Woods",
        WorldRegionType.DunleyFarmlands => "Dunley Farmlands",
        WorldRegionType.CursedForest => "Cursed Forest",
        WorldRegionType.HallowedMountains => "Hallowed Mountains",
        WorldRegionType.SilverlightHills => "Silverlight Hills",
        WorldRegionType.Gloomrot_South => "Gloomrot South",
        WorldRegionType.Gloomrot_North => "Gloomrot North",
        WorldRegionType.RuinsOfMortium => "Ruins of Mortium",
        WorldRegionType.Strongblade => "Oakveil Woodlands",
        _ => region.ToString()
    };

    private static float HorizontalDistance(float3 a, float3 b)
    {
        var dx = a.x - b.x;
        var dz = a.z - b.z;
        return MathF.Sqrt(dx * dx + dz * dz);
    }

    private static float Round(float value) => MathF.Round(value, 1);
    private static bool IsFinite(float3 value) => float.IsFinite(value.x) && float.IsFinite(value.y) && float.IsFinite(value.z);
    private static string Result(bool ok, object? data = null, string? message = null, string? error = null) =>
        JsonSerializer.Serialize(new {ok, data, message, error});

    private static string Failure(string operation, Exception exception)
    {
        Plugin.BridgeLog.LogError($"ql location {operation} failed: {exception}");
        return Result(false, error: "The encounter-location operation failed. Check the server log for details.");
    }

    private sealed class LocationCatalog
    {
        public int schemaVersion { get; set; }
        public string generatedUtc { get; set; } = string.Empty;
        public int scannedSpawnRegions { get; set; }
        public int scannedSpawnPoints { get; set; }
        public ScanDiagnostics scanDiagnostics { get; set; } = new();
        public List<LocationCandidate> locations { get; set; } = new();
    }

    private sealed class ScanDiagnostics
    {
        public int spawnRegionEntities { get; set; }
        public int spawnPointBuffers { get; set; }
        public int rawSpawnPoints { get; set; }
        public int uniqueSpawnPoints { get; set; }
        public int regionPolygons { get; set; }
        public int protectedEntities { get; set; }
        public int rejectedUnmappedRegion { get; set; }
        public int rejectedProtectedArea { get; set; }
        public int rejectedLowDensity { get; set; }
        public int rejectedNarrowLayout { get; set; }
        public int rejectedUnevenTerrain { get; set; }
        public int rejectedLowScore { get; set; }
        public int rankedBeforeSeparation { get; set; }
        public int selectedLocations { get; set; }
    }

    private sealed record SpawnPointScan(int bufferCount, int rawPointCount, float3[] points);

    private sealed class AiNavigationContext
    {
        internal readonly TileWorld tileWorld;
        internal readonly MapCollision mapCollision;
        internal readonly Pathfinder pathfinder;

        internal AiNavigationContext(TileWorld tileWorld, MapCollision mapCollision, Pathfinder pathfinder)
        {
            this.tileWorld = tileWorld;
            this.mapCollision = mapCollision;
            this.pathfinder = pathfinder;
        }
    }

    private sealed class LocationCandidate
    {
        public string id { get; set; } = string.Empty;
        public string region { get; set; } = string.Empty;
        public float x { get; set; }
        public float y { get; set; }
        public float z { get; set; }
        public int score { get; set; }
        public string grade { get; set; } = "C";
        public float arenaRadius { get; set; }
        public int nearbySpawnPoints { get; set; }
        public float elevationSpread { get; set; }
        public float nearestProtectedDistance { get; set; }
        public string source { get; set; } = string.Empty;
        public bool adminApproved { get; set; }
    }

    private sealed record RegionPolygon(WorldRegionType type, float3 min, float3 max, float2[] vertices);
    private sealed record Exclusion(float3 position, float radius, string label);
    internal sealed record SafeSpawnLocation(float3 point, string region, float distance, string source);

    private sealed class PointIndex
    {
        private readonly float cellSize;
        private readonly Dictionary<(int x, int z), List<float3>> cells = new();

        public PointIndex(IEnumerable<float3> points, float cellSize)
        {
            this.cellSize = cellSize;
            foreach (var point in points)
            {
                var key = Cell(point);
                if (!cells.TryGetValue(key, out var bucket)) cells[key] = bucket = new List<float3>();
                bucket.Add(point);
            }
        }

        public float3[] Nearby(float3 center, float radius, float maximumHeightDifference)
        {
            var result = new List<float3>();
            var reach = (int)Math.Ceiling(radius / cellSize);
            var origin = Cell(center);
            for (var x = origin.x - reach; x <= origin.x + reach; x++)
            for (var z = origin.z - reach; z <= origin.z + reach; z++)
            {
                if (!cells.TryGetValue((x, z), out var bucket)) continue;
                foreach (var point in bucket)
                    if (HorizontalDistance(center, point) <= radius && Math.Abs(center.y - point.y) <= maximumHeightDifference)
                        result.Add(point);
            }
            return result.ToArray();
        }

        private (int x, int z) Cell(float3 point) =>
            ((int)MathF.Floor(point.x / cellSize), (int)MathF.Floor(point.z / cellSize));
    }

    private sealed class ExclusionIndex
    {
        private readonly float cellSize;
        private readonly Dictionary<(int x, int z), List<Exclusion>> cells = new();
        public int Count { get; private set; }

        public ExclusionIndex(float cellSize) { this.cellSize = cellSize; }

        public void Add(Exclusion item)
        {
            var key = Cell(item.position);
            if (!cells.TryGetValue(key, out var bucket)) cells[key] = bucket = new List<Exclusion>();
            bucket.Add(item);
            Count++;
        }

        public Exclusion? FindBlock(float3 point)
        {
            foreach (var item in Nearby(point, 160f))
                if (HorizontalDistance(point, item.position) < item.radius) return item;
            return null;
        }

        public float NearestDistance(float3 point, float searchRadius)
        {
            var nearby = Nearby(point, searchRadius);
            return nearby.Count == 0 ? 9999f : nearby.Min(item => HorizontalDistance(point, item.position));
        }

        private List<Exclusion> Nearby(float3 point, float radius)
        {
            var result = new List<Exclusion>();
            var reach = (int)Math.Ceiling(radius / cellSize);
            var origin = Cell(point);
            for (var x = origin.x - reach; x <= origin.x + reach; x++)
            for (var z = origin.z - reach; z <= origin.z + reach; z++)
                if (cells.TryGetValue((x, z), out var bucket)) result.AddRange(bucket);
            return result;
        }

        private (int x, int z) Cell(float3 point) =>
            ((int)MathF.Floor(point.x / cellSize), (int)MathF.Floor(point.z / cellSize));
    }
}
