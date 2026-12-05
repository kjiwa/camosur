"""Typed reader for persona.toml."""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

NICK_RE = re.compile(r"[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,31}")
PERSONA_KEYS = frozenset(
    {
        "name",
        "voice",
        "background",
        "interests",
        "typing",
        "samples",
        "never",
        "lines",
        "activities",
    }
)
LINES_KEYS = frozenset({"signoff", "camp"})


def _require_str(raw: dict, key: str, errors: list[str], prefix: str = "") -> str:
    label = f"{prefix}.{key}" if prefix else key
    val = raw.get(key)
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{label}: must be a non-empty string")
        return ""
    if not val.isascii():
        errors.append(f"{label}: must be ASCII")
    return val


def _require_list(
    raw: dict, key: str, errors: list[str], prefix: str = "", required: bool = True
) -> tuple[str, ...]:
    label = f"{prefix}.{key}" if prefix else key
    if key not in raw:
        if required:
            errors.append(f"{label}: missing required list of strings")
        return ()
    val = raw[key]
    if not isinstance(val, list) or (required and not val):
        errors.append(f"{label}: must be a non-empty list of strings")
        return ()
    out = []
    for i, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{label}[{i}]: must be a non-empty string")
        elif not item.isascii():
            errors.append(f"{label}[{i}]: must be ASCII")
        else:
            out.append(item)
    return tuple(out)


def _reject_legacy(raw: dict, errors: list[str]) -> None:
    if "sheet" in raw:
        errors.append(
            "legacy [sheet] section is not supported; move its fields to the top level"
        )
        if isinstance(raw["sheet"], dict) and "people" in raw["sheet"]:
            errors.append(
                "legacy [sheet.people] is not supported; use `/msg <bot> directive add <handle> <text>` instead"
            )
    if "people" in raw:
        errors.append(
            "[people] is not supported in persona.toml; use `/msg <bot> directive add <handle> <text>` instead"
        )


def _parse_lines(
    lines: object, errors: list[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Returns the `signoff` and `camp` lines of the `[lines]` table."""
    if not isinstance(lines, dict):
        errors.append("[lines]: missing required table with signoff")
        return (), ()
    for key in sorted(set(lines) - LINES_KEYS):
        errors.append(f"[lines]: unknown key {key!r}")
    signoff = _require_list(lines, "signoff", errors, prefix="lines")
    camp = _require_list(lines, "camp", errors, prefix="lines", required=False)
    return signoff, camp


def _parse_activity(name: str, table: dict, errors: list[str]) -> dict[str, str]:
    section: dict[str, str] = {}
    for key, value in table.items():
        if not isinstance(value, str):
            errors.append(f"activities.{name}.{key}: must be a string")
        elif not value.isascii():
            errors.append(f"activities.{name}.{key}: must be ASCII")
        else:
            section[key] = value
    return section


def _parse_activities(
    activities: object, errors: list[str]
) -> dict[str, dict[str, str]]:
    if activities is None:
        return {}
    if not isinstance(activities, dict):
        errors.append("[activities]: must be a table")
        return {}
    parsed: dict[str, dict[str, str]] = {}
    for name, table in activities.items():
        if not isinstance(table, dict):
            errors.append(f"[activities.{name}]: must be a table")
            continue
        parsed[name] = _parse_activity(name, table, errors)
    return parsed


@dataclass(frozen=True)
class Persona:
    name: str
    voice: str
    background: str
    interests: tuple[str, ...]
    typing: str
    samples: tuple[str, ...]
    never: tuple[str, ...]
    signoff: tuple[str, ...]
    camp: tuple[str, ...] = ()
    activities: dict[str, dict[str, str]] = field(default_factory=dict)

    def activity_prompt(self, name: str) -> str:
        """Returns the prompt configured for `[activities.<name>]`, or empty string."""
        return self.activities.get(name, {}).get("prompt", "")

    @property
    def west_marches(self) -> str:
        return self.activity_prompt("west_marches")

    @classmethod
    def load(cls, path: str | Path) -> "Persona":
        target = Path(path)
        try:
            raw = tomllib.loads(target.read_text())
        except tomllib.TOMLDecodeError as err:
            raise ValueError(f"{target}: invalid TOML ({err})") from err

        errors: list[str] = []
        _reject_legacy(raw, errors)
        for key in sorted(set(raw) - PERSONA_KEYS - {"sheet", "people"}):
            errors.append(f"unknown key {key!r}")

        name = _require_str(raw, "name", errors)
        if name and not NICK_RE.fullmatch(name):
            errors.append(
                f"name {name!r}: must be a valid ASCII IRC nick (1-32 chars, no spaces)"
            )
        voice = _require_str(raw, "voice", errors)
        background = _require_str(raw, "background", errors)
        interests = _require_list(raw, "interests", errors)
        typing = _require_str(raw, "typing", errors)
        samples = _require_list(raw, "samples", errors)
        never = _require_list(raw, "never", errors)
        signoff, camp = _parse_lines(raw.get("lines"), errors)
        activities = _parse_activities(raw.get("activities"), errors)

        if errors:
            joined = "\n  - ".join(errors)
            raise ValueError(f"{target}: invalid persona:\n  - {joined}")

        return cls(
            name=name,
            voice=voice,
            background=background,
            interests=interests,
            typing=typing,
            samples=samples,
            never=never,
            signoff=signoff,
            camp=camp,
            activities=activities,
        )
