"""Programmable IF-THIS-THEN-THAT Auto-Pilot Rules Engine for downloads."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from urllib.parse import urlparse

from infrastructure.database.repositories import SettingsRepository

_STORAGE_KEY = "autopilot_rules_v1"
logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AutoPilotRule:
    """User-defined automation rule evaluated when a download is added."""

    rule_id: str
    name: str
    enabled: bool = True
    # Match criteria (empty/0 means wildcard)
    domain_contains: str = ""
    extension_equals: str = ""  # e.g. ".zip" or ".iso,.tar"
    filename_contains: str = ""
    # Actions applied when matched
    target_queue: str = ""
    priority_boost: int = 0
    bandwidth_limit_kbps: int = 0  # 0 = leave default
    auto_extract_zip: bool = False
    pause_for_review: bool = False

    def matches(self, *, url: str, filename: str) -> bool:
        if not self.enabled:
            return False
        host = urlparse(url).netloc.lower()
        fname_l = filename.lower()
        ext = PurePosixPath(fname_l).suffix

        has_condition = False
        if self.domain_contains.strip():
            has_condition = True
            needle = self.domain_contains.strip().lower()
            if needle not in host and needle not in url.lower():
                return False

        if self.extension_equals.strip():
            has_condition = True
            allowed = {
                e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}"
                for e in self.extension_equals.split(",")
                if e.strip()
            }
            if ext not in allowed:
                return False

        if self.filename_contains.strip():
            has_condition = True
            if self.filename_contains.strip().lower() not in fname_l:
                return False

        return has_condition


@dataclass(frozen=True, slots=True)
class AutoPilotEvaluation:
    """Combined actions resolved from matching enabled Auto-Pilot rules."""

    matched_rule_names: tuple[str, ...]
    target_queue: str | None
    priority_boost: int
    bandwidth_limit_kbps: int | None
    auto_extract_zip: bool
    pause_for_review: bool


class AutoPilotEngine:
    """Persists, manages, and evaluates Auto-Pilot automation rules safely."""

    def __init__(self, settings_repo: SettingsRepository) -> None:
        self._repo = settings_repo
        self._lock = threading.Lock()
        self._rules: list[AutoPilotRule] = self._load()

    def _load(self) -> list[AutoPilotRule]:
        raw = self._repo.get_all().get(_STORAGE_KEY)
        if not raw:
            return []
        try:
            items = json.loads(raw)
        except Exception:
            return []
        loaded: list[AutoPilotRule] = []
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                try:
                    loaded.append(
                        AutoPilotRule(
                            rule_id=str(entry.get("rule_id") or uuid.uuid4().hex[:8]),
                            name=str(entry.get("name") or "Rule"),
                            enabled=bool(entry.get("enabled", True)),
                            domain_contains=str(entry.get("domain_contains") or ""),
                            extension_equals=str(entry.get("extension_equals") or ""),
                            filename_contains=str(entry.get("filename_contains") or ""),
                            target_queue=str(entry.get("target_queue") or ""),
                            priority_boost=int(entry.get("priority_boost", 0)),
                            bandwidth_limit_kbps=max(0, int(entry.get("bandwidth_limit_kbps", 0))),
                            auto_extract_zip=bool(entry.get("auto_extract_zip", False)),
                            pause_for_review=bool(entry.get("pause_for_review", False)),
                        )
                    )
                except Exception as exc:
                    logger.debug("Skipping malformed Auto-Pilot rule: %s", exc)
                    continue
        return loaded

    def _save_locked(self) -> None:
        payload = json.dumps([asdict(r) for r in self._rules], indent=2)
        self._repo.set_many({_STORAGE_KEY: payload})

    def list_rules(self) -> list[AutoPilotRule]:
        with self._lock:
            return [AutoPilotRule(**asdict(r)) for r in self._rules]

    def add_rule(self, rule: AutoPilotRule) -> AutoPilotRule:
        with self._lock:
            if not rule.rule_id:
                rule.rule_id = uuid.uuid4().hex[:8]
            self._rules.append(rule)
            self._save_locked()
            return AutoPilotRule(**asdict(rule))

    def toggle_rule(self, rule_id: str) -> bool:
        with self._lock:
            for r in self._rules:
                if r.rule_id == rule_id:
                    r.enabled = not r.enabled
                    self._save_locked()
                    return r.enabled
            return False

    def delete_rule(self, rule_id: str) -> bool:
        with self._lock:
            before = len(self._rules)
            self._rules = [r for r in self._rules if r.rule_id != rule_id]
            if len(self._rules) != before:
                self._save_locked()
                return True
            return False

    def evaluate(self, *, url: str, filename: str) -> AutoPilotEvaluation:
        with self._lock:
            matched: list[AutoPilotRule] = [
                r for r in self._rules if r.matches(url=url, filename=filename)
            ]

        if not matched:
            return AutoPilotEvaluation(
                matched_rule_names=(),
                target_queue=None,
                priority_boost=0,
                bandwidth_limit_kbps=None,
                auto_extract_zip=False,
                pause_for_review=False,
            )

        target_queue: str | None = None
        priority_boost = 0
        cap_kbps: int | None = None
        auto_extract = False
        pause_review = False
        names: list[str] = []

        for r in matched:
            names.append(r.name)
            if r.target_queue.strip():
                target_queue = r.target_queue.strip()
            priority_boost += r.priority_boost
            if r.bandwidth_limit_kbps > 0:
                cap_kbps = (
                    r.bandwidth_limit_kbps
                    if cap_kbps is None
                    else min(cap_kbps, r.bandwidth_limit_kbps)
                )
            if r.auto_extract_zip:
                auto_extract = True
            if r.pause_for_review:
                pause_review = True

        return AutoPilotEvaluation(
            matched_rule_names=tuple(names),
            target_queue=target_queue,
            priority_boost=priority_boost,
            bandwidth_limit_kbps=cap_kbps,
            auto_extract_zip=auto_extract,
            pause_for_review=pause_review,
        )
