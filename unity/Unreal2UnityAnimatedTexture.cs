// Unreal2UnityAnimatedTexture — plays back UE1's procedural textures.
//
// UT generates fire, water and ice every frame rather than storing pixels. The
// converter re-runs those simulations and writes a short loop of frames, and
// this component cycles them at runtime so the surfaces move as they did in UT.
//
// It swaps the texture on the *shared material*, deliberately: every surface
// using that Unreal texture then animates in lockstep, exactly as one generated
// texture behaved when applied across a level. It also costs one assignment per
// material per frame rather than one per renderer.
//
// Frames are separate textures rather than a sprite-sheet because Unreal UVs
// routinely run past 0..1 to tile a texture across a large face; an atlas would
// need a UV scale that breaks precisely that.

using UnityEngine;

namespace Unreal2Unity
{
    [AddComponentMenu("Unreal2Unity/Animated Texture")]
    public class Unreal2UnityAnimatedTexture : MonoBehaviour
    {
        [Tooltip("Material whose main texture is swapped each frame.")]
        public Material target;

        [Tooltip("Loop frames, in order. Frame 0 is what the mesh imports with.")]
        public Texture2D[] frames;

        [Tooltip("Playback rate. UT ran these at roughly the frame rate.")]
        public float framesPerSecond = 12f;

        [Tooltip("Set when the frames were simulated rather than extracted.")]
        public bool approximate;

        float _time;
        int _current = -1;
        Texture _original;

        void OnEnable()
        {
            if (target != null) _original = target.mainTexture;
            Apply(0);
        }

        void OnDisable()
        {
            // Materials are project assets: leaving a swapped texture behind
            // would dirty the asset and confuse the next play session.
            if (target != null && _original != null) target.mainTexture = _original;
            _current = -1;
        }

        void Update()
        {
            if (target == null || frames == null || frames.Length < 2) return;
            if (framesPerSecond <= 0f) return;

            _time += Time.deltaTime;
            int step = (int)(_time * framesPerSecond);
            Apply(step % frames.Length);
        }

        void Apply(int index)
        {
            if (target == null || frames == null || frames.Length == 0) return;
            if (index == _current) return;
            var frame = frames[index];
            if (frame != null)
            {
                target.mainTexture = frame;
                _current = index;
            }
        }
    }
}
