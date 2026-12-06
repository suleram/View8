import unittest

from Parser import sfi_file_parser as p
from Parser.shared_function_info import CodeLine, SharedFunctionInfo
from view8 import decompile_dump


SAMPLE_DUMP = """
[SharedFunctionInfo] in OldSpace: 0x3f6b9aaafa49 <SharedFunctionInfo greet>
 - name: <String[5]: #greet>
Parameter count 2
Register count 3
Constant pool (size = 3)
0x1a8e8c680299: [FixedArray] in OldSpace
 - length: 3
           0: 0x3f6b9aaafaa1 <String[7]: #console>
           1: 0x3f6b9aaafa19 <String[3]: #log>
           2: 0x3f6b9aaafad1 <String[14]: #hello <world>>
Handler Table (size = 0)
Bytecode (size = 24)
@    0 : 23 00 00             LdaGlobal [0], [0]
@    3 : cd                   Star1
@    4 : 33 f8 01 02          GetNamedProperty r1, [1], [2]
@    8 : ce                   Star0
@   12 : 13 02                LdaConstant [2]
@   14 : cc                   Star2
@   15 : 65 f9 f8 f7 04       CallProperty1 r0, r1, r2, [4]
@   20 : 0e                   LdaUndefined
@   21 : b3                   Return
"""


class TestParserAndLibraryAPI(unittest.TestCase):
    def test_decompile_dump_and_repeated_calls(self):
        out1 = decompile_dump(SAMPLE_DUMP)
        out2 = decompile_dump(SAMPLE_DUMP)
        self.assertEqual(out1, out2)
        self.assertIn('console.log("hello <world>")', out1)
        self.assertIn("function func_greet_0x3f6b9aaafa49(a0)", out1)

    def test_empty_dump_does_not_crash(self):
        self.assertEqual(decompile_dump(""), "")

    def test_v8_13_object_boilerplate(self):
        def gen(items):
            for line in items:
                yield line
                if p.repeat_last_line:
                    p.set_repeat_line_flag(False)
                    yield line
            while True:
                yield None

        lines = gen([
            "Start ObjectBoilerplateDescription",
            "- capacity: 4",
            "- flags: 0",
            "- elements:",
            "0: 0x1234 <String[1]: #a>",
            "1: 0x5678 <uninitialized_value>",
            "2: 0x1234 <String[1]: #b>",
            "3: 0x5678 <the_hole_value>",
            "End ObjectBoilerplateDescription",
        ])
        self.assertEqual(p.parse_object(lines, "test"), '{"a": null, "b": null}')

    def test_clean_pool_value_edge_cases(self):
        self.assertEqual(
            p.clean_pool_value("<String[14]: #hello <world>>"),
            '"hello <world>"',
        )
        self.assertEqual(p.clean_pool_value("<Odd Oddball: undefined>"), "undefined")
        self.assertEqual(p.clean_pool_value("<Odd Oddball: true>"), "true")
        self.assertEqual(p.clean_pool_value("<Odd Oddball: false>"), "false")
        self.assertEqual(p.clean_pool_value("<Odd Oddball: null>"), "null")
        self.assertEqual(p.clean_pool_value("<BigInt ...6346243789798364141>"), "6346243789798364141n")
        self.assertEqual(p.clean_pool_value("<String[27132]: u#hello"), '"hello"')

    def test_multi_sfi_flat_start_blocks_and_address_prefixed_names(self):
        flat_dump = """
Start SharedFunctionInfo
0x1001: [SharedFunctionInfo] in OldSpace
 - name: 0x2001 <String[5]: #first>
Parameter count 1
Register count 0
Constant pool (size = 0)
Handler Table (size = 0)
@    0 : 0e                   LdaUndefined
@    1 : b3                   Return
End SharedFunctionInfo
Start SharedFunctionInfo
0x1002: [SharedFunctionInfo] in OldSpace
 - inferred name: 0x2002 <String[6]: #second>
Parameter count 1
Register count 0
Constant pool (size = 0)
Handler Table (size = 0)
@    0 : 0e                   LdaUndefined
@    1 : b3                   Return
End SharedFunctionInfo
"""
        funcs = p.parse_text(flat_dump)
        self.assertIn("func_first_0x1001", funcs)
        self.assertIn("func_second_0x1002", funcs)

    def test_clean_decompiled_code_preserves_live_accu_and_numbers(self):
        sfi = SharedFunctionInfo()
        l1 = CodeLine("00", 0, "noop")
        l1.decompiled = '123["toString"]()'
        l2 = CodeLine("00", 1, "noop")
        l2.decompiled = "ACCU = (a + b)"
        l3 = CodeLine("00", 2, "noop")
        l3.decompiled = "ACCU = check(x)"
        l4 = CodeLine("00", 3, "noop")
        l4.decompiled = "if (ACCU)"
        l5 = CodeLine("00", 4, "noop")
        l5.decompiled = 'ACCU = console["log"](x)'
        l6 = CodeLine("00", 5, "noop")
        l6.decompiled = "return undefined"
        sfi.code = [l1, l2, l3, l4, l5, l6]
        sfi.clean_decompiled_code()

        self.assertEqual(l1.decompiled, '123["toString"]()')
        self.assertEqual(l2.decompiled, "ACCU = (a + b)")
        self.assertEqual(l3.decompiled, "ACCU = check(x)")
        self.assertEqual(l5.decompiled, "console.log(x)")


if __name__ == "__main__":
    unittest.main()
