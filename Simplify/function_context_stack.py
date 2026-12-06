import re


_JS_RESERVED = {
    "this", "super", "arguments", "new", "default", "class", "function",
    "return", "var", "let", "const", "if", "else", "for", "while", "do",
    "switch", "case", "break", "continue", "try", "catch", "finally",
    "throw", "in", "of", "typeof", "void", "delete", "instanceof",
    "true", "false", "null", "undefined", "await", "yield", "import", "export",
}


class ContextStack:
    def __init__(self):
        self.last_context_id = 0
        self.context_stack = {}
        self.function_name_context = {}
        self.context_var_names = {}

    def reset(self):
        self.last_context_id = 0
        self.context_stack = {}
        self.function_name_context = {}
        self.context_var_names = {}

    def set_context_var_names(self, context_id: int, names: list):
        """Record ScopeInfo context-local names (slot 2 + i -> name) for context_id."""
        slot_map = self.context_var_names.setdefault(context_id, {})
        for i, var_name in enumerate(names):
            if var_name:
                safe_name = f"_{var_name}" if var_name in _JS_RESERVED else var_name
                slot_map[2 + i] = safe_name

    def apply_context_var_names(self, all_functions: dict) -> int:
        """Replace ``Scope[ctx][slot]`` with recovered ScopeInfo variable names."""
        if not self.context_var_names:
            return 0
        pattern = re.compile(r"Scope\[(\d+)\]\[(\d+)\]")
        count = 0

        def _repl(match):
            nonlocal count
            ctx_id = int(match.group(1))
            slot_idx = int(match.group(2))
            name = self.context_var_names.get(ctx_id, {}).get(slot_idx)
            if name:
                count += 1
                return name
            return match.group(0)

        for sfi in all_functions.values():
            if not sfi.code:
                continue
            for line in sfi.code:
                if line.decompiled and "Scope[" in line.decompiled:
                    line.decompiled = pattern.sub(_repl, line.decompiled)
        return count

    def add_new_context(self, current):
        self.last_context_id += 1
        self.context_stack[self.last_context_id] = current
        return self.last_context_id

    def get_context(self, current, steps):
        context = current
        for i in range(steps):
            context = self.context_stack.get(context, 0)
        return context

    def add_function_context(self, fn, current):
        self.function_name_context[fn] = current

    def get_func_context(self, name, declarer):
        if name in self.function_name_context:
            return self.function_name_context.get(name)

        if not self.function_name_context:
            self.function_name_context[name] = 0
            return 0

        # Check by address / suffix matching
        name_clean = name.lower().removeprefix("0x")
        for k, v in self.function_name_context.items():
            if k and (k == name or k.endswith(name_clean) or name.endswith(k.lower().removeprefix("0x"))):
                return v

        if declarer and declarer in self.function_name_context:
            self.add_function_context(name, self.function_name_context.get(declarer))
            return self.function_name_context.get(declarer)

        # Non-fatal default to 0
        self.function_name_context[name] = 0
        return 0


function_context_stack = ContextStack()