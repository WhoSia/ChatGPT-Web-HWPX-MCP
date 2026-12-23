import unittest

from hwpx_mcp.equations.latex_to_eqedit import latex_to_eqedit


class LatexExtensionTest(unittest.TestCase):
    def test_spacing_commands(self):
        self.assertEqual(latex_to_eqedit(r"a\,b\;c\quad d"), "a ` b ~ c ~~ d")
        self.assertEqual(latex_to_eqedit(r"\int f\,dx"), "int f ` dx")

    def test_box_is_padded(self):
        self.assertEqual(latex_to_eqedit(r"\boxed{x=1}"), "box {` x = 1 `}")

    def test_bold_and_operator_names(self):
        self.assertEqual(latex_to_eqedit(r"\mathbf{B}"), "bold {B}")
        self.assertEqual(latex_to_eqedit(r"\operatorname{Re} z"), '"Re" z')

    def test_unknown_commands_still_refused(self):
        with self.assertRaises(ValueError):
            latex_to_eqedit(r"\widehat{x}")


if __name__ == "__main__":
    unittest.main()
