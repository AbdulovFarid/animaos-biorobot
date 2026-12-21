import tempfile
from pathlib import Path
import unittest

from anima_evolution import QUALITY_KEYS
from survival_team import ROLE_REQUIREMENTS, SurvivalTeam


class SurvivalTeamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "team.json"
        self.team = SurvivalTeam(str(self.path))

    def register_full_team(self):
        for index, role in enumerate(ROLE_REQUIREMENTS):
            self.team.register(f"agent-{index}", role, index)

    def test_survival_requires_all_roles_and_measured_training(self):
        self.register_full_team()
        status = self.team.summary()
        self.assertFalse(status["ready"])
        self.assertEqual(status["complete_roles"], 0)
        self.assertEqual(status["roles"]["defender"]["missing"], [
            "mine_turtle_defended", "walker_defended",
        ])

    def test_survival_becomes_ready_only_after_role_specific_evidence(self):
        self.register_full_team()
        by_role = {
            self.team.members[name]["role"]: name
            for name in self.team.members
        }
        events = [
            ("builder", {"kind": "build_completed", "data": {
                "quality": {key: True for key in QUALITY_KEYS},
            }}),
            ("defender", {"kind": "threat_defended", "data": {
                "success": True, "target": "rp_mobs_mobs:walker",
            }}),
            ("defender", {"kind": "threat_defended", "data": {
                "success": True, "target": "rp_mobs_mobs:mineturtle",
            }}),
            ("hunter", {"kind": "hunting_completed", "data": {
                "returned_home": True, "food_count": 2,
            }}),
            ("crafter", {"kind": "resource_gathered", "data": {"count": 6}}),
            ("crafter", {"kind": "crafting_completed", "data": {"survival_tool": True}}),
            ("teacher", {"kind": "knowledge_transfer", "data": {
                "verified": True, "learner": by_role["builder"],
            }}),
        ]
        for role, event in events:
            self.team.observe(by_role[role], role, event)

        status = self.team.summary()
        self.assertTrue(status["ready"])
        self.assertEqual(status["complete_roles"], 5)

    def test_unverified_or_wrong_agent_events_do_not_count(self):
        self.team.register("builder-1", "builder")
        self.team.register("defender-1", "defender")
        self.assertFalse(self.team.observe("builder-1", "builder", {
            "kind": "build_completed", "data": {"quality": {"roof": True}},
        }))
        self.assertFalse(self.team.observe("builder-1", "defender", {
            "kind": "threat_defended", "data": {
                "success": True, "target": "rp_mobs_mobs:walker",
            },
        }))
        self.assertFalse(self.team.observe("defender-1", "defender", {
            "kind": "threat_defended", "data": {
                "success": False, "target": "rp_mobs_mobs:walker",
            },
        }))
        self.assertFalse(self.team.summary()["ready"])

    def test_roles_and_proofs_survive_restart(self):
        self.register_full_team()
        defender = next(name for name, data in self.team.members.items()
                        if data["role"] == "defender")
        self.team.observe(defender, "defender", {
            "kind": "threat_defended", "data": {
                "success": True, "target": "rp_mobs_mobs:walker",
            },
        })

        restored = SurvivalTeam(str(self.path))
        self.assertEqual(restored.members[defender]["role"], "defender")
        self.assertIn("walker_defended", restored.summary()["roles"]["defender"]["proofs"])


if __name__ == "__main__":
    unittest.main()
