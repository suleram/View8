import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from Parser.shared_function_info import SharedFunctionInfo
from Translate.jump_blocks import CodeLine


def _decompile_lines(bytecode_lines, const_pool=None, exception_table=None):
    sfi = SharedFunctionInfo()
    sfi.name = "test_fn"
    sfi.argument_count = 2
    sfi.register_count = 16
    sfi.code = [
        CodeLine(opcode=op, line=off, inst=inst)
        for off, op, inst in bytecode_lines
    ]
    sfi.const_pool = const_pool or []
    sfi.exception_table = exception_table or {}
    sfi.translate_bytecode()
    sfi.simplify_bytecode()
    return "\n".join(line.decompiled for line in sfi.code if line.visible)


class TestControlFlowFixes(unittest.TestCase):
    def test_empty_object_literal_not_treated_as_block_brace(self):
        """close_section() must not treat `ACCU = {}` as a block opening brace."""
        code = [
            (0, "0b 03", "Ldar a0"),
            (2, "9c 04", "JumpIfToBooleanTrue [4] (0x106 @ 6)"),
            (4, "7d", "CreateEmptyObjectLiteral"),
            (5, "19 03", "Star a0"),
            (6, "0b 03", "Ldar a0"),
            (8, "b3", "Return"),
        ]
        out = _decompile_lines(code)
        self.assertIn("if (!a0)", out)
        # `a0 = {}` must stay inside the `if (!a0)` block, not outside it
        if_idx = out.index("if (!a0)")
        brace_close = out.index("\n\t}", if_idx)
        self.assertIn("a0 = {}", out[if_idx:brace_close])

    def test_nested_loop_exit_emits_break_not_continue(self):
        """An inner loop exit jumping to the outer loop's JumpLoop must emit `break`."""
        code = [
            # outer loop at offset 0..22
            (0, "0b 03", "Ldar a0"),
            (2, "9d 16", "JumpIfToBooleanFalse [22] (0x118 @ 24)"),
            (4, "0c", "LdaZero"),
            (5, "ce", "Star0"),
            # inner loop at offset 6..19
            (6, "0d 03", "LdaSmi [3]"),
            (8, "6f f9 00", "TestLessThan r0, [0]"),
            # exits inner loop straight to outer loop's JumpLoop at offset 22
            (11, "9d 0b", "JumpIfToBooleanFalse [11] (0x116 @ 22)"),
            (13, "0b f9", "Ldar r0"),
            (15, "46 01 00", "AddSmi [1], [0]"),
            (18, "ce", "Star0"),
            (19, "92 0d 00 00", "JumpLoop [13], [0], [0] (0x106 @ 6)"),
            (22, "92 16 00 00", "JumpLoop [22], [0], [0] (0x100 @ 0)"),
            (24, "0b f9", "Ldar r0"),
            (26, "b3", "Return"),
        ]
        out = _decompile_lines(code)
        self.assertNotIn("continue", out)
        self.assertGreaterEqual(out.count("break"), 2)

    def test_loop_if_does_not_skip_increment_with_continue(self):
        """A branch targeting the loop increment before JumpLoop must stay an `if` block."""
        code = [
            (0, "0c", "LdaZero"),
            (1, "ce", "Star0"),
            (2, "0d 05", "LdaSmi [5]"),
            (4, "6f f9 00", "TestLessThan r0, [0]"),
            (7, "9d 10", "JumpIfToBooleanFalse [16] (0x117 @ 23)"),
            (9, "0b 03", "Ldar a0"),
            (11, "9d 06", "JumpIfToBooleanFalse [6] (0x111 @ 17)"),
            (13, "0d 01", "LdaSmi [1]"),
            (15, "cd", "Star1"),
            (17, "0b f9", "Ldar r0"),
            (19, "46 01 00", "AddSmi [1], [0]"),
            (21, "ce", "Star0"),
            (22, "92 14 00 00", "JumpLoop [20], [0], [0] (0x102 @ 2)"),
            (23, "0b f9", "Ldar r0"),
            (25, "b3", "Return"),
        ]
        out = _decompile_lines(code)
        self.assertNotIn("continue", out)
        self.assertIn("if (a0)", out)


if __name__ == "__main__":
    unittest.main()
