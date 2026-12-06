import unittest

from Translate.translate_table import add_jump_blocks, get_typeof_value, operands


class _DummyOp:
    def __init__(self, operator, args=None, offset=0, v8_opcode=""):
        self.operator = operator
        self.args = args or []
        self.offset = offset
        self.v8_opcode = v8_opcode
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

    def test_v8_13_for_in_construct_arguments_and_super(self):
        # ForIn* + ToObject
        self.assertEqual(operands["ToObject"](_DummyOp("ToObject", ["r4"])), "r4 = Object(ACCU)")
        self.assertEqual(operands["ForInEnumerate"](_DummyOp("ForInEnumerate", ["r4"])), "ACCU = _forInKeys(r4)")
        self.assertEqual(
            operands["ForInPrepare"](_DummyOp("ForInPrepare", ["r5-r7", "[0]"])),
            "[r5, r6, r7] = _forInPrepare(ACCU)",
        )
        self.assertEqual(
            operands["ForInNext"](_DummyOp("ForInNext", ["r4", "r8", "r5-r6", "[0]"])),
            "ACCU = r5[r8]",
        )
        self.assertEqual(operands["ForInStep"](_DummyOp("ForInStep", ["r8"])), "r8 = (r8 + 1)")
        self.assertEqual(
            operands["JumpIfForInDone"](_DummyOp("JumpIfForInDone", ["[12]", "r8", "r7 (0x10 @ 20)"], offset=8)),
            "if (r8 >= r7)",
        )

        # 0-arg Construct (r0-r0 with arg_count byte 00) vs 1-arg Construct
        self.assertEqual(
            operands["Construct"](_DummyOp("Construct", ["r1", "r0-r0", "[0]"], v8_opcode="68 f8 f9 00 00")),
            "ACCU = new r1()",
        )
        self.assertEqual(
            operands["Construct"](_DummyOp("Construct", ["r1", "r0-r0", "[0]"], v8_opcode="68 f8 f9 01 00")),
            "ACCU = new r1(r0)",
        )

        # arguments, CallAnyReceiver, GetNamedPropertyFromSuper, comparison parens
        self.assertEqual(operands["CreateMappedArguments"](_DummyOp("CreateMappedArguments")), "ACCU = arguments")
        self.assertEqual(operands["CreateUnmappedArguments"](_DummyOp("CreateUnmappedArguments")), "ACCU = arguments")
        self.assertEqual(
            operands["CallAnyReceiver"](_DummyOp("CallAnyReceiver", ["r1", "r2-r3", "[0]"])),
            "ACCU = r1.call(r2, r3)",
        )
        self.assertEqual(
            operands["GetNamedPropertyFromSuper"](_DummyOp("GetNamedPropertyFromSuper", ["r0", "[2]", "[0]"])),
            "ACCU = _getSuperProp(ACCU, ConstPoolLiteral[2])",
        )
        self.assertEqual(
            operands["TestGreaterThan"](_DummyOp("TestGreaterThan", ["a0", "[0]"])),
            "ACCU = (a0 > ACCU)",
        )


if __name__ == "__main__":
    unittest.main()
