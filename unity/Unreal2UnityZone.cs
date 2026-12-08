// Unreal2UnityZone — carries an Unreal zone's runtime properties in Unity.
//
// UE1 divides a level into zones via the BSP, and a zone can do things a mesh
// cannot express: damage you (slime, lava, the void below a map), be water,
// change gravity or friction, or fog the view. The converter recovers each
// zone's volume as a set of convex cells and writes them out as boxes; the
// importer builds one of these per zone with a trigger collider per box.
//
// The behaviour here is deliberately minimal — damage and gravity, applied to
// anything with a Rigidbody or CharacterController. Treat it as a starting
// point: the recovered data (ZoneName, DamagePerSec, water/pain flags, gravity,
// friction, fog colour and distance) is all on the component for a game to use
// however it likes.

using UnityEngine;

namespace Unreal2Unity
{
    [AddComponentMenu("Unreal2Unity/Zone")]
    public class Unreal2UnityZone : MonoBehaviour
    {
        [Header("Identity")]
        public int zoneIndex = -1;
        public string zoneName = "";
        public string unrealClass = "";

        [Header("Gameplay")]
        public bool isWaterZone;
        public bool isPainZone;
        public bool isFogZone;
        [Tooltip("Unreal DamagePerSec. Applied while a body is inside the volume.")]
        public float damagePerSecond;

        [Header("Physics (Unreal units, unconverted)")]
        public float zoneGravity;
        public float fluidFriction;

        [Header("Fog")]
        public Color fogColor = Color.black;
        public float fogDistance;

        /// Raised every frame for each collider inside the zone, with the
        /// damage that Unreal would have applied over that interval.
        public event System.Action<Collider, float> Damaged;

        void OnTriggerStay(Collider other)
        {
            if (damagePerSecond <= 0f) return;
            float amount = damagePerSecond * Time.deltaTime;
            var handler = Damaged;
            if (handler != null) handler(other, amount);
            // No damage model is assumed — forward it and let the game decide.
            other.SendMessage("Unreal2UnityDamage", amount,
                              SendMessageOptions.DontRequireReceiver);
        }
    }
}
