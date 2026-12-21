"""Persistent role roster and evidence gate for the survival transition."""

import json
import time

from anima_evolution import QUALITY_KEYS, atomic_json


ROLE_REQUIREMENTS = {
    "builder": {"verified_shelter"},
    "defender": {"walker_defended", "mine_turtle_defended"},
    "hunter": {"food_returned_home"},
    "crafter": {"materials_gathered", "tool_crafted"},
    "teacher": {"skill_transfer_verified"},
}


class SurvivalTeam:
    VERSION = 1

    def __init__(self, path):
        self.path = path
        self.members = {}
        self.evidence = {}
        self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict) or data.get("version") != self.VERSION:
                return
            members = data.get("members")
            evidence = data.get("evidence")
            if isinstance(members, dict):
                self.members = {
                    str(name): dict(member)
                    for name, member in members.items()
                    if isinstance(member, dict) and member.get("role") in ROLE_REQUIREMENTS
                }
            if isinstance(evidence, dict):
                self.evidence = {
                    str(name): dict(proofs)
                    for name, proofs in evidence.items()
                    if isinstance(proofs, dict)
                }
        except (OSError, json.JSONDecodeError):
            return

    def register(self, name, role, generation=0):
        if role not in ROLE_REQUIREMENTS:
            raise ValueError(f"Unknown survival role: {role}")
        name = str(name).strip()
        if not name:
            raise ValueError("Agent name is required")
        try:
            generation = max(0, int(generation))
        except (TypeError, ValueError):
            generation = 0
        member = {
            "role": role,
            "generation": generation,
        }
        changed = self.members.get(name) != member
        self.members[name] = member
        if changed:
            self.save()
        return changed

    def save(self):
        atomic_json(self.path, {
            "version": self.VERSION,
            "members": self.members,
            "evidence": self.evidence,
        })

    def observe(self, name, role, event):
        if name not in self.members or self.members[name]["role"] != role:
            return False
        kind = event.get("kind")
        data = event.get("data") or {}
        if not isinstance(data, dict):
            return False
        proofs = []
        if role == "builder" and kind == "build_completed":
            quality = data.get("quality") or {}
            if isinstance(quality, dict) and all(quality.get(key) is True for key in QUALITY_KEYS):
                proofs.append("verified_shelter")
        elif role == "defender" and kind == "threat_defended" and data.get("success") is True:
            target = str(data.get("target", "")).casefold()
            if target.endswith(":walker") or target == "walker":
                proofs.append("walker_defended")
            elif target.endswith(":mineturtle") or target == "mineturtle":
                proofs.append("mine_turtle_defended")
        elif role == "hunter" and kind == "hunting_completed":
            if data.get("returned_home") is True and self._positive_count(data.get("food_count")):
                proofs.append("food_returned_home")
        elif role == "crafter":
            material_count = data.get("count", data.get("blocks", data.get("amount", 0)))
            if kind == "resource_gathered" and self._positive_count(material_count):
                proofs.append("materials_gathered")
            elif kind == "crafting_completed" and data.get("survival_tool") is True:
                proofs.append("tool_crafted")
        elif role == "teacher" and kind == "knowledge_transfer":
            if data.get("verified") is True and data.get("learner"):
                proofs.append("skill_transfer_verified")
        if not proofs:
            return False

        member_evidence = self.evidence.setdefault(name, {})
        changed = False
        for proof in proofs:
            if proof not in member_evidence:
                member_evidence[proof] = {
                    "time": time.time(),
                    "event": kind,
                }
                changed = True
        if changed:
            self.save()
        return changed

    def role_for(self, name):
        member = self.members.get(str(name))
        return member.get("role") if member else None

    @staticmethod
    def _positive_count(value):
        try:
            return int(value) > 0
        except (TypeError, ValueError):
            return False

    def summary(self):
        roles = {}
        complete_roles = 0
        for role, required in ROLE_REQUIREMENTS.items():
            members = sorted(
                name for name, info in self.members.items()
                if info.get("role") == role
            )
            proof_names = set()
            for name in members:
                proof_names.update(self.evidence.get(name, {}).keys())
            missing = sorted(required - proof_names)
            complete = bool(members) and not missing
            complete_roles += int(complete)
            roles[role] = {
                "members": members,
                "required_proofs": sorted(required),
                "proofs": sorted(proof_names),
                "missing": missing,
                "complete": complete,
            }
        return {
            "ready": complete_roles == len(ROLE_REQUIREMENTS),
            "complete_roles": complete_roles,
            "required_roles": len(ROLE_REQUIREMENTS),
            "members": [
                {"name": name, **details}
                for name, details in sorted(self.members.items())
            ],
            "roles": roles,
        }

    def publish(self, path):
        atomic_json(path, self.summary())
