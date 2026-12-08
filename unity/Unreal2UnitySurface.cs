// Unreal2UnitySurface — the surface behaviours UE1 kept outside the texture.
//
// In UE1 a face's appearance is the texture *plus* its PolyFlags: the same
// texture is solid on one wall and glass on another. Those flags are what make
// windows see-through, force-fields glow, banners visible from behind, and
// conveyor textures scroll. Across UT99's shipped maps that is roughly 15,000
// surfaces — ignoring them makes glass opaque and scrolling surfaces static.
//
// Translucency, culling and lighting are baked into the material by the
// importer. Scrolling has to run every frame, which is what this component is
// for. It offsets the shared material so every face using that texture scrolls
// together, exactly as one panning texture did in UT.

using UnityEngine;

namespace Unreal2Unity
{
    [AddComponentMenu("Unreal2Unity/Scrolling Surface")]
    public class Unreal2UnitySurface : MonoBehaviour
    {
        [Tooltip("Material whose texture offset is animated.")]
        public Material target;

        [Tooltip("Texture units per second, from PF_AutoUPan / PF_AutoVPan.")]
        public Vector2 scroll = Vector2.zero;

        Vector2 _offset;
        Vector2 _original;

        void OnEnable()
        {
            if (target != null) _original = target.mainTextureOffset;
        }

        void OnDisable()
        {
            // The material is a project asset; leave it as we found it.
            if (target != null) target.mainTextureOffset = _original;
        }

        void Update()
        {
            if (target == null || scroll == Vector2.zero) return;
            _offset += scroll * Time.deltaTime;
            // Wrap so the offset never grows large enough to lose precision.
            _offset.x -= Mathf.Floor(_offset.x);
            _offset.y -= Mathf.Floor(_offset.y);
            target.mainTextureOffset = _original + _offset;
        }
    }
}
