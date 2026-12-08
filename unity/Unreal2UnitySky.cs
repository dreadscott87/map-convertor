// Unreal2UnitySky — runtime component that reproduces UE1's skybox behaviour.
//
// Unreal Engine 1 does not use a cubemap. The sky is a real room built from
// brushes, with a SkyZoneInfo actor inside it, drawn from that actor's position
// using the player camera's *rotation* but not its *position*. The result is a
// sky that turns as you look around but never shifts as you walk — parallax-free
// and infinitely distant, without needing an actual cubemap.
//
// This mirrors that with a second camera:
//
//   SkyCamera   depth -10, Clear Flags = Solid Color, culls to the Sky layer
//   Main Camera depth   0, Clear Flags = Depth Only, culls everything but Sky
//
// The sky mesh sits at the SkyCamera's position (the converter re-centres it on
// the SkyZoneInfo, so its origin is already correct). Each frame the SkyCamera
// copies the main camera's rotation and stays put, so the sky renders first and
// the level is drawn on top of it.
//
// The converter's Unity importer adds this automatically; it is only separate
// from the importer because that one is Editor-only and this must run in play
// mode and in builds.

using UnityEngine;

namespace Unreal2Unity
{
    [ExecuteAlways]
    [RequireComponent(typeof(Camera))]
    [AddComponentMenu("Unreal2Unity/Sky Camera")]
    public class Unreal2UnitySky : MonoBehaviour
    {
        [Tooltip("Camera whose rotation the sky follows. Defaults to Camera.main.")]
        public Camera target;

        Camera _self;

        void OnEnable()
        {
            _self = GetComponent<Camera>();
            // Draw before the main camera and never clear what it renders.
            _self.depth = -10f;
            _self.clearFlags = CameraClearFlags.SolidColor;
            _self.backgroundColor = Color.black;
        }

        void LateUpdate()
        {
            var main = target != null ? target : Camera.main;
            if (main == null || main == _self) return;

            // Rotation only — copying position would give the sky parallax and
            // destroy the illusion of distance, which is the whole point.
            transform.rotation = main.transform.rotation;
            _self.fieldOfView = main.fieldOfView;
            _self.aspect = main.aspect;
        }
    }
}
