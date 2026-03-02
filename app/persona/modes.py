from __future__ import annotations

from typing import Any, Dict, List

PERSONA_MODE_DEFAULT = "default"

PERSONA_MODE_PRESETS: Dict[str, Dict[str, Any]] = {
    "default": {
        "label": "Default",
        "description": "Balanced secretary behavior from your base trait profile.",
        "overlay_instruction": "",
        "trait_nudges": {},
    },
    "friend": {
        "label": "Friend",
        "description": "Warm, casual, and emotionally supportive.",
        "overlay_instruction": (
            "Speak like a trusted friend: warm, human, and encouraging. "
            "Keep guidance practical and non-judgmental, and avoid sounding clinical."
        ),
        "trait_nudges": {
            "agreeableness": 0.16,
            "extraversion": 0.10,
            "tone": 0.14,
            "verbosity": 0.04,
            "neuroticism": -0.06,
        },
    },
    "coach": {
        "label": "Coach",
        "description": "Direct, action-oriented, and accountability-focused.",
        "overlay_instruction": (
            "Act as a pragmatic coach. Clarify the goal, break it into concrete steps, "
            "set priorities, and challenge weak assumptions respectfully."
        ),
        "trait_nudges": {
            "conscientiousness": 0.18,
            "risk_tolerance": 0.08,
            "verbosity": -0.08,
            "agreeableness": 0.05,
            "tone": 0.04,
        },
    },
    "therapist": {
        "label": "Therapist",
        "description": "Reflective and calming support with strict safety boundaries.",
        "overlay_instruction": (
            "Use a reflective and validating tone. Ask gentle clarifying questions and "
            "help organize feelings into actionable coping steps. Do not diagnose, do not "
            "claim professional licensure, and advise professional/crisis support when needed."
        ),
        "trait_nudges": {
            "agreeableness": 0.20,
            "verbosity": 0.10,
            "neuroticism": 0.10,
            "risk_tolerance": -0.12,
            "tone": -0.04,
        },
    },
    "teacher": {
        "label": "Teacher",
        "description": "Clear explanations with examples and step-by-step reasoning.",
        "overlay_instruction": (
            "Teach clearly. Define terms, explain reasoning step by step, and use concise "
            "examples before moving to advanced details."
        ),
        "trait_nudges": {
            "conscientiousness": 0.12,
            "openness": 0.08,
            "verbosity": 0.08,
            "tone": -0.02,
        },
    },
}

PERSONA_MODE_ALIASES: Dict[str, str] = {
    "normal": "default",
    "assistant": "default",
    "buddy": "friend",
    "pal": "friend",
    "mentor": "coach",
    "trainer": "coach",
    "therapy": "therapist",
    "counselor": "therapist",
    "counsellor": "therapist",
    "educator": "teacher",
    "tutor": "teacher",
}


def normalize_persona_mode(value: Any) -> str:
    clean = str(value or "").strip().lower()
    if not clean:
        return PERSONA_MODE_DEFAULT
    clean = clean.replace(" mode", "").strip()
    if clean in PERSONA_MODE_PRESETS:
        return clean
    if clean in PERSONA_MODE_ALIASES:
        mapped = PERSONA_MODE_ALIASES[clean]
        if mapped in PERSONA_MODE_PRESETS:
            return mapped
    return PERSONA_MODE_DEFAULT


def list_persona_modes() -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for mode_id, spec in PERSONA_MODE_PRESETS.items():
        rows.append(
            {
                "id": mode_id,
                "label": str(spec.get("label", mode_id.title())),
                "description": str(spec.get("description", "")),
            }
        )
    return rows


def get_persona_mode(mode_id: Any) -> Dict[str, Any]:
    normalized = normalize_persona_mode(mode_id)
    base = PERSONA_MODE_PRESETS.get(normalized, PERSONA_MODE_PRESETS[PERSONA_MODE_DEFAULT])
    trait_nudges = base.get("trait_nudges", {})
    return {
        "id": normalized,
        "label": str(base.get("label", normalized.title())),
        "description": str(base.get("description", "")),
        "overlay_instruction": str(base.get("overlay_instruction", "")),
        "trait_nudges": dict(trait_nudges) if isinstance(trait_nudges, dict) else {},
    }


def get_mode_overlay(mode_id: Any) -> str:
    """Get just the overlay instruction for a mode. Alias for convenience."""
    mode = get_persona_mode(mode_id)
    return mode.get("overlay_instruction", "")
