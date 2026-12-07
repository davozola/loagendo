"""7-12-2026: dos niveles de un mismo curso no se fusionan aunque la IA diga «mismo»."""
import unittest

from src.ai_assist import level_variants


class NivelesTest(unittest.TestCase):
    def test_niveles(self):
        self.assertTrue(level_variants("Taller 'Costura amb màquina de cosir (Iniciació intermedi)'", "Taller 'Costura amb màquina de cosir (Intermedi)'"))
        self.assertTrue(level_variants('Anglès B1', 'Anglès B2'))
        self.assertTrue(level_variants('Ioga (bàsic)', 'Ioga (avançat)'))

    def test_mismo_acto(self):
        self.assertFalse(level_variants('Busco pis!', 'Busco Pis!'))
        self.assertFalse(level_variants('Exposició "Llum Led"', 'LLUM LED'))
        self.assertFalse(level_variants('Ioga (bàsic)', 'Ioga bàsic'))
        self.assertFalse(level_variants('Taller de costura', 'Concert de Nadal'))


if __name__ == '__main__':
    unittest.main()
