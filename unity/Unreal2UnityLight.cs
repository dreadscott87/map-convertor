// Unreal2UnityLight — the light behaviours UE1 stored beyond position and colour.
//
// A UT light carries a LightType (steady, pulsing, blinking, flickering, strobe)
// and a LightEffect (torch waver, fire waver, searchlight, disco, cylinder…),
// plus LightPeriod and LightPhase. Converting only position, colour and radius
// leaves every torch burning perfectly steady and every alarm light static.
//
// This animates brightness for the time-varying types. LightEffect is largely
// about the *shape* of the falloff, which Unity's lights cannot express
// directly, so it is recorded on the component rather than approximated — with
// the exception of the wavering effects, which read as gentle flicker.

using UnityEngine;

namespace Unreal2Unity
{
    [RequireComponent(typeof(Light))]
    [AddComponentMenu("Unreal2Unity/Light")]
    public class Unreal2UnityLight : MonoBehaviour
    {
        [Header("From Unreal")]
        public string unrealClass = "";
        [Tooltip("ELightType: 0 steady, 1 pulse, 2 blink, 3 flicker, 5 strobe…")]
        public int lightType;
        [Tooltip("ELightEffect, recorded for reference; mostly a falloff shape.")]
        public string effect = "";
        [Tooltip("UE1 LightPeriod. Larger is slower.")]
        public float period;
        public float phase;

        Light _light;
        float _baseIntensity;
        float _seed;

        void Awake()
        {
            _light = GetComponent<Light>();
            _baseIntensity = _light.intensity;
            // Phase keeps identical lights from pulsing in lockstep.
            _seed = phase != 0f ? phase : Random.value * 10f;
        }

        void Update()
        {
            if (_light == null) return;
            float rate = period > 0f ? 8f / period : 1f;
            float t = Time.time * rate + _seed;
            float k;

            switch (lightType)
            {
                case 1:  k = 0.5f + 0.5f * Mathf.Sin(t); break;                 // Pulse
                case 2:  k = Mathf.Repeat(t, 2f) < 1f ? 1f : 0f; break;         // Blink
                case 3:  k = Mathf.PerlinNoise(t, 0f) * 0.6f + 0.4f; break;     // Flicker
                case 5:  k = Mathf.Repeat(t, 1f) < 0.15f ? 1f : 0.05f; break;   // Strobe
                case 6:  k = Mathf.Clamp01(1f - Mathf.Repeat(t, 1f)); break;    // Fade
                default:
                    // Steady, unless the effect is one of the wavering kinds.
                    if (effect == "torchwaver" || effect == "firewaver")
                        k = Mathf.PerlinNoise(t * 0.7f, 0f) * 0.35f + 0.65f;
                    else
                        return;
                    break;
            }
            _light.intensity = _baseIntensity * k;
        }
    }
}
