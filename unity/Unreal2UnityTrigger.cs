// Unreal2UnityTrigger — the wiring that makes a level interactive.
//
// UE1 connects gameplay by name, not by reference: an actor's Event is the Tag
// of whatever it activates. One trigger can therefore drive several things at
// once, which is how a pair of double doors sharing a tag opens together.
//
// The converter recovers the link and resolves it to concrete target names; this
// component fires them. Movers are driven directly since they are the common
// case; anything else receives an Unreal2UnityEvent message so game code can
// respond without this component needing to know about it.

using System.Collections.Generic;
using UnityEngine;

namespace Unreal2Unity
{
    [AddComponentMenu("Unreal2Unity/Trigger")]
    public class Unreal2UnityTrigger : MonoBehaviour
    {
        [Header("From Unreal")]
        public string unrealName = "";
        public string unrealClass = "Trigger";
        [Tooltip("The Tag this fires. Everything with a matching Tag responds.")]
        public string eventName = "";
        [Tooltip("ETriggerType: what sets it off.")]
        public string triggerType = "PlayerProximity";
        public bool onceOnly;
        public float reTriggerDelay;
        [Tooltip("Shown to the player in UT; kept for reference.")]
        public string message = "";

        [Header("Resolved targets")]
        public Unreal2UnityMover[] movers = new Unreal2UnityMover[0];
        public GameObject[] others = new GameObject[0];

        bool _fired;
        float _readyAt;

        /// Fire the event. Safe to call from your own code.
        public void Fire()
        {
            if (onceOnly && _fired) return;
            if (Time.time < _readyAt) return;
            _fired = true;
            _readyAt = Time.time + Mathf.Max(0f, reTriggerDelay);

            foreach (var mover in movers)
                if (mover != null) mover.Open();

            foreach (var target in others)
                if (target != null)
                    target.SendMessage("Unreal2UnityEvent", eventName,
                                       SendMessageOptions.DontRequireReceiver);
        }

        void OnTriggerEnter(Collider other)
        {
            if (Responds(other)) Fire();
        }

        bool Responds(Collider other)
        {
            switch (triggerType)
            {
                case "AnyProximity":
                case "AnyTouch":
                    return true;
                case "Shoot":
                    return false;          // needs a weapon system to drive it
                default:
                    // PlayerProximity and PawnProximity: anything the game has
                    // tagged as a player. Falls back to any rigidbody so a
                    // freshly imported level is still explorable.
                    return other.CompareTag("Player") ||
                           other.attachedRigidbody != null ||
                           other.GetComponent<CharacterController>() != null;
            }
        }
    }
}
