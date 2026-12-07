import json
import os
import re
from typing import Dict, List, Optional

from Parser.shared_function_info import SharedFunctionInfo, CodeLine

all_functions: Dict[str, SharedFunctionInfo] = {}
repeat_last_line = False


def clean_pool_value(raw_str: str) -> str:
    """Normalize V8 constant-pool string and oddball representations into JS literals."""
    if not isinstance(raw_str, str):
        return str(raw_str)
    raw_str = raw_str.strip()
    if not raw_str:
        return raw_str
    m = re.match(r"^<BigInt\s+(-?)(?:\.\.\.)?(\d+)>$", raw_str)
    if m:
        return f"{m.group(1)}{m.group(2)}n"
    m = re.match(r"^<String\[\d+\]:\s*[uc]?#(.*)>$", raw_str, re.DOTALL)
    if m:
        return json.dumps(m.group(1))
    m = re.match(r'^<String\[\d+\]:\s*[uc]?"(.*)"\s*>$', raw_str, re.DOTALL)
    if m:
        inner = m.group(1)
        try:
            return json.dumps(json.loads(f'"{inner}"'))
        except ValueError:
            return json.dumps(inner)
    m = re.match(r'^<String\[\d+\]:\s*[uc]?[#"]?(.*)', raw_str, re.DOTALL)
    if m:
        inner = m.group(1)
        if inner.endswith(">"):
            inner = inner[:-1]
        return json.dumps(inner)
    if "undefined_value" in raw_str or "<Oddball: undefined>" in raw_str or "<Odd Oddball: undefined>" in raw_str:
        return "undefined"
    if "true_value" in raw_str or "<Oddball: true>" in raw_str or "<Odd Oddball: true>" in raw_str:
        return "true"
    if "false_value" in raw_str or "<Oddball: false>" in raw_str or "<Odd Oddball: false>" in raw_str:
        return "false"
    if "null_value" in raw_str or "<Oddball: null>" in raw_str or "<Odd Oddball: null>" in raw_str:
        return "null"
    if "the_hole_value" in raw_str or "uninitialized_value" in raw_str or raw_str.startswith("<Odd Oddball"):
        return "null"
    m = re.match(r"^<HeapNumber\s+([^>]+)>$", raw_str)
    if m:
        return m.group(1)
    return raw_str


def set_repeat_line_flag(flag: bool):
    global repeat_last_line
    repeat_last_line = flag


def get_next_line(source: str):
    if not source or "\n" in source or (not os.path.isfile(source) and ("[" in source or "@" in source or ":" in source)):
        for line in source.splitlines():
            line = line.strip()
            if not line:
                continue
            yield line
            if repeat_last_line:
                set_repeat_line_flag(False)
                yield line
        while True:
            yield None

    with open(source, encoding='utf-8', errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield line
            if repeat_last_line:
                set_repeat_line_flag(False)
                yield line
    while True:
        yield None


def parse_array(lines, func_name: str) -> str:
    line = next(lines)
    if "Start " not in line:
        raise Exception(f"Error got line \"{line}\" not Start Array")
    const_list = parse_const_array(lines, func_name)
    array_literal = "[" + ", ".join(const_list) + "]"
    while True:
        line = next(lines)
        if line is None or "End " in line:
            break
    line = next(lines)
    if line != ">" and line is not None:
        set_repeat_line_flag(True)
    return array_literal


def parse_object(lines, func_name: str) -> str:
    line = next(lines)
    if "Start " not in line:
        raise Exception(f"Error got line \"{line}\" not Start Object")
    # V8 <= 10 prints ObjectBoilerplateDescription as a FixedArray-like
    # object with `- length:` and stores flags in slot 0.
    # V8 13 prints metadata separately (`- capacity:`, `- flags:`,
    # `- elements:`), so the element list contains only key/value pairs.
    is_modern = False
    size = 0
    while True:
        line = next(lines)
        if line is None:
            return "{}"
        if "- capacity:" in line or "capacity:" in line:
            m = re.search(r"capacity:\s*(\d+)", line)
            size = int(m.group(1)) if m else 0
            is_modern = True
            break
        if "- length:" in line or "length:" in line:
            m = re.search(r"length:\s*(\d+)", line)
            size = int(m.group(1)) if m else 0
            break

    if is_modern:
        while True:
            line = next(lines)
            if line is None:
                return "{}"
            if line == "- elements:":
                break

    if not size:
        const_list = []
    else:
        while True:
            line = next(lines)
            if line is None:
                return "{}"
            if line.startswith("0") or re.match(r"^\d+:", line):
                break
        set_repeat_line_flag(True)

        value = ""
        next_idx = 0
        const_list = []
        for idx in range(size):
            if next_idx != idx:
                const_list.append(value)
                continue
            next_idx, value = parse_const_line(lines, func_name)
            const_list.append(value)

    # Old layout: slot 0 is the flags Smi. New layout prints flags separately.
    if not is_modern:
        const_list = const_list[1:] if len(const_list) > 1 else []

    const_iter = iter(const_list)
    object_literal = "{" + ", ".join(
        [f"{key}: {value}" for key, value in zip(const_iter, const_iter)]
    ) + "}"

    while True:
        line = next(lines)
        if line is None or "End " in line:
            break
    return object_literal


def parse_bytecode_line(line: str) -> CodeLine:
    match = re.search(r"^[^@]*@\s*(\d+)\s*:\s*([0-9a-fA-F]{2}(?:\s+[0-9a-fA-F]{2})*)\s+([A-Za-z]\S*.*)$", line)
    if match:
        offset, opcode, inst = match.groups()
        return CodeLine(opcode=opcode.strip(), line=int(offset), inst=inst.strip())
    # Try simpler fallback match
    match_fallback = re.search(r"@\s*(\d+)\s*:\s*(.+)$", line)
    if match_fallback:
        offset, rest = match_fallback.groups()
        parts = rest.strip().split(None, 1)
        opcode = parts[0] if parts else ""
        inst = parts[1] if len(parts) > 1 else opcode
        return CodeLine(opcode=opcode, line=int(offset), inst=inst)
    raise ValueError(f"Invalid bytecode line format: {line}")


def parse_bytecode(line: str, lines) -> List[CodeLine]:
    code_list = []
    while line and "@" in line:
        code_list.append(parse_bytecode_line(line))
        line = next(lines)
    set_repeat_line_flag(True)
    return code_list


def parse_const_line(lines, func_name: str):
    var_line = next(lines)
    match = re.search(r"^(\d+(?:\-\d+)?):\s*(0x[0-9a-fA-F]+\s*)?(.+)", var_line)
    if not match:
        raise ValueError(f"Invalid constant line format: {var_line}")

    idx_range, address, value = match.groups()
    var_idx = int(idx_range.split('-')[-1]) + 1
    value = value.strip()

    if not address:
        return var_idx, clean_pool_value(value)
    if value.startswith("<BigInt"):
        bm = re.match(r"^<BigInt\s+(-?)(?:\.\.\.)?(\d+)>$", value)
        if bm:
            return var_idx, f"{bm.group(1)}{bm.group(2)}n"
    if value.startswith("<String"):
        return var_idx, clean_pool_value(value)
    if value.startswith("<SharedFunctionInfo"):
        sfi_match = re.search(r"<SharedFunctionInfo\s*([^>]*)>", value)
        sfi_name = sfi_match.group(1).strip() if sfi_match else ""
        addr = address.strip() if address else ""
        func_ref = f"func_{sfi_name}_{addr}" if addr else (f"func_{sfi_name}" if sfi_name else "func_unknown")
        next_line = next(lines)
        if next_line is not None:
            set_repeat_line_flag(True)
            if next_line.startswith("Start SharedFunctionInfo") or (next_line.startswith("0x") and "[SharedFunctionInfo]" in next_line):
                return var_idx, parse_shared_function_info(lines, sfi_name, func_name)
        return var_idx, func_ref
    if value.startswith("<ArrayBoilerplateDescription") or value.startswith("<FixedArray"):
        next_line = next(lines)
        if next_line is not None:
            set_repeat_line_flag(True)
            if "Start " in next_line:
                return var_idx, parse_array(lines, func_name)
        return var_idx, "[]"
    if value.startswith("<ObjectBoilerplateDescription"):
        next_line = next(lines)
        if next_line is not None:
            set_repeat_line_flag(True)
            if "Start " in next_line:
                return var_idx, parse_object(lines, func_name)
        return var_idx, "{}"
    if value.startswith("<Odd Oddball") or value.startswith("<Oddball:"):
        return var_idx, clean_pool_value(value)
    # V8 13 prints internal Oddball sentinels directly instead of as
    # `<Odd Oddball: ...>`. Object boilerplate descriptions use
    # `<uninitialized_value>` as a placeholder for properties whose values are
    # filled by subsequent bytecodes. Keep View8's historical representation
    # of these internal sentinel values as `null` for JSON compatibility.
    if value in {"<uninitialized_value>", "<the_hole_value>"}:
        return var_idx, "null"
    if "<root:" in value or "<ro-heap" in value:
        return var_idx, clean_pool_value(value)
    return var_idx, clean_pool_value(value.rstrip('>').split(" ", 1)[-1])


def parse_const_array(lines, func_name: str) -> List[str]:
    while True:
        line = next(lines)
        if line is None:
            return []
        if "- length:" in line or "length:" in line:
            break
    m = re.search(r"length:\s*(\d+)", line)
    size = int(m.group(1)) if m else 0
    if not size:
        return []

    while True:
        line = next(lines)
        if line is None:
            return []
        if line.startswith("0") or re.match(r"^\d+:", line):
            break
    set_repeat_line_flag(True)

    value = ""
    next_idx = 0
    const_list = []

    for idx in range(size):
        if next_idx != idx:
            const_list.append(value)
            continue
        next_idx, value = parse_const_line(lines, func_name)
        const_list.append(value)

    return const_list


def parse_const_pool(line: str, lines, func_name: str) -> List[str]:
    if "size = 0" in line:
        return []
    return parse_const_array(lines, func_name)


def parse_exception_table_line(line: str):
    m = re.search(r"\((\d+)\s*,\s*(\d+)\)\s*->\s*(\d+)", line)
    if m:
        from_, to_, key = m.group(1), m.group(2), m.group(3)
        return int(key), [int(from_), int(to_)]
    return 0, [0, 0]


def parse_handler_table(line: str, lines) -> Dict[int, List[int]]:
    if "size = 0" in line:
        return {}
    exception_table = {}
    next(lines)
    while True:
        line = next(lines)
        if not line or " -> " not in line:
            break
        key, value = parse_exception_table_line(line)
        exception_table[key] = value
    set_repeat_line_flag(True)
    return exception_table


def parse_parameter_count(line: str) -> int:
    m = re.search(r"(?:Parameter count|parameter_count:)\s*(\d+)", line, re.IGNORECASE)
    return int(m.group(1)) if m else 0


def parse_register_count(line: str) -> int:
    m = re.search(r"(?:Register count|register_count:)\s*(\d+)", line, re.IGNORECASE)
    return int(m.group(1)) if m else 0


def parse_address(line: str) -> str:
    match = re.match(r"^(?:0x)?([0-9a-fA-F]+): \[[^\]]+\](?: in .+)?$", line)
    if match:
        return f"0x{int(match.group(1), 16):x}"
    m = re.search(r"(0x[0-9a-fA-F]+)", line)
    if m:
        return m.group(1)
    parts = line.split(":", 1)
    return parts[0].strip()


def parse_shared_function_info(lines, name: str = "", declarer=None) -> str:
    sfi = SharedFunctionInfo()
    sfi.declarer = declarer
    sfi.name = 'func_unknown'
    real_name = name.strip() if name else ""
    address = ""

    while True:
        line = next(lines)
        if line is None or line == "End SharedFunctionInfo":
            break

        if (line.startswith("Start SharedFunctionInfo") or "[SharedFunctionInfo]" in line) and (address or sfi.code):
            set_repeat_line_flag(True)
            break

        if "Parameter count" in line or "parameter_count:" in line:
            sfi.argument_count = parse_parameter_count(line)
        elif "Register count" in line or "register_count:" in line:
            sfi.register_count = parse_register_count(line)
        elif "Constant pool" in line or "constant_pool:" in line:
            sfi.const_pool = parse_const_pool(line, lines, sfi.name)
        elif "Handler Table" in line or "handler_table:" in line:
            sfi.exception_table = parse_handler_table(line, lines)
        elif "@    0 : " in line or re.match(r"^[^@]*@\s*0\s*:\s*", line):
            sfi.code = parse_bytecode(line, lines)
        elif "- name:" in line or "- inferred name:" in line:
            nm = re.search(
                r"-\s*(?:inferred\s+)?name:\s*(?:0x[0-9a-fA-F]+\s+)?<String\[\d+\]:\s*[uc]?#([^>]*)>",
                line,
            )
            if nm and nm.group(1).strip():
                candidate = nm.group(1).strip()
                if "- name:" in line or not real_name or real_name == "start":
                    real_name = candidate
        elif "[SharedFunctionInfo]" in line or "[BytecodeArray]" in line:
            address = parse_address(line)
            # Check for embedded SFI name in bracket line
            sfi_m = re.search(r"<SharedFunctionInfo\s*([^>]*)>", line)
            if sfi_m and sfi_m.group(1).strip() and not real_name:
                real_name = sfi_m.group(1).strip()

    func_id = real_name if real_name else "unknown"
    if address:
        sfi.name = f'func_{func_id}_{address}'
    else:
        sfi.name = f'func_{func_id}'

    sfi.real_name = real_name
    all_functions[sfi.name] = sfi

    if not sfi.is_fully_parsed():
        # Fill defaults if missing
        if sfi.argument_count is None:
            sfi.argument_count = 0
        if sfi.register_count is None:
            sfi.register_count = 0
        if sfi.const_pool is None:
            sfi.const_pool = []
        if sfi.exception_table is None:
            sfi.exception_table = {}
        if sfi.code is None:
            sfi.code = []

    return sfi.name


def parse_file(file: str = "test.txt") -> Dict[str, SharedFunctionInfo]:
    global all_functions
    all_functions = {}
    set_repeat_line_flag(False)
    lines = get_next_line(file)
    while True:
        line = next(lines)
        if line is None:
            break
        if line.startswith("Start SharedFunctionInfo"):
            set_repeat_line_flag(True)
            parse_shared_function_info(lines, "start")
        elif "[SharedFunctionInfo]" in line or "[BytecodeArray]" in line:
            set_repeat_line_flag(True)
            parse_shared_function_info(lines, "start")

    return all_functions


def parse_text(text: str) -> Dict[str, SharedFunctionInfo]:
    return parse_file(text)


if __name__ == '__main__':
    parse_file()
