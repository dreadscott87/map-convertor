// Unreal2UnityImporter — drop this into any Unity project's Editor/ folder.
//
// It reads the scene.json produced by the `unreal2unity` CLI and rebuilds the
// level in the open scene: an imported geometry.obj mesh, point lights, player
// starts and teleporter markers, all already in Unity coordinates (metres,
// Y-up). Menu: Tools > Unreal2Unity > Import scene.json...
//
// Requires: copy the converter's whole output folder (geometry.obj,
// geometry.mtl and textures/) somewhere under Assets/ so Unity imports the mesh
// *and* builds one material per Unreal texture. The importer finds it by the
// `geometry` field in scene.json (looked up by file name under Assets/) and
// instantiates the imported model so those materials are kept.

#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace Unreal2Unity
{
    [Serializable] public class Meta { public string title, author, source, converter; public float uu_per_metre; }
    [Serializable] public class LightDef {
        public float[] pos; public float[] color; public float intensity; public float range;
        public string kind, effect, @class; public int light_type;
        public float period, phase, yaw, pitch, cone;
    }
    [Serializable] public class SurfaceDef {
        public string material;
        public bool translucent, modulated, two_sided, unlit, masked;
        public float[] scroll;
    }
    [Serializable] public class DecorationDef {
        public string name, @class, mesh, file, skin;
        public float[] pos; public float yaw, pitch, roll, draw_scale;
    }
    [Serializable] public class AmbientDef {
        public string name, @class, sound, file;
        public float[] pos; public float range, volume, pitch;
    }
    [Serializable] public class TriggerDef {
        public string name, @class, event_, tag, trigger_type, message, initial_state;
        public float[] pos; public string[] targets;
        public float radius, height, delay; public bool once;
    }
    [Serializable] public class NavNodeDef { public int index; public string name, @class; public float[] pos; }
    [Serializable] public class NavDef { public NavNodeDef[] nodes; public int[][] links; }
    [Serializable] public class StartDef { public float[] pos; public float yaw; }
    [Serializable] public class TeleDef { public float[] pos; public string tag; public string url; }
    [Serializable] public class PickupDef { public string @class; public float[] pos; }
    [Serializable] public class SkyDef { public string name; public string mesh; public float[] origin; public bool high_detail; public bool primary; }
    [Serializable] public class BoxDef { public float[] center; public float[] size; }
    [Serializable] public class KeyDef { public float[] position; public float yaw, pitch, roll; }
    [Serializable] public class MoverDef {
        public string name, @class, tag, mesh, initial_state, glide, encroach;
        public float[] position; public KeyDef[] keys;
        public float move_time, stay_open_time; public bool trigger_once;
    }
    [Serializable] public class AnimDef {
        public string name; public string[] frames; public float fps;
        public bool approximate; public string source_class;
    }
    [Serializable] public class ZoneProps {
        public string ZoneName, DamagePerSec, bWaterZone, bPainZone, bFogZone,
                      ZoneGravity, ZoneFluidFriction, FogColor, FogDistance;
    }
    [Serializable] public class ZoneDef {
        public int index; public string actor; public string @class;
        public bool gameplay; public ZoneProps properties; public BoxDef[] volumes;
    }

    [Serializable]
    public class Scene
    {
        public Meta meta;
        public LightDef[] lights;
        public StartDef[] player_starts;
        public TeleDef[] teleporters;
        public PickupDef[] pickups;
        public string geometry;
        public string materials_file;
        public string textures;
        public string[] materials;
        public string[] masked_textures;
        public SkyDef[] sky;
        public ZoneDef[] zones;
        public AnimDef[] animated_textures;
        public MoverDef[] movers;
        public NavDef navigation;
        public SurfaceDef[] surface_flags;
        public TriggerDef[] triggers;
        public AmbientDef[] ambient_sounds;
        public DecorationDef[] decorations;
    }

    public static class Unreal2UnityImporter
    {
        [MenuItem("Tools/Unreal2Unity/Import scene.json...")]
        public static void Import()
        {
            string path = EditorUtility.OpenFilePanel("Select scene.json", Application.dataPath, "json");
            if (string.IsNullOrEmpty(path)) return;
            Selection.activeGameObject = ImportSceneJson(path);
        }

        /// <summary>
        /// Build a level from a converter-produced scene.json. Separate from the
        /// menu command so it can be driven from a script or a batch-mode build.
        /// </summary>
        public static GameObject ImportSceneJson(string path)
        {
            var scene = JsonUtility.FromJson<Scene>(File.ReadAllText(path));
            var root = new GameObject($"UnrealLevel ({scene.meta?.title})");

            BuildGeometry(scene, Path.GetDirectoryName(path), root.transform);
            BuildSky(scene, Path.GetDirectoryName(path), root.transform);
            BuildMovers(scene, Path.GetDirectoryName(path), root.transform);
            BuildAnimatedTextures(scene, Path.GetDirectoryName(path), root.transform);
            BuildZones(scene, root.transform);
            BuildTriggers(scene, root.transform);
            BuildAmbientSounds(scene, Path.GetDirectoryName(path), root.transform);
            BuildDecorations(scene, Path.GetDirectoryName(path), root.transform);
            BuildLights(scene, root.transform);
            BuildStarts(scene, root.transform);
            BuildTeleporters(scene, root.transform);
            BuildPickups(scene, root.transform);

            Debug.Log($"[Unreal2Unity] Imported '{scene.meta?.title}': " +
                      $"{Count(scene.lights)} lights, {Count(scene.player_starts)} starts, " +
                      $"{Count(scene.teleporters)} teleporters, {Count(scene.pickups)} pickups.");
            return root;
        }

        static Vector3 V(float[] p) => new Vector3(p[0], p[1], p[2]);
        static int Count(Array a) => a?.Length ?? 0;

        /// Convert an absolute path into the "Assets/..." form the AssetDatabase wants.
        static string ToProjectPath(string absolute)
        {
            if (string.IsNullOrEmpty(absolute)) return absolute;
            absolute = absolute.Replace('\\', '/');
            string dataPath = Application.dataPath.Replace('\\', '/');
            if (absolute.StartsWith(dataPath))
                return "Assets" + absolute.Substring(dataPath.Length);
            return absolute;      // already project-relative, or outside the project
        }

        /// <summary>
        /// Find the imported model for a mesh file named in scene.json.
        /// </summary>
        /// <remarks>
        /// Looked up by *path*, relative to scene.json, rather than by searching
        /// for the name. A search like <c>FindAssets("geometry t:Mesh")</c> finds
        /// nothing: Unity names an OBJ's Mesh sub-asset after the material group
        /// inside the file (usually "default"), not after the file, so the name
        /// and type filters never both match.
        /// </remarks>
        static GameObject FindModel(string meshFile, string jsonDir)
        {
            if (string.IsNullOrEmpty(meshFile)) return null;

            if (!string.IsNullOrEmpty(jsonDir))
            {
                string direct = ToProjectPath(Path.Combine(jsonDir, meshFile));
                var model = AssetDatabase.LoadAssetAtPath<GameObject>(direct);
                if (model != null) return model;
            }

            // Fallback: the assets were moved after conversion. Match on the file
            // name only — no type filter, for the reason above.
            foreach (string guid in AssetDatabase.FindAssets(Path.GetFileNameWithoutExtension(meshFile)))
            {
                string path = AssetDatabase.GUIDToAssetPath(guid);
                if (path.EndsWith("/" + meshFile, System.StringComparison.OrdinalIgnoreCase))
                {
                    var model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                    if (model != null) return model;
                }
            }
            return null;
        }

        // Unity has no API to add a layer, so edit the TagManager directly.
        static int EnsureLayer(string name)
        {
            int existing = LayerMask.NameToLayer(name);
            if (existing >= 0) return existing;
            var asset = AssetDatabase.LoadAllAssetsAtPath("ProjectSettings/TagManager.asset").FirstOrDefault();
            if (asset == null) return -1;
            var tagManager = new SerializedObject(asset);
            var layers = tagManager.FindProperty("layers");
            // 0-7 are Unity's built-ins and must not be touched.
            for (int i = 8; i < layers.arraySize; i++)
            {
                var slot = layers.GetArrayElementAtIndex(i);
                if (string.IsNullOrEmpty(slot.stringValue))
                {
                    slot.stringValue = name;
                    tagManager.ApplyModifiedProperties();
                    return i;
                }
            }
            Debug.LogWarning($"[Unreal2Unity] No free layer slot for '{name}'; sky will render with the level.");
            return -1;
        }

        static void SetLayerRecursively(GameObject go, int layer)
        {
            go.layer = layer;
            foreach (Transform child in go.transform) SetLayerRecursively(child.gameObject, layer);
        }

        /// <summary>
        /// Build (or reuse) a Material asset per Unreal texture and bind it to a
        /// renderer's slots by material name.
        /// </summary>
        /// <remarks>
        /// Unity's OBJ importer resolves an .mtl's <c>map_Kd</c> paths at model
        /// import time, so when a package delivers the meshes before the PNGs it
        /// silently produces untextured materials and caches that result — a
        /// forced reimport does not undo it. Building the materials here instead
        /// is order-independent, and picks a shader that suits whichever render
        /// pipeline the project uses rather than assuming built-in Standard.
        /// </remarks>
        static Shader PickShader()
        {
            var rp = GraphicsSettings.currentRenderPipeline;
            if (rp != null)
            {
                var s = Shader.Find("Universal Render Pipeline/Lit")
                        ?? Shader.Find("HDRP/Lit");
                if (s != null) return s;
            }
            return Shader.Find("Standard");
        }

        static void ApplyMaterials(GameObject go, Scene scene, string jsonDir)
        {
            string texDir = ToProjectPath(Path.Combine(jsonDir, "textures"));
            string matDir = ToProjectPath(Path.Combine(jsonDir, "Materials"));
            var masked = new System.Collections.Generic.HashSet<string>(
                scene.masked_textures ?? new string[0]);
            var shader = PickShader();
            var cache = new System.Collections.Generic.Dictionary<string, Material>();

            foreach (var renderer in go.GetComponentsInChildren<MeshRenderer>(true))
            {
                var slots = renderer.sharedMaterials;
                bool changed = false;
                for (int i = 0; i < slots.Length; i++)
                {
                    if (slots[i] == null) continue;
                    string name = slots[i].name;
                    var surface = LookupSurface(scene, name);
                    // Take ownership when the material still needs a texture, or
                    // when Unreal's surface flags have to be applied — a model's
                    // embedded materials are read-only sub-assets, so carrying
                    // translucency or two-sidedness means making our own.
                    if (slots[i].mainTexture != null && surface == null) continue;

                    var tex = AssetDatabase.LoadAssetAtPath<Texture2D>($"{texDir}/{name}.png");
                    if (tex == null) continue;      // untextured face, or missing texture

                    if (!cache.TryGetValue(name, out var mat))
                    {
                        string matPath = $"{matDir}/{name}.mat";
                        mat = AssetDatabase.LoadAssetAtPath<Material>(matPath);
                        if (mat == null)
                        {
                            if (!Directory.Exists(matDir)) Directory.CreateDirectory(matDir);
                            mat = new Material(shader) { name = name };
                            mat.mainTexture = tex;
                            if (masked.Contains(name)) MakeCutout(mat);
                            ApplySurfaceFlags(mat, scene, name);
                            AssetDatabase.CreateAsset(mat, matPath);
                        }
                        cache[name] = mat;
                    }
                    slots[i] = mat;
                    changed = true;
                }
                if (changed) renderer.sharedMaterials = slots;
            }
            // Scrolling has to run every frame, so it needs a component.
            foreach (var pair in cache)
            {
                var flags = LookupSurface(scene, pair.Key);
                if (flags == null || flags.scroll == null || flags.scroll.Length < 2) continue;
                if (flags.scroll[0] == 0f && flags.scroll[1] == 0f) continue;
                var holder = new GameObject($"Scroll_{pair.Key}");
                holder.transform.SetParent(go.transform, false);
                var surface = holder.AddComponent<Unreal2UnitySurface>();
                surface.target = pair.Value;
                surface.scroll = new Vector2(flags.scroll[0], flags.scroll[1]);
            }
            if (cache.Count > 0)
            {
                AssetDatabase.SaveAssets();
                Debug.Log($"[Unreal2Unity] Built {cache.Count} materials in {matDir}.");
            }
        }

        /// <summary>
        /// Apply a surface's PolyFlags to its material.
        /// </summary>
        /// <remarks>
        /// UE1 kept these outside the texture, so the same image is solid on one
        /// face and glass on another. Flags are merged per material, since one
        /// Unity material serves every face that uses the texture.
        /// </remarks>
        static void ApplySurfaceFlags(Material mat, Scene scene, string name)
        {
            var flags = LookupSurface(scene, name);
            if (flags == null) return;

            if (flags.translucent || flags.modulated) MakeTransparent(mat);
            if (flags.two_sided && mat.HasProperty("_Cull"))
                mat.SetFloat("_Cull", 0f);                 // CullMode.Off
            if (flags.unlit)
            {
                var unlit = Shader.Find("Unlit/Texture") ?? Shader.Find("Universal Render Pipeline/Unlit");
                if (unlit != null)
                {
                    var tex = mat.mainTexture;
                    mat.shader = unlit;
                    mat.mainTexture = tex;
                }
            }
        }

        /// surface_flags is a list, not a map: JsonUtility cannot read a
        /// dictionary, and hand-parsing JSON to work around that is worse than
        /// shaping the data for the reader.
        static SurfaceDef LookupSurface(Scene scene, string name)
        {
            if (scene.surface_flags == null) return null;
            foreach (var def in scene.surface_flags)
                if (def != null && def.material == name) return def;
            return null;
        }

        static void MakeTransparent(Material mat)
        {
            if (mat.HasProperty("_Mode")) mat.SetFloat("_Mode", 3f);       // Standard: Transparent
            if (mat.HasProperty("_Surface")) mat.SetFloat("_Surface", 1f); // URP
            mat.SetOverrideTag("RenderType", "Transparent");
            if (mat.HasProperty("_SrcBlend")) mat.SetFloat("_SrcBlend", (float)UnityEngine.Rendering.BlendMode.SrcAlpha);
            if (mat.HasProperty("_DstBlend")) mat.SetFloat("_DstBlend", (float)UnityEngine.Rendering.BlendMode.OneMinusSrcAlpha);
            if (mat.HasProperty("_ZWrite")) mat.SetFloat("_ZWrite", 0f);
            mat.DisableKeyword("_ALPHATEST_ON");
            mat.EnableKeyword("_ALPHABLEND_ON");
            mat.renderQueue = (int)UnityEngine.Rendering.RenderQueue.Transparent;
            var c = mat.color; c.a = 0.65f; mat.color = c;
        }

        /// Masked Unreal textures treat palette index 0 as transparent.
        static void MakeCutout(Material mat)
        {
            if (mat.HasProperty("_Mode")) mat.SetFloat("_Mode", 1f);          // Standard: Cutout
            if (mat.HasProperty("_Cutoff")) mat.SetFloat("_Cutoff", 0.5f);
            if (mat.HasProperty("_AlphaClip")) mat.SetFloat("_AlphaClip", 1f); // URP
            mat.EnableKeyword("_ALPHATEST_ON");
            mat.renderQueue = (int)UnityEngine.Rendering.RenderQueue.AlphaTest;
        }

        static void BuildSky(Scene scene, string jsonDir, Transform parent)
        {
            if (scene.sky == null || scene.sky.Length == 0) return;
            // The converter puts the sky UT would pick first. UE1 has no
            // per-zone sky: every ZoneInfo runs the same LinkToSkybox() and
            // chooses by detail level, so a level has exactly one sky.
            var def = scene.sky.FirstOrDefault(s => s.primary) ?? scene.sky[0];
            if (scene.sky.Length > 1)
            {
                Debug.Log($"[Unreal2Unity] Level ships {scene.sky.Length} skies at different " +
                          $"detail levels; using '{def.name}'. The others are on disk.");
            }
            var model = FindModel(def.mesh, jsonDir);
            if (model == null)
            {
                Debug.LogWarning($"[Unreal2Unity] Copy '{def.mesh}' into Assets/ to get the skybox.");
                return;
            }

            int layer = EnsureLayer("Sky");

            // The mesh is already re-centred on the SkyZoneInfo, so it belongs at
            // the sky camera's own origin — not at the actor's world position.
            var geo = (GameObject)PrefabUtility.InstantiatePrefab(model);
            geo.name = "SkyGeometry";
            geo.transform.SetParent(parent, false);
            geo.transform.localPosition = Vector3.zero;
            ApplyMaterials(geo, scene, jsonDir);
            if (layer >= 0) SetLayerRecursively(geo, layer);

            var camGo = new GameObject("SkyCamera");
            camGo.transform.SetParent(parent, false);
            camGo.transform.localPosition = Vector3.zero;
            var cam = camGo.AddComponent<Camera>();
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = Color.black;
            cam.depth = -10f;
            cam.nearClipPlane = 0.1f;
            cam.farClipPlane = 5000f;
            if (layer >= 0) cam.cullingMask = 1 << layer;
            camGo.AddComponent<Unreal2UnitySky>();

            // The main camera must not clear over the sky, and must not draw it twice.
            var main = Camera.main;
            if (main != null)
            {
                main.clearFlags = CameraClearFlags.Depth;
                if (layer >= 0) main.cullingMask &= ~(1 << layer);
            }
            else
            {
                Debug.LogWarning("[Unreal2Unity] No MainCamera found. Set your camera's " +
                                 "Clear Flags to 'Depth only' and uncheck the Sky layer in its Culling Mask.");
            }
        }

        static void BuildGeometry(Scene scene, string jsonDir, Transform parent)
        {
            if (string.IsNullOrEmpty(scene.geometry)) return;
            var model = FindModel(scene.geometry, jsonDir);
            if (model == null)
            {
                Debug.LogWarning($"[Unreal2Unity] Could not find '{scene.geometry}' under Assets/. " +
                                 "Import the .unitypackage (or copy the output folder in) and re-run.");
                return;
            }

            // Instantiate the imported model rather than binding its Mesh to a
            // default material: the model carries the materials Unity built from
            // geometry.mtl, one per Unreal texture, and those would be lost.
            var go = (GameObject)PrefabUtility.InstantiatePrefab(model);
            go.name = "Geometry";
            go.transform.SetParent(parent, false);
            go.transform.localPosition = Vector3.zero;
            go.transform.localRotation = Quaternion.identity;
            go.transform.localScale = Vector3.one;

            ApplyMaterials(go, scene, jsonDir);
            WarnIfMaterialsLost(go, scene.geometry, jsonDir);

            foreach (var filter in go.GetComponentsInChildren<MeshFilter>(true))
            {
                if (filter.sharedMesh == null) continue;
                if (filter.GetComponent<MeshCollider>() == null)
                    filter.gameObject.AddComponent<MeshCollider>().sharedMesh = filter.sharedMesh;
            }
        }

        /// <summary>
        /// Say so when an OBJ arrived without its material groups.
        /// </summary>
        /// <remarks>
        /// Materials are bound by the slot names Unity takes from the .mtl. When
        /// the OBJ's <c>mtllib</c> line no longer resolves — geometry.mtl renamed
        /// or left behind — Unity imports the whole mesh as one "defaultMat" slot,
        /// there is nothing to bind to, and the level renders flat grey without
        /// a word. Checked against Unity 6.
        /// </remarks>
        static void WarnIfMaterialsLost(GameObject go, string meshFile, string jsonDir)
        {
            string texDir = Path.Combine(jsonDir, "textures");
            if (!Directory.Exists(texDir) || Directory.GetFiles(texDir, "*.png").Length == 0) return;
            foreach (var renderer in go.GetComponentsInChildren<MeshRenderer>(true))
            {
                var slots = renderer.sharedMaterials;
                if (slots.Length != 1 || slots[0] == null || !slots[0].name.StartsWith("default")) return;
            }
            Debug.LogWarning($"[Unreal2Unity] '{meshFile}' imported with a single default material, so no " +
                             "textures could be bound. Its 'mtllib' line must name geometry.mtl in the same " +
                             "folder — keep the converter's file names, then reimport the mesh.");
        }

        /// <summary>
        /// Wire up playback for textures UT generated every frame.
        /// </summary>
        static void BuildAnimatedTextures(Scene scene, string jsonDir, Transform parent)
        {
            if (scene.animated_textures == null || scene.animated_textures.Length == 0) return;
            string texDir = ToProjectPath(Path.Combine(jsonDir, "textures"));
            string matDir = ToProjectPath(Path.Combine(jsonDir, "Materials"));
            // Materials in use, by name — Unity suffixes instances, so trim.
            var inScene = new System.Collections.Generic.Dictionary<string, Material>();
            foreach (var renderer in parent.GetComponentsInChildren<MeshRenderer>(true))
                foreach (var mat in renderer.sharedMaterials)
                    if (mat != null && !inScene.ContainsKey(mat.name))
                        inScene[mat.name] = mat;

            Transform group = null;
            int built = 0, approximate = 0;

            foreach (var def in scene.animated_textures)
            {
                if (def.frames == null || def.frames.Length < 2) continue;
                // Prefer a material this importer created, but fall back to
                // whatever the mesh actually uses: when Unity's own OBJ import
                // already resolved a texture, ApplyMaterials leaves it alone and
                // no standalone .mat asset exists.
                var material = AssetDatabase.LoadAssetAtPath<Material>($"{matDir}/{def.name}.mat");
                if (material == null) inScene.TryGetValue(def.name, out material);
                if (material == null) continue;      // texture unused by any surface

                var frames = def.frames
                    .Select(f => AssetDatabase.LoadAssetAtPath<Texture2D>($"{texDir}/{f}"))
                    .Where(t => t != null).ToArray();
                if (frames.Length < 2) continue;

                if (group == null)
                {
                    group = new GameObject("AnimatedTextures").transform;
                    group.SetParent(parent, false);
                }
                var go = new GameObject(def.name);
                go.transform.SetParent(group, false);
                var player = go.AddComponent<Unreal2UnityAnimatedTexture>();
                player.target = material;
                player.frames = frames;
                player.framesPerSecond = def.fps > 0f ? def.fps : 12f;
                player.approximate = def.approximate;
                built++;
                if (def.approximate) approximate++;
            }
            if (built > 0)
                Debug.Log($"[Unreal2Unity] Animating {built} procedural texture(s); " +
                          $"{approximate} simulated from UT's parameters.");
        }

        /// <summary>
        /// Rebuild doors, lifts and platforms.
        /// </summary>
        /// <remarks>
        /// Movers are Brush subclasses carrying their own brushwork, so each
        /// arrives as its own mesh rather than as part of the level, and gets a
        /// collider so it can be bumped and stood on.
        /// </remarks>
        static void BuildMovers(Scene scene, string jsonDir, Transform parent)
        {
            if (scene.movers == null || scene.movers.Length == 0) return;
            Transform group = null;
            int built = 0;
            foreach (var def in scene.movers)
            {
                var model = FindModel(def.mesh, jsonDir);
                if (model == null) continue;
                if (group == null)
                {
                    group = new GameObject("Movers").transform;
                    group.SetParent(parent, false);
                }
                var go = (GameObject)PrefabUtility.InstantiatePrefab(model);
                go.name = string.IsNullOrEmpty(def.name) ? "Mover" : def.name;
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(def.position);
                go.transform.localRotation = Quaternion.identity;
                go.transform.localScale = Vector3.one;
                ApplyMaterials(go, scene, jsonDir);

                foreach (var filter in go.GetComponentsInChildren<MeshFilter>(true))
                {
                    if (filter.sharedMesh == null) continue;
                    if (filter.GetComponent<MeshCollider>() == null)
                        filter.gameObject.AddComponent<MeshCollider>().sharedMesh = filter.sharedMesh;
                }

                var mover = go.AddComponent<Unreal2UnityMover>();
                mover.unrealName = def.name ?? "";
                mover.unrealClass = def.@class ?? "Mover";
                mover.tag_ = def.tag ?? "";
                mover.moveTime = def.move_time > 0f ? def.move_time : 1f;
                mover.stayOpenTime = def.stay_open_time;
                mover.initialState = def.initial_state ?? "";
                mover.triggerOnceOnly = def.trigger_once;
                mover.keys = (def.keys ?? new KeyDef[0]).Select(k =>
                    new Unreal2UnityMover.Key {
                        position = V(k.position),
                        euler = new Vector3(k.pitch, k.yaw, k.roll),
                    }).ToArray();
                built++;
            }
            if (built > 0) Debug.Log($"[Unreal2Unity] Built {built} mover(s).");
        }

        /// <summary>
        /// Rebuild UE1's name-based gameplay wiring.
        /// </summary>
        /// <remarks>
        /// An actor's Event is the Tag of what it activates, so one trigger can
        /// drive several targets — which is exactly how double doors sharing a
        /// tag open together. Built after the movers so they can be found.
        /// </remarks>
        static void BuildTriggers(Scene scene, Transform parent)
        {
            if (scene.triggers == null || scene.triggers.Length == 0) return;

            var moversByName = new Dictionary<string, Unreal2UnityMover>();
            foreach (var mover in parent.GetComponentsInChildren<Unreal2UnityMover>(true))
                if (!string.IsNullOrEmpty(mover.unrealName))
                    moversByName[mover.unrealName] = mover;

            Transform group = null;
            int built = 0, wired = 0;
            foreach (var def in scene.triggers)
            {
                if (group == null)
                {
                    group = new GameObject("Triggers").transform;
                    group.SetParent(parent, false);
                }
                var go = new GameObject(string.IsNullOrEmpty(def.name) ? "Trigger" : def.name);
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(def.pos);

                var trigger = go.AddComponent<Unreal2UnityTrigger>();
                trigger.unrealName = def.name ?? "";
                trigger.unrealClass = def.@class ?? "";
                trigger.eventName = def.event_ ?? "";
                trigger.triggerType = def.trigger_type ?? "PlayerProximity";
                trigger.onceOnly = def.once;
                trigger.reTriggerDelay = def.delay;
                trigger.message = def.message ?? "";

                var found = new List<Unreal2UnityMover>();
                var rest = new List<GameObject>();
                foreach (var name in def.targets ?? new string[0])
                {
                    Unreal2UnityMover mover;
                    if (moversByName.TryGetValue(name, out mover)) found.Add(mover);
                    else
                    {
                        var other = FindChild(parent, name);
                        if (other != null) rest.Add(other);
                    }
                }
                trigger.movers = found.ToArray();
                trigger.others = rest.ToArray();
                wired += found.Count + rest.Count;

                // Proximity triggers need a volume to enter.
                if (def.radius > 0f)
                {
                    var collider = go.AddComponent<SphereCollider>();
                    collider.radius = def.radius;
                    collider.isTrigger = true;
                }
                built++;
            }
            if (built > 0)
                Debug.Log($"[Unreal2Unity] Built {built} trigger(s), {wired} target link(s).");
        }

        static GameObject FindChild(Transform parent, string name)
        {
            foreach (var t in parent.GetComponentsInChildren<Transform>(true))
                if (t.name == name) return t.gameObject;
            return null;
        }

        /// <summary>
        /// Place the level's ambient sounds.
        /// </summary>
        /// <remarks>
        /// UT's SoundRadius is a 0..255 scale rather than a distance, so the
        /// converter turns it into metres; volume and pitch are also 0..255.
        /// Sounds loop, which is what "ambient" means in UE1.
        /// </remarks>
        static void BuildAmbientSounds(Scene scene, string jsonDir, Transform parent)
        {
            if (scene.ambient_sounds == null || scene.ambient_sounds.Length == 0) return;
            string dir = ToProjectPath(Path.Combine(jsonDir, "sounds"));
            Transform group = null;
            int built = 0, missing = 0;
            foreach (var def in scene.ambient_sounds)
            {
                if (string.IsNullOrEmpty(def.file)) { missing++; continue; }
                var clip = AssetDatabase.LoadAssetAtPath<AudioClip>($"{dir}/{def.file}");
                if (clip == null) { missing++; continue; }
                if (group == null)
                {
                    group = new GameObject("AmbientSounds").transform;
                    group.SetParent(parent, false);
                }
                var go = new GameObject(string.IsNullOrEmpty(def.name) ? def.sound : def.name);
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(def.pos);
                var source = go.AddComponent<AudioSource>();
                source.clip = clip;
                source.loop = true;
                source.playOnAwake = true;
                source.spatialBlend = 1f;                  // fully 3D
                source.rolloffMode = AudioRolloffMode.Linear;
                source.maxDistance = Mathf.Max(1f, def.range);
                source.volume = Mathf.Clamp01(def.volume);
                source.pitch = def.pitch > 0f ? def.pitch : 1f;
                built++;
            }
            if (built > 0 || missing > 0)
                Debug.Log($"[Unreal2Unity] Placed {built} ambient sound(s)" +
                          (missing > 0 ? $"; {missing} had no extracted clip." : "."));
        }

        /// <summary>
        /// Place the vertex-mesh decorations: torches, flares, fans, pickups.
        /// </summary>
        /// <remarks>
        /// Maps never record which mesh an actor draws — it comes from the
        /// actor's class default — so the converter resolves it and writes one
        /// mesh per distinct model, shared by every actor that uses it.
        /// </remarks>
        static void BuildDecorations(Scene scene, string jsonDir, Transform parent)
        {
            if (scene.decorations == null || scene.decorations.Length == 0) return;
            Transform group = null;
            var models = new Dictionary<string, GameObject>();
            int built = 0;

            foreach (var def in scene.decorations)
            {
                if (string.IsNullOrEmpty(def.file)) continue;
                GameObject model;
                if (!models.TryGetValue(def.file, out model))
                {
                    model = FindModel(def.file, jsonDir);
                    models[def.file] = model;
                }
                if (model == null) continue;

                if (group == null)
                {
                    group = new GameObject("Decorations").transform;
                    group.SetParent(parent, false);
                }
                var go = (GameObject)PrefabUtility.InstantiatePrefab(model);
                go.name = string.IsNullOrEmpty(def.name) ? def.@class : def.name;
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(def.pos);
                go.transform.localRotation = Quaternion.Euler(def.pitch, def.yaw, def.roll);
                float scale = def.draw_scale > 0f ? def.draw_scale : 1f;
                go.transform.localScale = Vector3.one * scale;
                ApplyMaterials(go, scene, jsonDir);
                built++;
            }
            if (built > 0)
                Debug.Log($"[Unreal2Unity] Placed {built} decoration(s) from " +
                          $"{models.Values.Count(m => m != null)} mesh(es).");
        }

        static bool Flag(string raw) =>
            !string.IsNullOrEmpty(raw) && raw.Trim().ToLowerInvariant() == "true";

        static float Number(string raw)
        {
            float v;
            return float.TryParse(raw, System.Globalization.NumberStyles.Float,
                                  System.Globalization.CultureInfo.InvariantCulture, out v) ? v : 0f;
        }

        /// <summary>
        /// Rebuild Unreal's zones as trigger volumes.
        /// </summary>
        /// <remarks>
        /// A zone is a BSP region, not a brush, so its shape is a union of
        /// convex cells rather than one box — hence a child collider per cell.
        /// Only zones that do something at runtime get volumes; a merely named
        /// zone is described in scene.json but needs no collider.
        /// </remarks>
        static void BuildZones(Scene scene, Transform parent)
        {
            if (scene.zones == null || scene.zones.Length == 0) return;
            Transform group = null;
            int built = 0;
            foreach (var def in scene.zones)
            {
                if (def.volumes == null || def.volumes.Length == 0) continue;
                if (group == null)
                {
                    group = new GameObject("Zones").transform;
                    group.SetParent(parent, false);
                }
                string label = string.IsNullOrEmpty(def.actor) ? $"Zone_{def.index}" : def.actor;
                var go = new GameObject(label);
                go.transform.SetParent(group, false);

                var zone = go.AddComponent<Unreal2UnityZone>();
                zone.zoneIndex = def.index;
                zone.unrealClass = def.@class ?? "";
                var p = def.properties;
                if (p != null)
                {
                    zone.zoneName = p.ZoneName ?? "";
                    zone.damagePerSecond = Number(p.DamagePerSec);
                    zone.isWaterZone = Flag(p.bWaterZone);
                    zone.isPainZone = Flag(p.bPainZone);
                    zone.isFogZone = Flag(p.bFogZone);
                    zone.zoneGravity = Number(p.ZoneGravity);
                    zone.fluidFriction = Number(p.ZoneFluidFriction);
                    zone.fogDistance = Number(p.FogDistance);
                }

                // One trigger per convex cell; together they tile the zone.
                foreach (var box in def.volumes)
                {
                    if (box.center == null || box.size == null) continue;
                    var cell = new GameObject("Cell");
                    cell.transform.SetParent(go.transform, false);
                    cell.transform.localPosition = V(box.center);
                    var collider = cell.AddComponent<BoxCollider>();
                    collider.size = V(box.size);
                    collider.isTrigger = true;
                }
                built++;
            }
            if (built > 0)
                Debug.Log($"[Unreal2Unity] Built {built} zone volume(s) as triggers.");
        }

        static void BuildLights(Scene scene, Transform parent)
        {
            if (scene.lights == null) return;
            var group = new GameObject("Lights").transform; group.SetParent(parent, false);
            int i = 0;
            foreach (var l in scene.lights)
            {
                var go = new GameObject($"Light_{i++}");
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(l.pos);
                var light = go.AddComponent<Light>();
                // UE1 LightType 4 and 9 are spots; everything else is a point.
                light.type = l.kind == "spot" ? LightType.Spot : LightType.Point;
                if (light.type == LightType.Spot)
                {
                    go.transform.localRotation = Quaternion.Euler(l.pitch, l.yaw, 0f);
                    // LightCone is 0..255 across a hemisphere.
                    light.spotAngle = Mathf.Clamp(l.cone / 255f * 180f, 10f, 179f);
                }
                light.color = new Color(l.color[0], l.color[1], l.color[2]);
                light.intensity = l.intensity;
                light.range = l.range;

                // Pulsing, blinking and flickering lights need to animate.
                // LightType 0 is Steady; anything else varies over time. Period
                // is often 0 (meaning UT's default rate), so it cannot gate this.
                bool animated = l.light_type != 0 || (l.effect != null &&
                    (l.effect == "torchwaver" || l.effect == "firewaver"));
                if (animated)
                {
                    var behaviour = go.AddComponent<Unreal2UnityLight>();
                    behaviour.unrealClass = l.@class ?? "";
                    behaviour.lightType = l.light_type;
                    behaviour.effect = l.effect ?? "";
                    behaviour.period = l.period;
                    behaviour.phase = l.phase;
                }
            }
        }

        static void BuildStarts(Scene scene, Transform parent)
        {
            if (scene.player_starts == null) return;
            var group = new GameObject("PlayerStarts").transform; group.SetParent(parent, false);
            int i = 0;
            foreach (var s in scene.player_starts)
            {
                var go = new GameObject($"PlayerStart_{i++}");
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(s.pos);
                go.transform.localRotation = Quaternion.Euler(0f, s.yaw, 0f);
            }
        }

        static void BuildTeleporters(Scene scene, Transform parent)
        {
            if (scene.teleporters == null) return;
            var group = new GameObject("Teleporters").transform; group.SetParent(parent, false);
            foreach (var t in scene.teleporters)
            {
                var go = new GameObject($"Teleporter_{t.tag}");
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(t.pos);
            }
        }

        static void BuildPickups(Scene scene, Transform parent)
        {
            if (scene.pickups == null) return;
            var group = new GameObject("Pickups").transform; group.SetParent(parent, false);
            foreach (var p in scene.pickups)
            {
                var go = new GameObject(p.@class);
                go.transform.SetParent(group, false);
                go.transform.localPosition = V(p.pos);
            }
        }
    }
}
#endif
