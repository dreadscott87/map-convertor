// Unreal2UnityMover — doors, lifts and platforms.
//
// A UE1 Mover is a Brush subclass with its own brushwork, so it is not part of
// the level mesh: it has its own geometry and travels between up to eight
// keyframes. KeyPos/KeyRot are offsets from the actor's position, and key 0 is
// the closed state (usually absent from the file because it equals the default
// of zero).
//
// Triggering in UT is driven by InitialState — TriggerOpenTimed, BumpOpenTimed,
// StandOpenTimed, TriggerControl, LoopMove and so on — plus Tag, which links a
// mover to whatever activates it and lets several movers act as one (a pair of
// double doors shares a tag). The common states are implemented here; anything
// unrecognised rests at key 0 and can be driven by calling Open/Close from your
// own game code.

using System.Collections;
using UnityEngine;

namespace Unreal2Unity
{
    [AddComponentMenu("Unreal2Unity/Mover")]
    public class Unreal2UnityMover : MonoBehaviour
    {
        [System.Serializable]
        public struct Key
        {
            public Vector3 position;      // offset from the resting place
            public Vector3 euler;
        }

        [Header("Identity")]
        public string unrealName = "";
        public string unrealClass = "Mover";
        [Tooltip("Movers sharing a tag are driven together, as double doors are.")]
        public string tag_ = "";

        [Header("Motion")]
        public Key[] keys = new Key[0];
        [Tooltip("Seconds to travel between two keys.")]
        public float moveTime = 1f;
        [Tooltip("Seconds held at the far key before returning.")]
        public float stayOpenTime = 4f;
        public string initialState = "BumpOpenTimed";
        public bool triggerOnceOnly;

        Vector3 _base;
        Quaternion _baseRotation;
        Coroutine _running;
        bool _used;

        void Awake()
        {
            _base = transform.localPosition;
            _baseRotation = transform.localRotation;
        }

        void Start()
        {
            if (initialState == "LoopMove") StartCoroutine(Loop());
        }

        /// Travel to the far key and, for the timed states, come back.
        public void Open()
        {
            if (triggerOnceOnly && _used) return;
            _used = true;
            if (_running != null) StopCoroutine(_running);
            _running = StartCoroutine(OpenThenClose());
        }

        public void Close()
        {
            if (_running != null) StopCoroutine(_running);
            _running = StartCoroutine(Travel(keys.Length - 1, 0));
        }

        IEnumerator OpenThenClose()
        {
            for (int i = 0; i < keys.Length - 1; i++)
                yield return Travel(i, i + 1);

            bool returns = initialState != "TriggerControl" && initialState != "TriggerToggle";
            if (!returns) yield break;

            yield return new WaitForSeconds(stayOpenTime);
            for (int i = keys.Length - 1; i > 0; i--)
                yield return Travel(i, i - 1);
        }

        IEnumerator Loop()
        {
            while (true)
            {
                for (int i = 0; i < keys.Length - 1; i++)
                    yield return Travel(i, i + 1);
                yield return new WaitForSeconds(stayOpenTime);
                for (int i = keys.Length - 1; i > 0; i--)
                    yield return Travel(i, i - 1);
                yield return new WaitForSeconds(stayOpenTime);
            }
        }

        IEnumerator Travel(int from, int to)
        {
            if (keys == null || from < 0 || to < 0 ||
                from >= keys.Length || to >= keys.Length) yield break;

            Vector3 a = _base + keys[from].position, b = _base + keys[to].position;
            Quaternion ra = _baseRotation * Quaternion.Euler(keys[from].euler);
            Quaternion rb = _baseRotation * Quaternion.Euler(keys[to].euler);

            float duration = Mathf.Max(0.01f, moveTime);
            for (float t = 0f; t < duration; t += Time.deltaTime)
            {
                // MoverGlideType defaults to GlideByTime, which eases; a linear
                // ramp reads as mechanical on lifts, so smooth it.
                float k = Mathf.SmoothStep(0f, 1f, t / duration);
                transform.localPosition = Vector3.Lerp(a, b, k);
                transform.localRotation = Quaternion.Slerp(ra, rb, k);
                yield return null;
            }
            transform.localPosition = b;
            transform.localRotation = rb;
        }

        // Bump-activated movers open when something touches them.
        void OnCollisionEnter(Collision other) { if (BumpOpens()) Open(); }
        void OnTriggerEnter(Collider other) { if (BumpOpens()) Open(); }

        bool BumpOpens() =>
            initialState == "BumpOpenTimed" || initialState == "BumpButton" ||
            initialState == "StandOpenTimed";
    }
}
