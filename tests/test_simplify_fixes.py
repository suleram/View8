import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from Parser.shared_function_info import SharedFunctionInfo
from Simplify.global_scope_replace import replace_global_scope
from Translate.jump_blocks import CodeLine


def _decompile_lines(bytecode_lines, const_pool=None):
    sfi = SharedFunctionInfo()
    sfi.name = "test_fn"
    sfi.argument_count = 2
    sfi.register_count = 16
    sfi.code = [
        CodeLine(opcode=op, line=off, inst=inst)
        for off, op, inst in bytecode_lines
    ]
    sfi.const_pool = const_pool or []
    sfi.exception_table = {}
    sfi.translate_bytecode()
    sfi.simplify_bytecode()
    return "\n".join(line.decompiled for line in sfi.code if line.visible)


class TestSimplifyFixes(unittest.TestCase):
    def test_global_scope_replace_counts_multi_token_rhs(self):
        """Mutable Scope[N][M] updated with multi-token RHS must not be inlined as a constant."""
        sfi = SharedFunctionInfo()
        sfi.name = "counter"
        sfi.code = [
            CodeLine(decompiled="Scope[1][4] = 0"),
            CodeLine(decompiled="Scope[1][4] = (Scope[1][4] + 1)"),
            CodeLine(decompiled="return Scope[1][4]"),
        ]
        replace_global_scope({"counter": sfi}, 0)
        self.assertEqual(sfi.code[1].decompiled, "Scope[1][4] = (Scope[1][4] + 1)")
        self.assertEqual(sfi.code[2].decompiled, "return Scope[1][4]")

    def test_property_mutation_invalidates_same_receiver_only(self):
        """Writing obj[k] = undefined invalidates cached reads on obj, not on unrelated receivers."""
        code = [
            # r0 = a0[a1]; a0[a1] = undefined; return r0
            (0, "0b 04", "Ldar a1"),
            (2, "2f 03 00", "GetKeyedProperty a0, [0]"),
            (5, "ce", "Star0"),
            (6, "0e", "LdaUndefined"),
            (7, "3c 03 04 00", "SetKeyedProperty a0, a1, [0]"),
            (11, "0b f9", "Ldar r0"),
            (13, "b3", "Return"),
        ]
        out = _decompile_lines(code)
        self.assertIn("r0 = a0[a1]", out)
        self.assertIn("return r0", out)

    def test_unrelated_receiver_method_not_detached_by_array_write(self):
        """Writing to r4[r0] must not invalidate cached method lookup r2 = r3[prop]."""
        code = [
            (0, "2d f6 00 00", "GetNamedProperty r3, [0], [0]"),
            (4, "cc", "Star2"),
            (5, "7c", "CreateEmptyArrayLiteral"),
            (6, "ca", "Star4"),
            (7, "0d 01", "LdaSmi [1]"),
            (9, "3c f5 f9 00", "SetKeyedProperty r4, r0, [0]"),
            (13, "62 f7 f6 f5 00", "CallProperty1 r2, r3, r4, [0]"),
            (18, "b3", "Return"),
        ]
        out = _decompile_lines(code, const_pool=['"concat"'])
        self.assertIn("r3[ConstPoolLiteral[0]](r4)", out)

    def test_reassigned_parameter_not_hidden(self):
        """Reassigning parameter a0 must stay visible rather than being treated as a constant."""
        code = [
            (0, "0b 04", "Ldar a1"),
            (2, "19 03", "Star a0"),
            (4, "0b 03", "Ldar a0"),
            (6, "b3", "Return"),
        ]
        out = _decompile_lines(code)
        self.assertIn("a0 = a1", out)


if __name__ == "__main__":
    unittest.main()
