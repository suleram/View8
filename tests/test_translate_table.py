import unittest

from Translate.translate_table import add_jump_blocks, get_typeof_value, operands


class _DummyOp:
    def __init__(self, operator, args=None, offset=0):
        self.operator = operator
        self.args = args or []
        self.offset = offset
        self.jumps = []

    def add_jump_to_table(self, jump_type, start, end):
        self.jumps.append((jump_type, start, end))


class TestTranslateTable(unittest.TestCase):
    def test_bugfix_opcodes(self):
        self.assertEqual(
            operands["DivSmi"](_DummyOp("DivSmi", ["[2]"])),
            "ACCU = (ACCU / 2)",
        )
        self.assertEqual(
            operands["GetSuperConstructor"](_DummyOp("GetSuperConstructor", ["r0"])),
            "r0 = super",
        )
        self.assertEqual(operands["Throw"](_DummyOp("Throw")), "throw ACCU")
        self.assertEqual(operands["ReThrow"](_DummyOp("ReThrow")), "throw ACCU")
        self.assertEqual(operands["TypeOf"](_DummyOp("TypeOf")), "ACCU = typeof ACCU")
        self.assertEqual(operands["LdaTheHole"](_DummyOp("LdaTheHole")), "ACCU = undefined")
        self.assertEqual(
            operands["TestTypeOf"](_DummyOp("TestTypeOf", ["#1"])),
            "ACCU = (typeof ACCU === 'string')",
        )
        self.assertEqual(operands["TestNull"](_DummyOp("TestNull")), "ACCU = (ACCU === null)")
        self.assertEqual(
            operands["TestUndefined"](_DummyOp("TestUndefined")),
            "ACCU = (ACCU === undefined)",
        )

    def test_implemented_todo_opcodes(self):
        self.assertEqual(
            operands["LdaLookupSlotInsideTypeof"](_DummyOp("LdaLookupSlotInsideTypeof", ["[0]"])),
            "ACCU = typeof ConstPool[0]",
        )
        self.assertEqual(
            operands["LdaLookupContextSlotInsideTypeof"](
                _DummyOp("LdaLookupContextSlotInsideTypeof", ["[0]", "[1]", "[2]"])
            ),
            "ACCU = typeof Scope[CURRENT-2][1]",
        )
        self.assertEqual(
            operands["LdaLookupGlobalSlotInsideTypeof"](
                _DummyOp("LdaLookupGlobalSlotInsideTypeof", ["[3]"])
            ),
            "ACCU = typeof ConstPool[3]",
        )
        self.assertEqual(
            operands["LdaModuleVariable"](_DummyOp("LdaModuleVariable", ["[1]"])),
            "ACCU = module_var_[1]",
        )
        self.assertEqual(
            operands["StaModuleVariable"](_DummyOp("StaModuleVariable", ["[1]"])),
            "module_var_[1] = ACCU",
        )
        self.assertEqual(operands["CollectTypeProfile"](_DummyOp("CollectTypeProfile")), "")
        self.assertEqual(operands["IncBlockCounter"](_DummyOp("IncBlockCounter")), "")
        self.assertEqual(operands["Abort"](_DummyOp("Abort")), "throw new Error('Abort')")
        self.assertEqual(
            operands["CallRuntimeForPair"](_DummyOp("CallRuntimeForPair", ["[Fn]", "r0-r1"])),
            "ACCU = Fn(r0, r1)",
        )

    def test_add_jump_blocks_formats(self):
        # Standard V8 "@ offset" annotation
        op1 = _DummyOp("JumpIfFalse", ["[12] (0x123 @ 32)"], offset=20)
        add_jump_blocks(op1, "If")
        self.assertEqual(op1.jumps, [("If", 20, 32)])

        # Relative "[delta]" fallback without "@ offset"
        op2 = _DummyOp("JumpIfFalse", ["[13]"], offset=4)
        add_jump_blocks(op2, "If")
        self.assertEqual(op2.jumps, [("If", 4, 17)])

        # Backward loop jump
        op3 = _DummyOp("JumpLoop", ["[-10]"], offset=30)
        add_jump_blocks(op3, "JumpLoop")
        self.assertEqual(op3.jumps, [("Loop", 20, 30)])

    def test_typeof_values(self):
        self.assertEqual(get_typeof_value("#0"), "number")
        self.assertEqual(get_typeof_value("#1"), "string")
        self.assertEqual(get_typeof_value("#7"), "object")


if __name__ == "__main__":
    unittest.main()
