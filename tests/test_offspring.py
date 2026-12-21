import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from anima_agent import AnimaAgent, Genome
import luanti_bridge
from luanti_bridge import create_offspring, handle_event, register_saved_population
from survival_team import SurvivalTeam


class OffspringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile_path = self.root / "offspring.json"
        self.team_path = self.root / "survival-team.json"
        self.team_status_path = self.root / "team-status.json"
        self.vault_patch = patch.object(luanti_bridge, "VAULT_DIR", self.temp.name)
        self.path_patch = patch.object(luanti_bridge, "OFFSPRING_PATH", str(self.profile_path))
        self.team_status_patch = patch.object(
            luanti_bridge, "TEAM_STATUS_PATH", str(self.team_status_path))
        self.vault_patch.start()
        self.path_patch.start()
        self.team_status_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(self.path_patch.stop)
        self.addCleanup(self.team_status_patch.stop)
        self.team = SurvivalTeam(str(self.team_path))
        genes = {key: 0.5 for key in Genome.GENE_KEYS}
        self.parent = AnimaAgent(
            name="Aya", genome=Genome(genes), start_background=False,
            memory_dir=self.temp.name,
        )
        self.addCleanup(self.parent.stop)

    def test_offspring_gets_inherited_genome_lineage_and_separate_memory(self):
        request = {
            "child_name": "Aya-child-001",
            "requester": "singleplayer",
            "position": {"x": 1, "y": 2, "z": 3},
            "role": "defender",
        }
        with patch("anima_agent.random.random", return_value=1.0):
            birth = create_offspring(self.parent, request, self.team)

        self.assertEqual(birth["status"], "born")
        self.assertEqual(birth["parents"], ["Aya"])
        self.assertEqual(birth["role"], "defender")
        self.assertEqual(birth["genome"], self.parent.genome.genes)
        self.assertTrue((self.root / "Aya-child-001_learning.json").is_file())
        self.assertTrue((self.root / "Aya-child-001_development.json").is_file())
        self.assertTrue(self.profile_path.is_file())
        status = json.loads(self.team_status_path.read_text())
        self.assertEqual(status["roles"]["defender"]["members"], ["Aya-child-001"])

        saved = json.loads((self.root / "Aya-child-001_gen1.json").read_text())
        self.assertEqual(saved["lineage"]["parents"], ["Aya"])
        self.assertEqual(saved["role"], "defender")
        self.assertEqual(saved["generation"], 1)
        self.assertEqual(saved["genome"], self.parent.genome.genes)

    def test_offspring_name_is_validated_before_saving(self):
        with self.assertRaises(ValueError):
            create_offspring(self.parent, {"child_name": "../outside"})
        self.assertEqual(list(self.root.glob("Aya-child-*")), [])

    def test_existing_game_body_registers_its_role_after_world_restart(self):
        handle_event(self.parent, {"kind": "agent_spawned", "data": {
            "agent_name": "Aya-child-001", "role": "defender", "generation": 1,
        }}, team=self.team)
        self.assertEqual(self.team.role_for("Aya-child-001"), "defender")
        self.assertTrue(self.team_status_path.is_file())

    def test_saved_offspring_roster_is_restored_after_bridge_restart(self):
        (self.root / "Aya-child-007_gen1.json").write_text(json.dumps({
            "name": "Aya-child-007", "generation": 1,
        }))
        register_saved_population(self.team, self.temp.name)
        self.assertEqual(self.team.role_for("Aya-child-007"), "teacher")

    def test_bridge_restarts_from_aya_instead_of_an_offspring(self):
        with patch.object(luanti_bridge.GenomeEncoder, "list_vault", return_value=[
            "Aya-child-001_gen1.json", "Aya_gen9.json", "Aya_gen2.json",
        ]), patch.object(luanti_bridge.GenomeEncoder, "load_from_disk") as load:
            luanti_bridge.load_agent()

        self.assertEqual(load.call_args.args[0], str(self.root / "Aya_gen9.json"))


if __name__ == "__main__":
    unittest.main()
