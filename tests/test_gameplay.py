"""Tests for triggers, ambient sound and sound extraction.

UE1 wires gameplay by *name* — an actor's ``Event`` is the ``Tag`` of whatever
it activates — so the tests below focus on that indirection resolving, and on
sounds coming out byte-identical rather than re-encoded.

Set ``UNREAL2UNITY_TEST_UAX`` to a real ``.uax`` to exercise extraction against
a shipped package.

Run with: ``python -m pytest`` (or ``python tests/test_gameplay.py``).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import convert, emit, sound  # noqa: E402
from unreal2unity.t3d import Actor, Level  # noqa: E402


def _level():
    lvl = Level()
    lvl.actors.append(Actor(cls="Trigger", name="Trigger0", props={
        "Location": "(X=100,Y=0,Z=0)", "Event": "door1",
        "CollisionRadius": "150.0", "TriggerType": "0",
    }))
    lvl.actors.append(Actor(cls="Mover", name="Mover0", props={
        "Tag": "door1", "Location": "(X=0,Y=0,Z=0)"}))
    lvl.actors.append(Actor(cls="Mover", name="Mover1", props={
        "Tag": "door1", "Location": "(X=50,Y=0,Z=0)"}))
    lvl.actors.append(Actor(cls="AmbientSound", name="Amb0", props={
        "Location": "(X=0,Y=0,Z=200)", "AmbientSound": "Ambient.wind30",
        "SoundRadius": "128", "SoundVolume": "255"}))
    return lvl


# --- triggers ---------------------------------------------------------------
def test_trigger_resolves_every_actor_sharing_the_tag():
    """One Event reaches all matching Tags — how double doors open together."""
    triggers = emit.build_triggers(_level(), convert.Space())
    assert len(triggers) == 1
    entry = triggers[0]
    assert entry["event"] == "door1"
    assert entry["targets"] == ["Mover0", "Mover1"]


def test_trigger_type_and_radius_are_converted():
    triggers = emit.build_triggers(_level(), convert.Space(uu_per_metre=100.0))
    entry = triggers[0]
    assert entry["trigger_type"] == "PlayerProximity"
    assert entry["radius"] == 1.5          # 150 UU at 100 UU/m


def test_trigger_event_is_duplicated_for_unitys_json_reader():
    """`event` is a C# keyword, so JsonUtility cannot bind it."""
    entry = emit.build_triggers(_level(), convert.Space())[0]
    assert entry["event_"] == entry["event"]


def test_trigger_with_no_matching_tag_has_no_targets():
    lvl = _level()
    for actor in lvl.actors:
        actor.props.pop("Tag", None)
    assert emit.build_triggers(lvl, convert.Space())[0]["targets"] == []


# --- ambient sound ----------------------------------------------------------
def test_ambient_sound_position_and_levels():
    entries = emit.build_ambient_sounds(_level(), convert.Space(uu_per_metre=100.0))
    assert len(entries) == 1
    entry = entries[0]
    assert entry["sound"] == "wind30", "the package prefix must be stripped"
    assert entry["volume"] == 1.0
    assert entry["range"] > 0


def test_ambient_sound_links_to_an_extracted_file():
    clip = sound.Sound("wind30", "Ambient", b"RIFFxxxx", "wav")
    entries = emit.build_ambient_sounds(_level(), convert.Space(),
                                        sounds={"wind30": clip})
    assert entries[0]["file"] == "wind30.wav"


def test_ambient_sound_reports_a_missing_file_rather_than_guessing():
    entries = emit.build_ambient_sounds(_level(), convert.Space(), sounds={})
    assert entries[0]["file"] == ""


# --- sound references and extraction ---------------------------------------
def test_references_split_package_from_name():
    wanted = sound.references(_level())
    assert wanted == {"Ambient": {"wind30"}}


def test_references_ignore_none():
    lvl = Level()
    lvl.actors.append(Actor(cls="AmbientSound", name="a",
                            props={"AmbientSound": "None"}))
    assert sound.references(lvl) == {}


def test_music_is_recognised_and_kept_separate():
    """Unity has no tracker-module importer, so music must not become a clip."""
    music = sound.Sound("Mech8", "Music", b"title...", "s3m")
    wav = sound.Sound("wind30", "Ambient", b"RIFFxxxx", "wav")
    assert music.is_music and music.filename == "Mech8.s3m"
    assert not wav.is_music and wav.filename == "wind30.wav"


def test_export_writes_bytes_unmodified():
    """A USound holds a whole file; extraction must not re-encode it."""
    import shutil, tempfile
    payload = b"RIFF" + bytes(range(64))
    out = tempfile.mkdtemp()
    try:
        sound.export_sounds({"s": sound.Sound("s", "P", payload, "wav")}, out)
        with open(os.path.join(out, "s.wav"), "rb") as fh:
            assert fh.read() == payload
    finally:
        shutil.rmtree(out)


def test_real_sound_package_if_available():
    path = os.environ.get("UNREAL2UNITY_TEST_UAX")
    if not path or not os.path.exists(path):
        return
    package = sound.open_package(path)
    sounds = sound.load_sounds(package)
    assert sounds, "no sounds extracted from the real package"
    for clip in sounds.values():
        assert clip.data, clip.name
        if clip.extension == "wav":
            assert clip.data[:4] == b"RIFF", clip.name


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
