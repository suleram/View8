from Translate.translate import translate_bytecode
from Translate.jump_blocks import CodeLine
from Simplify.simplify import simplify_translated_bytecode

import re
import pickle
from typing import Dict, List, Optional, Union

###

class GlobalVars:
    _STRING_RE = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)"')
    _FUNC_RE = re.compile(r'\b(func_([A-Za-z0-9_$]+)_0x[0-9a-fA-F]+)\b')

    def __init__(self):
        self.strings_set = None
        self.funcs_map = None

    def parse(self, value) -> bool:
        is_parsed = False

        strings = set(self._STRING_RE.findall(value))
        funcs = list(self._FUNC_RE.finditer(value))

        if strings:
            is_parsed = True
            self.strings_set = (self.strings_set or set())
            self.strings_set.update(strings)

        if funcs:
            is_parsed = True
            self.funcs_map = (self.funcs_map or {})

            for match in funcs:
                full_name = match.group(1)
                short_name = match.group(2)
                self.funcs_map[short_name] = full_name

        return is_parsed
     
    def is_filled(self) -> bool:
        if self.strings_set or self.funcs_map:
            return True
        return False

    def has_value(self, value) -> bool:
        if self.strings_set is not None:
            val = value.strip('"')
            if (value in self.strings_set or val in self.strings_set):
                return True
        if self.funcs_map is not None:
            if value in self.funcs_map.keys():
                return True
        return False
    
    def resolve_global_name(self, value) -> Optional[str]:

        def _is_string(value):
            if value.startswith('"') and value.endswith('"'):
                return True
            return False

        if not self.is_filled():
            return None

        if not _is_string(value):
            return None

        val = value.strip('"')
        if self.strings_set is not None:
            if (value in self.strings_set or val in self.strings_set):
                return "global_" + val

        if self.funcs_map is not None:
            if val in self.funcs_map:
                return self.funcs_map[val]

        return None    

###

class SharedFunctionInfo:
    def __init__(self):
        self.name = None
        self.declarer = None
        self.function_header = None
        self.argument_count = None
        self.register_count = None
        self.code = None
        self.const_pool = None
        self.exception_table = None
        self.visible = True
        self.metadata = None

    def is_fully_parsed(self):
        return all(
            value is not None for value in [
                self.argument_count, self.register_count,
                self.const_pool, self.exception_table, self.code
            ]
        )

    def create_function_header(self):
        return f"function {self.name}({', '.join([f'a{i}' for i in range(int(self.argument_count) - 1)])})"

    def translate_bytecode(self):
        result = translate_bytecode(self.name, self.code, self.exception_table)

        if not isinstance(self.metadata, dict):
            self.metadata = {}

        available = bool(result and result.get("available"))
        self.metadata["jump_target_metadata_available"] = available

        self.metadata.pop("jump_target_metadata_error", None)
        if not available:
            error = result.get("error") if isinstance(result, dict) else None
            if error:
                self.metadata["jump_target_metadata_error"] = error

    def simplify_bytecode(self):
        simplify_translated_bytecode(self, self.code)

    def fill_global_variables(self, global_vars: GlobalVars):
        """
        If the Global Vars were defined anywhere in this function, fill them in and store in the global structure.
        """

        patternDef = re.compile(r'ConstPoolLiteral\[(\d+)\]')

        for obj in self.code:
            line = obj.decompiled
            if "DeclareGlobals(" not in line:
                continue
            match = re.search(patternDef, line.strip())
            if not match:
                continue
            index = int(match.group(1))
            # Ensure const_pool exists and index is within valid bounds; otherwise skip
            if self.const_pool is None or not (0 <= index < len(self.const_pool)):
                continue
            if global_vars.parse(self.const_pool[index]):
                return True
        return False

    def replace_const_pool(self, global_vars: GlobalVars):

        def _replacement(match):
            index = int(match.group(2))
            # Ensure const_pool exists and index is within valid bounds; otherwise leave unchanged
            if self.const_pool is None or not (0 <= index < len(self.const_pool)):
                return match.group(0)  # Leave unchanged

            value = self.const_pool[index]
            if match.group(1) == "ConstPool":  # Not ConstPoolLiteral

                global_symbol = global_vars.resolve_global_name(value)
                if global_symbol:
                    return global_symbol

                return value.strip('"')
            return value
    
        # Regular expression to match patterns A[NUMBER] or B[NUMBER]
        pattern = r'(ConstPoolLiteral|ConstPool)\[(\d+)\]'

        #replacements = {f"ConstPool[{idx}]": var.strip('"') for idx, var in enumerate(self.const_pool)}
        #replacements.update({f"ConstPoolLiteral[{idx}]": var for idx, var in enumerate(self.const_pool)})
        
        for line in self.code:
            if "ConstPool" not in line.decompiled:
                continue
            line.decompiled = re.sub(pattern, _replacement, line.decompiled)

    def clean_decompiled_code(self):
        prop_re = re.compile(r'(\b[a-zA-Z_$][a-zA-Z0-9_$]*)\["([a-zA-Z_$][a-zA-Z0-9_$]*)"\]')
        call_re = re.compile(r"^[a-zA-Z_$][\w$.\[\]]*\(.*\)$")
        visible_lines = [line for line in self.code if line.visible and line.decompiled]
        for idx, line in enumerate(visible_lines):
            text = line.decompiled
            # Replace obj["prop"] with obj.prop (only on valid JS identifiers, not numbers)
            text = prop_re.sub(r'\1.\2', text)
            # Remove redundant ACCU = call(...) only when it is a standalone call
            # statement and the next visible line does not consume ACCU.
            stripped = text.strip()
            if stripped.startswith("ACCU = "):
                call_expr = stripped[7:]
                next_uses_accu = (
                    idx + 1 < len(visible_lines)
                    and "ACCU" in (visible_lines[idx + 1].decompiled or "")
                )
                if call_re.match(call_expr) and not next_uses_accu:
                    indent = text[:len(text) - len(text.lstrip())]
                    text = indent + call_expr
            line.decompiled = text

    def decompile(self, global_vars: GlobalVars):
        self.translate_bytecode()
        self.simplify_bytecode()
        self.fill_global_variables(global_vars)
        self.replace_const_pool(global_vars)
        self.clean_decompiled_code()

    def export(self, export_v8code=False, export_translated=False, export_decompiled=True):
        export_func = self.create_function_header() + '\n'
        for line in self.code:
            if (not line.visible or not line.decompiled) and not export_v8code and not export_translated:
                continue

            export_line = ""
            if export_v8code:
                export_line += f'{line.line_num:<6}'
                export_line += f'{line.v8_instruction:<50}'
            if export_translated:
                export_line += f'{line.translated:<60}'
            if export_decompiled:
                export_line += f'{line.decompiled}' * line.visible
            if export_line:
                export_func += export_line + '\n'
        return export_func

####

FunctionsBlob = Union[Dict[str, "SharedFunctionInfo"], List["SharedFunctionInfo"]]

# Helper function for serializing multiple functions

def save_functions_to_file(functions: FunctionsBlob, filename: str):
    """Save decompiled output to a pickle file.

    SECURITY NOTE:
      Pickle is unsafe for untrusted input. Only load serialized files that you
      generated yourself.
    """
    with open(filename, "wb") as f:
        pickle.dump(functions, f, protocol=pickle.HIGHEST_PROTOCOL)


def load_functions_from_file(filename: str) -> FunctionsBlob:
    """Load decompiled output from a pickle file.

    SECURITY NOTE:
      Unpickling can execute arbitrary code. Do not load files from untrusted
      sources.
    """
    with open(filename, "rb") as f:
        return pickle.load(f)
