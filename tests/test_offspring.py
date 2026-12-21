import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from anima_agent import AnimaAgent, Genome
import luanti_bridge
from luanti_bridge import create_offspring


class OffspringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile_path = self.root / "offspring.json"
        self.vault_patch = patch.object(luanti_bridge, "VAULT_DIR", self.temp.name)
        self.path_patch = patch.object(luanti_bridge, "OFFSPRING_PATH", str(self.profile_path))
        self.vault_patch.start()
        self.path_patch.start()
        self.addCleanup(self.vault_patch.stop)
        self.addCleanup(self.path_patch.stop)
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
        }
        with patch("anima_agent.random.random", return_value=1.0):
            birth = create_offspring(self.parent, request)

        self.assertEqual(birth["status"], "born")
        self.assertEqual(birth["parents"], ["Aya"])
        self.assertEqual(birth["genome"], self.parent.genome.genes)
        self.assertTrue((self.root / "Aya-child-001_learning.json").is_file())
        self.assertTrue((self.root / "Aya-child-001_development.json").is_file())
        self.assertTrue(self.profile_path.is_file())

        saved = json.loads((self.root / "Aya-child-001_gen1.json").read_text())
        self.assertEqual(saved["lineage"]["parents"], ["Aya"])
        self.assertEqual(saved["generation"], 1)
        self.assertEqual(saved["genome"], self.parent.genome.genes)

    def test_offspring_name_is_validated_before_saving(self):
        with self.assertRaises(ValueError):
            create_offspring(self.parent, {"child_name": "../outside"})
        self.assertEqual(list(self.root.glob("Aya-child-*")), [])

    def test_bridge_restarts_from_aya_instead_of_an_offspring(self):
        with patch.object(luanti_bridge.GenomeEncoder, "list_vault", return_value=[
            "Aya-child-001_gen1.json", "Aya_gen9.json", "Aya_gen2.json",
        ]), patch.object(luanti_bridge.GenomeEncoder, "load_from_disk") as load:
            luanti_bridge.load_agent()

        self.assertEqual(load.call_args.args[0], str(self.root / "Aya_gen9.json"))


if __name__ == "__main__":
    unittest.main()
