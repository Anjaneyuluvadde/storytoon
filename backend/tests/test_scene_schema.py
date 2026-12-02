import json
from pathlib import Path
from typing import Any

from app.config import REPO_ROOT
from app.schemas.scene import Camera, Emotion, Position, SceneDocument, TimeOfDay
from app.services.asset_library import AssetLibrary
from app.services.scene_validator import (
    apply_scene_defaults,
    parse_scene_document,
    validate_against_library,
)
from scripts.export_scene_schema import SCHEMA_PATH, render_scene_schema_json


def _library() -> AssetLibrary:
    return AssetLibrary.load(REPO_ROOT / "assets")


def _valid_payload() -> dict[str, Any]:
    return {
        "title": "The Noodle Cart",
        "scenes": [
            {
                "id": 1,
                "background": "village_road_day",
                "time_of_day": "day",
                "camera": "slow_zoom_in",
                "music": "light_village",
                "sfx": ["birds"],
                "characters": [
                    {
                        "id": "ramu",
                        "position": "left",
                        "pose": "standing",
                        "expression": "happy",
                    },
                    {
                        "id": "sita",
                        "position": "right",
                        "pose": "back_view",
                        "expression": "neutral",
                    },
                ],
                "dialogue": [
                    {
                        "speaker": "ramu",
                        "text": "सुबह हो गई सीता, चलो दुकान खोलते हैं!",
                        "emotion": "happy",
                        "action": "pointing",
                    },
                    {
                        "speaker": "narrator",
                        "text": "दोनों गाँव की सड़क पर आगे बढ़ते हैं।",
                        "emotion": "neutral",
                    },
                ],
            }
        ],
    }


def test_valid_scene_document_with_devanagari_json_round_trip() -> None:
    """Valid SceneDocument parses cleanly and preserves Devanagari text across JSON round trip."""
    payload = _valid_payload()
    doc, parse_errors = parse_scene_document(payload)
    assert parse_errors == []
    assert doc is not None
    assert doc.scenes[0].camera == Camera.SLOW_ZOOM_IN
    assert doc.scenes[0].time_of_day == TimeOfDay.DAY
    assert doc.scenes[0].characters[0].position == Position.LEFT
    assert doc.scenes[0].dialogue[0].emotion == Emotion.HAPPY

    serialized = json.dumps(doc.model_dump(mode="json"), ensure_ascii=False)
    reparsed, reparse_errors = parse_scene_document(serialized)
    assert reparse_errors == []
    assert reparsed == doc
    assert reparsed is not None
    assert reparsed.scenes[0].dialogue[0].text == "सुबह हो गई सीता, चलो दुकान खोलते हैं!"


def test_valid_scene_document_with_optional_tts_and_timeline_fields() -> None:
    """Optional audio_path, duration_sec, start_sec, start_frame, and end_frame validate."""
    payload = _valid_payload()
    payload["scenes"][0]["music"] = None
    payload["scenes"][0]["sfx"] = []
    payload["scenes"][0]["duration_sec"] = 4.5
    payload["scenes"][0]["start_frame"] = 0
    payload["scenes"][0]["end_frame"] = 135
    payload["scenes"][0]["dialogue"][0]["audio_path"] = "storage/audio/line_1.wav"
    payload["scenes"][0]["dialogue"][0]["duration_sec"] = 1.8
    payload["scenes"][0]["dialogue"][0]["start_sec"] = 0.5
    payload["scenes"][0]["dialogue"][0]["start_frame"] = 15
    payload["scenes"][0]["dialogue"][0]["end_frame"] = 69

    doc, errors = parse_scene_document(payload)
    assert errors == []
    assert doc is not None
    assert doc.scenes[0].music is None
    assert doc.scenes[0].duration_sec == 4.5
    assert doc.scenes[0].dialogue[0].end_frame == 69


def test_parse_rejects_extra_fields_on_every_model() -> None:
    """Unknown extra fields are rejected at root, scene, character, and dialogue levels."""
    payload = _valid_payload()
    payload["unexpected_root"] = 123
    payload["scenes"][0]["unexpected_scene"] = "nope"
    payload["scenes"][0]["characters"][0]["unexpected_char"] = True
    payload["scenes"][0]["dialogue"][0]["unexpected_line"] = "bad"

    doc, errors = parse_scene_document(payload)
    assert doc is None
    joined = "\n".join(errors)
    assert "unexpected_root:" in joined
    assert "scenes[0].unexpected_scene:" in joined
    assert "scenes[0].characters[0].unexpected_char:" in joined
    assert "scenes[0].dialogue[0].unexpected_line:" in joined


def test_parse_rejects_invalid_enum_values_with_field_path() -> None:
    """Invalid enum values report exact dotted/indexed paths."""
    payload = _valid_payload()
    scene2 = json.loads(json.dumps(payload["scenes"][0]))
    scene2["id"] = 2
    scene3 = json.loads(json.dumps(payload["scenes"][0]))
    scene3["id"] = 3
    scene3["camera"] = "dolly_zoom"
    scene3["time_of_day"] = "midnight"
    scene3["characters"][0]["position"] = "far_left"
    scene3["dialogue"][0]["emotion"] = "ecstatic"
    payload["scenes"].extend([scene2, scene3])

    doc, errors = parse_scene_document(payload)
    assert doc is None
    joined = "\n".join(errors)
    assert "scenes[2].camera:" in joined
    assert "scenes[2].time_of_day:" in joined
    assert "scenes[2].characters[0].position:" in joined
    assert "scenes[2].dialogue[0].emotion:" in joined


def test_parse_rejects_invalid_scene_id_and_blank_required_identifiers() -> None:
    """Scene.id < 1 and blank title/speaker/character.id/background fail parse."""
    payload = _valid_payload()
    payload["title"] = "   "
    payload["scenes"][0]["id"] = 0
    payload["scenes"][0]["background"] = "  "
    payload["scenes"][0]["characters"][0]["id"] = ""
    payload["scenes"][0]["dialogue"][0]["speaker"] = "   "

    doc, errors = parse_scene_document(payload)
    assert doc is None
    joined = "\n".join(errors)
    assert "title:" in joined
    assert "scenes[0].id:" in joined
    assert "scenes[0].background:" in joined
    assert "scenes[0].characters[0].id:" in joined
    assert "scenes[0].dialogue[0].speaker:" in joined


def test_parse_rejects_negative_timing_and_inverted_frame_ranges() -> None:
    """Negative durations/frames and end_frame < start_frame fail parse."""
    neg_payload = _valid_payload()
    neg_payload["scenes"][0]["duration_sec"] = -0.1
    neg_payload["scenes"][0]["start_frame"] = -1
    neg_payload["scenes"][0]["dialogue"][0]["start_sec"] = -1.0
    neg_payload["scenes"][0]["dialogue"][0]["end_frame"] = -2

    doc, errors = parse_scene_document(neg_payload)
    assert doc is None
    joined = "\n".join(errors)
    assert "scenes[0].duration_sec:" in joined
    assert "scenes[0].start_frame:" in joined
    assert "scenes[0].dialogue[0].start_sec:" in joined
    assert "scenes[0].dialogue[0].end_frame:" in joined

    inv_scene_payload = _valid_payload()
    inv_scene_payload["scenes"][0]["start_frame"] = 50
    inv_scene_payload["scenes"][0]["end_frame"] = 10

    doc2, errors2 = parse_scene_document(inv_scene_payload)
    assert doc2 is None
    assert "scenes[0]: end_frame must be greater than or equal to start_frame." in errors2

    inv_line_payload = _valid_payload()
    inv_line_payload["scenes"][0]["dialogue"][0]["start_frame"] = 30
    inv_line_payload["scenes"][0]["dialogue"][0]["end_frame"] = 20

    doc3, errors3 = parse_scene_document(inv_line_payload)
    assert doc3 is None
    assert (
        "scenes[0].dialogue[0]: end_frame must be greater than or equal to start_frame."
        in errors3
    )


def test_parse_handles_malformed_json_and_non_object_inputs() -> None:
    """Malformed JSON, invalid UTF-8 bytes, and non-dict JSON return readable errors."""
    doc1, err1 = parse_scene_document("{bad json")
    assert doc1 is None
    assert err1 and "Invalid JSON" in err1[0]

    doc2, err2 = parse_scene_document(b"\xff\xfe")
    assert doc2 is None
    assert err2 and "Invalid UTF-8" in err2[0]

    doc3, err3 = parse_scene_document("[1, 2, 3]")
    assert doc3 is None
    assert err3 == ["Scene document must be a JSON object."]


def test_validate_against_library_accepts_valid_document() -> None:
    """Valid SceneDocument passes library validation with zero errors."""
    doc = SceneDocument.model_validate(_valid_payload())
    assert validate_against_library(doc, _library()) == []


def test_validate_rejects_more_than_three_characters_in_scene() -> None:
    """More than 3 characters in one scene produces a readable error."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"].extend(
        [
            {"id": "ramu", "position": "center", "pose": "walking", "expression": "neutral"},
            {"id": "sita", "position": "left", "pose": "sitting", "expression": "sad"},
        ]
    )
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert any("Scene 1 (characters): has 4 characters, maximum allowed is 3." in e for e in errors)


def test_validate_rejects_unknown_character_id() -> None:
    """Unknown character id reports scene number and character field path."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"][0]["id"] = "ghost_boy"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert any(
        "Scene 1 (characters[0].id): unknown character id 'ghost_boy'." in e for e in errors
    )


def test_validate_rejects_unknown_pose() -> None:
    """Unknown pose reports scene number and pose field path."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"][0]["pose"] = "dancing"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == [
        "Scene 1 (characters[0].pose): unknown pose 'dancing' for character 'ramu'."
    ]


def test_validate_rejects_unknown_expression() -> None:
    """Unknown expression reports scene number and expression field path."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"][1]["expression"] = "sleepy"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == [
        "Scene 1 (characters[1].expression): unknown expression 'sleepy' for character 'sita'."
    ]


def test_validate_rejects_unknown_background_tag() -> None:
    """Unknown background tag reports scene number and background field."""
    payload = _valid_payload()
    payload["scenes"][0]["background"] = "moon_base"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == ["Scene 1 (background): unknown background tag 'moon_base'."]


def test_validate_rejects_unknown_sfx_tag() -> None:
    """Unknown sfx tag reports scene number and sfx index."""
    payload = _valid_payload()
    payload["scenes"][0]["sfx"] = ["birds", "laser_blast"]
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == ["Scene 1 (sfx[1]): unknown sfx tag 'laser_blast'."]


def test_validate_rejects_unknown_music_tag() -> None:
    """Unknown music tag reports scene number and music field."""
    payload = _valid_payload()
    payload["scenes"][0]["music"] = "heavy_metal"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == ["Scene 1 (music): unknown music tag 'heavy_metal'."]


def test_validate_exempts_narrator_from_scene_presence_and_action_checks() -> None:
    """Narrator speaker does not need to be in scene.characters and action is exempt."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"] = []
    payload["scenes"][0]["dialogue"] = [
        {
            "speaker": "narrator",
            "text": "एक समय की बात है।",
            "emotion": "neutral",
            "action": "arbitrary_action",
        }
    ]
    doc = SceneDocument.model_validate(payload)
    assert validate_against_library(doc, _library()) == []


def test_validate_rejects_speaker_not_in_scene() -> None:
    """Dialogue speaker missing from scene.characters produces a readable error."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"] = [payload["scenes"][0]["characters"][0]]
    payload["scenes"][0]["dialogue"].append(
        {"speaker": "sita", "text": "मैं आ रही हूँ!", "emotion": "happy"}
    )
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == [
        "Scene 1 (dialogue[2].speaker): speaker 'sita' is not in this scene."
    ]


def test_validate_rejects_unknown_dialogue_action_pose() -> None:
    """DialogueLine.action is validated against the speaker's poses."""
    payload = _valid_payload()
    payload["scenes"][0]["dialogue"][0]["action"] = "backflip"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == [
        "Scene 1 (dialogue[0].action): unknown action pose 'backflip' for speaker 'ramu'."
    ]


def test_validate_rejects_duplicate_character_in_same_scene() -> None:
    """Duplicate character IDs in the same scene are reported clearly."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"][1]["id"] = "ramu"
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == [
        "Scene 1 (characters[1].id): duplicate character 'ramu' in the same scene."
    ]


def test_validate_rejects_duplicate_scene_ids() -> None:
    """Duplicate scene IDs across scenes are reported clearly."""
    payload = _valid_payload()
    payload["scenes"].append(json.loads(json.dumps(payload["scenes"][0])))
    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert errors == ["Scene 1 (scenes[1].id): duplicate scene id 1."]


def test_validate_rejects_empty_dialogue_text_and_empty_dialogue_list() -> None:
    """Empty dialogue text and a scene with no dialogue lines are reported without raising."""
    payload = _valid_payload()
    payload["scenes"][0]["dialogue"][0]["text"] = "   "
    scene2 = json.loads(json.dumps(_valid_payload()["scenes"][0]))
    scene2["id"] = 2
    scene2["dialogue"] = []
    payload["scenes"].append(scene2)

    doc = SceneDocument.model_validate(payload)
    errors = validate_against_library(doc, _library())
    assert "Scene 1 (dialogue[0].text): dialogue text must not be empty." in errors
    assert "Scene 2 (dialogue): scene has no dialogue lines." in errors


def test_apply_scene_defaults_repairs_assets_is_pure_and_idempotent() -> None:
    """Repair asset refs, drop unknown chars, preserve input, and remain idempotent."""
    payload = _valid_payload()
    payload["scenes"][0]["background"] = "unknown_evening_spot"
    payload["scenes"][0]["time_of_day"] = "evening"
    payload["scenes"][0]["music"] = "unknown_track"
    payload["scenes"][0]["sfx"] = ["birds", "bad_sfx"]
    payload["scenes"][0]["characters"][0]["pose"] = "flying"
    payload["scenes"][0]["characters"][1]["expression"] = "confused"
    payload["scenes"][0]["characters"].append(
        {"id": "stranger", "position": "center", "pose": "standing", "expression": "neutral"}
    )
    payload["scenes"][0]["dialogue"][0]["action"] = "flying"

    original = SceneDocument.model_validate(payload)
    snapshot = original.model_copy(deep=True)
    lib = _library()

    repaired, fixes, remaining = apply_scene_defaults(original, lib)

    assert original == snapshot
    assert remaining == []
    assert repaired.scenes[0].background == "banyan_tree"
    assert repaired.scenes[0].music is None
    assert repaired.scenes[0].sfx == ["birds"]
    assert [c.id for c in repaired.scenes[0].characters] == ["ramu", "sita"]
    assert repaired.scenes[0].characters[0].pose == "standing"
    assert repaired.scenes[0].characters[1].expression == "neutral"
    assert repaired.scenes[0].dialogue[0].action is None
    assert len(fixes) == 7

    repaired_twice, fixes_twice, remaining_twice = apply_scene_defaults(repaired, lib)
    assert repaired_twice == repaired
    assert fixes_twice == []
    assert remaining_twice == []


def test_apply_scene_defaults_does_not_autofix_structural_or_dialogue_content_errors() -> None:
    """More than 3 chars, speaker not in scene, empty text, and empty dialogue remain errors."""
    payload = _valid_payload()
    payload["scenes"][0]["characters"] = [
        {"id": "ramu", "position": "left", "pose": "bad_pose", "expression": "happy"},
        {"id": "sita", "position": "right", "pose": "standing", "expression": "neutral"},
        {"id": "ramu", "position": "center", "pose": "walking", "expression": "neutral"},
        {"id": "sita", "position": "left", "pose": "sitting", "expression": "sad"},
    ]
    payload["scenes"][0]["dialogue"] = [
        {"speaker": "narrator", "text": "   ", "emotion": "neutral"}
    ]
    scene2 = json.loads(json.dumps(_valid_payload()["scenes"][0]))
    scene2["id"] = 2
    scene2["characters"] = []
    scene2["dialogue"] = [
        {"speaker": "ramu", "text": "Hello", "emotion": "happy"}
    ]
    scene3 = json.loads(json.dumps(_valid_payload()["scenes"][0]))
    scene3["id"] = 3
    scene3["dialogue"] = []
    payload["scenes"].extend([scene2, scene3])

    doc = SceneDocument.model_validate(payload)
    repaired, fixes, remaining = apply_scene_defaults(doc, _library())

    assert len(fixes) == 1
    assert len(repaired.scenes[0].characters) == 4
    joined = "\n".join(remaining)
    assert "has 4 characters, maximum allowed is 3." in joined
    assert "dialogue text must not be empty." in joined
    assert "speaker 'ramu' is not in this scene." in joined
    assert "scene has no dialogue lines." in joined


def test_apply_scene_defaults_picks_background_deterministically_on_ties() -> None:
    """When multiple backgrounds match time_of_day, tag sort order breaks ties deterministically."""
    lib = _library()
    # Both 'home_interior_lamp' and 'shop_interior' are time_of_day == 'indoor'.
    payload = _valid_payload()
    payload["scenes"][0]["time_of_day"] = "indoor"
    payload["scenes"][0]["background"] = "unknown_room"

    doc = SceneDocument.model_validate(payload)
    chosen = []
    for _ in range(3):
        repaired, fixes, remaining = apply_scene_defaults(doc, lib)
        assert remaining == []
        assert len(fixes) == 1
        chosen.append(repaired.scenes[0].background)

    assert chosen == ["home_interior_lamp", "home_interior_lamp", "home_interior_lamp"]


def test_scene_json_schema_file_matches_models_and_utf8_lf() -> None:
    """docs/scene.schema.json exists, uses UTF-8 without BOM + LF endings, and matches models."""
    schema_file: Path = SCHEMA_PATH
    assert schema_file.is_file(), (
        "Run scripts/export_scene_schema.py to generate docs/scene.schema.json"
    )

    raw_bytes = schema_file.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf"), "Schema file must not have UTF-8 BOM"
    assert b"\r\n" not in raw_bytes, "Schema file must use LF line endings"

    text = raw_bytes.decode("utf-8")
    assert text == render_scene_schema_json()
