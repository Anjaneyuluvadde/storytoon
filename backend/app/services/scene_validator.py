import json
from typing import Any

from pydantic import ValidationError

from app.schemas.scene import Scene, SceneCharacter, SceneDocument, TimeOfDay
from app.services.asset_library import AssetLibrary

MAX_CHARACTERS_PER_SCENE = 3
NARRATOR_SPEAKER = "narrator"


def _format_error_loc(loc: tuple[int | str, ...]) -> str:
    if not loc:
        return "document"
    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"[{item}]")
        else:
            parts.append(str(item))
    return ".".join(parts)


def parse_scene_document(raw: object) -> tuple[SceneDocument | None, list[str]]:
    """Parse raw JSON text/bytes/dict into SceneDocument, returning readable errors on failure."""
    data: Any = raw
    if isinstance(raw, bytes):
        try:
            raw_text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            return None, [f"Invalid UTF-8 JSON input: {exc}."]
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return None, [f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}."]
    elif isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            return None, [f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}."]

    if not isinstance(data, dict):
        return None, ["Scene document must be a JSON object."]

    try:
        document = SceneDocument.model_validate(data)
    except ValidationError as exc:
        errors: list[str] = []
        for err in exc.errors():
            path = _format_error_loc(err.get("loc", ()))
            msg = str(err.get("msg", "invalid value"))
            if msg.startswith("Value error, "):
                msg = msg[len("Value error, ") :]
            msg = msg.rstrip(".")
            errors.append(f"{path}: {msg}.")
        return None, errors

    return document, []


def _validate_scene_characters(
    scene: Scene, library: AssetLibrary
) -> tuple[list[str], set[str]]:
    errors: list[str] = []
    scene_char_ids: set[str] = set()
    scene_label = f"Scene {scene.id}"

    if len(scene.characters) > MAX_CHARACTERS_PER_SCENE:
        errors.append(
            f"{scene_label} (characters): has {len(scene.characters)} characters, "
            f"maximum allowed is {MAX_CHARACTERS_PER_SCENE}."
        )

    for char_idx, char in enumerate(scene.characters):
        if char.id in scene_char_ids:
            errors.append(
                f"{scene_label} (characters[{char_idx}].id): "
                f"duplicate character '{char.id}' in the same scene."
            )
        scene_char_ids.add(char.id)

        manifest = library.get_character(char.id)
        if manifest is None:
            errors.append(
                f"{scene_label} (characters[{char_idx}].id): "
                f"unknown character id '{char.id}'."
            )
            continue

        if char.pose not in manifest.poses:
            errors.append(
                f"{scene_label} (characters[{char_idx}].pose): "
                f"unknown pose '{char.pose}' for character '{char.id}'."
            )
        if char.expression not in manifest.expressions:
            errors.append(
                f"{scene_label} (characters[{char_idx}].expression): "
                f"unknown expression '{char.expression}' for character '{char.id}'."
            )

    return errors, scene_char_ids


def _validate_scene_dialogue(
    scene: Scene, scene_char_ids: set[str], library: AssetLibrary
) -> list[str]:
    errors: list[str] = []
    scene_label = f"Scene {scene.id}"

    if not scene.dialogue:
        errors.append(f"{scene_label} (dialogue): scene has no dialogue lines.")
        return errors

    for line_idx, line in enumerate(scene.dialogue):
        if not line.text.strip():
            errors.append(
                f"{scene_label} (dialogue[{line_idx}].text): dialogue text must not be empty."
            )

        if line.speaker == NARRATOR_SPEAKER:
            continue

        if line.speaker not in scene_char_ids:
            errors.append(
                f"{scene_label} (dialogue[{line_idx}].speaker): "
                f"speaker '{line.speaker}' is not in this scene."
            )

        if line.action is not None:
            speaker_manifest = library.get_character(line.speaker)
            if speaker_manifest is not None and line.action not in speaker_manifest.poses:
                errors.append(
                    f"{scene_label} (dialogue[{line_idx}].action): "
                    f"unknown action pose '{line.action}' for speaker '{line.speaker}'."
                )

    return errors


def validate_against_library(scene_document: SceneDocument, library: AssetLibrary) -> list[str]:
    """Validate a parsed SceneDocument against the fixed AssetLibrary without raising."""
    errors: list[str] = []
    seen_scene_ids: set[int] = set()

    for scene_idx, scene in enumerate(scene_document.scenes):
        scene_label = f"Scene {scene.id}"

        if scene.id in seen_scene_ids:
            errors.append(
                f"{scene_label} (scenes[{scene_idx}].id): duplicate scene id {scene.id}."
            )
        seen_scene_ids.add(scene.id)

        if not library.has_background(scene.background):
            errors.append(
                f"{scene_label} (background): unknown background tag '{scene.background}'."
            )

        if scene.music is not None and not library.has_music(scene.music):
            errors.append(f"{scene_label} (music): unknown music tag '{scene.music}'.")

        for sfx_idx, sfx_tag in enumerate(scene.sfx):
            if not library.has_sfx(sfx_tag):
                errors.append(
                    f"{scene_label} (sfx[{sfx_idx}]): unknown sfx tag '{sfx_tag}'."
                )

        char_errors, scene_char_ids = _validate_scene_characters(scene, library)
        errors.extend(char_errors)
        errors.extend(_validate_scene_dialogue(scene, scene_char_ids, library))

    return errors


def _pick_closest_background(time_of_day: TimeOfDay, library: AssetLibrary) -> str | None:
    backgrounds = library.list_backgrounds()
    if not backgrounds:
        return None
    # list_backgrounds() is sorted deterministically by tag.
    matching = [bg.tag for bg in backgrounds if bg.time_of_day == time_of_day.value]
    return matching[0] if matching else backgrounds[0].tag


def apply_scene_defaults(
    scene_document: SceneDocument, library: AssetLibrary
) -> tuple[SceneDocument, list[str], list[str]]:
    """Repair invalid asset references with deterministic defaults and return remaining errors."""
    repaired = scene_document.model_copy(deep=True)
    fixes: list[str] = []

    for scene in repaired.scenes:
        scene_label = f"Scene {scene.id}"

        if not library.has_background(scene.background):
            fallback_bg = _pick_closest_background(scene.time_of_day, library)
            if fallback_bg is not None:
                fixes.append(
                    f"{scene_label} (background): replaced unknown background "
                    f"'{scene.background}' with '{fallback_bg}'."
                )
                scene.background = fallback_bg

        if scene.music is not None and not library.has_music(scene.music):
            fixes.append(
                f"{scene_label} (music): cleared unknown music tag '{scene.music}' to null."
            )
            scene.music = None

        if scene.sfx:
            kept_sfx: list[str] = []
            for sfx_tag in scene.sfx:
                if library.has_sfx(sfx_tag):
                    kept_sfx.append(sfx_tag)
                else:
                    fixes.append(
                        f"{scene_label} (sfx): removed unknown sfx tag '{sfx_tag}'."
                    )
            scene.sfx = kept_sfx

        kept_characters: list[SceneCharacter] = []
        for char in scene.characters:
            manifest = library.get_character(char.id)
            if manifest is None:
                fixes.append(
                    f"{scene_label} (characters): dropped unknown character '{char.id}'."
                )
                continue

            if char.pose not in manifest.poses:
                fixes.append(
                    f"{scene_label} (characters[{char.id}].pose): replaced unknown pose "
                    f"'{char.pose}' with default '{manifest.default_pose}'."
                )
                char.pose = manifest.default_pose

            if char.expression not in manifest.expressions:
                fallback_expr = (
                    "neutral"
                    if "neutral" in manifest.expressions
                    else sorted(manifest.expressions)[0]
                )
                fixes.append(
                    f"{scene_label} (characters[{char.id}].expression): replaced unknown "
                    f"expression '{char.expression}' with '{fallback_expr}'."
                )
                char.expression = fallback_expr

            kept_characters.append(char)
        scene.characters = kept_characters

        for line in scene.dialogue:
            if line.speaker == NARRATOR_SPEAKER or line.action is None:
                continue
            speaker_manifest = library.get_character(line.speaker)
            if speaker_manifest is not None and line.action not in speaker_manifest.poses:
                fixes.append(
                    f"{scene_label} (dialogue.action): cleared unknown action "
                    f"'{line.action}' for speaker '{line.speaker}'."
                )
                line.action = None

    remaining_errors = validate_against_library(repaired, library)
    return repaired, fixes, remaining_errors
