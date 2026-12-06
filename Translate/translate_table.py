import ast
import re


def expand_reg_list(reg_rang):
    reg_range_split = reg_rang.split('-')
    start = reg_range_split[0][1:]
    end = reg_range_split[1][1:]
    if "this" in start or "this" in end:
        return ["<this>"]
    return ['r' + str(i) for i in range(int(start), int(end) + 1, 1)]


def expand_reg_list_spread(reg_rang):
    regs = expand_reg_list(reg_rang)
    if len(regs) == 1:
        return f"...{regs[0]}"
    return f"{', '.join(regs[:-1])}, ...{regs[-1]}"


# https://github.com/v8/v8/blob/main/src/regexp/regexp-flags.h
def parse_regex_flags(flags_arg) -> str:
    try:
        flags_num = int(str(flags_arg).lstrip("#"))
    except ValueError:
        return ""
    mapping = (
        (0b00000001, "g"),
        (0b00000010, "i"),
        (0b00000100, "m"),
        (0b00001000, "s"),
        (0b00010000, "u"),
        (0b00100000, "y"),
        (0b01000000, "d"),
        (0b10000000, "v"),
    )
    return "".join(ch for bit, ch in mapping if flags_num & bit)


def get_typeof_value(typeof_num):
    typeof_dict = {
        "#0": "number",
        "#1": "string",
        "#2": "symbol",
        "#3": "boolean",
        "#4": "bigint",
        "#5": "undefined",
        "#6": "function",
        "#7": "object"
        }
    return typeof_dict.get(typeof_num, typeof_num)


def invoke_intrinsic(args):
    type_ = args[0][1:-1]
    if "_AsyncFunctionEnter" in type_:
        return ""
    if "_AsyncFunctionResolve" in type_:
        return f"ACCU = {', '.join(expand_reg_list(args[1])[1:])}"

    if "_AsyncFunctionReject" in type_:
        return f"ACCU = {', '.join(expand_reg_list(args[1])[1:])}"

    if "_AsyncFunctionAwait" in type_:
        return f"ACCU = await {', '.join(expand_reg_list(args[1])[1:])}"
    return f"ACCU = {args[0][1:-1]}({', '.join(expand_reg_list(args[1]))})"


def add_jump_blocks(obj, type_):
    jump_to = None
    for arg in reversed(obj.args):
        m = re.search(r"@\s*(\d+)", arg)
        if m:
            jump_to = int(m.group(1))
            break
        if arg.endswith(")") and arg[:-1].strip().isdigit():
            jump_to = int(arg[:-1].strip())
            break
    if jump_to is None and obj.args:
        m = re.search(r"\[(-?\d+)\]", obj.args[0])
        if m:
            jump_to = obj.offset + int(m.group(1))

    if jump_to is None:
        return

    if jump_to < obj.offset:
        obj.add_jump_to_table(jump_type="Loop", start=jump_to, end=obj.offset)
        return
    obj.add_jump_to_table(jump_type=type_, start=obj.offset, end=jump_to)


def add_switch_on(obj):
    line = ",".join(obj.args)
    dic = ast.literal_eval(line[line.find("{"):].replace("@", ""))
    # sort by jump to
    sorted_dic = sorted(dic.items(), key=lambda x: x[1])
    prev_case_start = obj.offset
    case_line = "switch (ACCU)\n{\ndefault:\n"
    last_case = sorted_dic[-1][1]

    for key, case_start in sorted_dic:
        if case_start == prev_case_start:
            case_line += f"case ({key}):\n"
            continue

        obj.add_int_switch_to_table(start=prev_case_start, end=case_start, line=case_line, last=last_case)
        prev_case_start = case_start
        case_line = f"case ({key}):\n"

    obj.add_int_switch_to_table(start=prev_case_start, end=-1, line=case_line, last=last_case)


def get_scope_id(args):
    if "<context>" in args[0]:
        return f"CURRENT-{args[2][1:-1]}"
    return f"{args[0]}-{args[2][1:-1]}"


def get_register_name(arg):
    """Return the register operand without V8's appended jump annotation."""
    return arg.split(" ", 1)[0]


def find_non_default_constructor_or_construct(obj):
    outputs = expand_reg_list(obj.args[2])
    if len(outputs) == 2:
        return (
            f"[{outputs[0]}, {outputs[1]}] = "
            f"FindNonDefaultConstructorOrConstruct({obj.args[0]}, {obj.args[1]})"
        )
    return f"FindNonDefaultConstructorOrConstruct({', '.join(obj.args)})"


def unsupported_operator(obj):
    # Keep decompilation unattended. Preserve the unsupported operation in the
    # pseudocode instead of stopping for interactive input or silently dropping it.
    args = f" {', '.join(obj.args)}" if obj.args else ""
    return f"// Unsupported V8 operator: {obj.operator}{args}"


def _construct_args(obj):
    """Expand Construct register list, handling V8's 0-arg `r0-r0` encoding.

    V8's bytecode printer formats a 0-length register range in `Construct` as
    `r0-r0` even though the encoded register-count operand is 0. Inspecting the
    raw opcode bytes distinguishes 0-arg `new Foo()` from 1-arg `new Foo(r0)`.
    """
    reg_range = obj.args[1]
    if reg_range == "r0-r0":
        raw = getattr(obj, "v8_opcode", "") or ""
        toks = raw.split()
        # Standard: <op> <ctor:1> <first_arg:1> <arg_count:1> <slot:1>
        if len(toks) >= 4 and toks[0] not in ("00", "01") and toks[3] == "00":
            return ""
        # Wide (0x00 prefix): 00 <op> <ctor:2> <first_arg:2> <arg_count:2> <slot:2>
        if len(toks) >= 8 and toks[0] == "00" and toks[6:8] == ["00", "00"]:
            return ""
        # ExtraWide (0x01 prefix): 01 <op> <ctor:4> <first_arg:4> <arg_count:4> <slot:4>
        if len(toks) >= 14 and toks[0] == "01" and toks[10:14] == ["00", "00", "00", "00"]:
            return ""
    return ", ".join(expand_reg_list(reg_range))


def _for_in_prepare(obj):
    regs = expand_reg_list(obj.args[0])
    if len(regs) == 3:
        return f"[{regs[0]}, {regs[1]}, {regs[2]}] = _forInPrepare(ACCU)"
    return ""


def _for_in_next(obj):
    if len(obj.args) >= 3:
        cache_regs = expand_reg_list(obj.args[2])
        if cache_regs:
            return f"ACCU = {cache_regs[0]}[{obj.args[1]}]"
    return f"ACCU = {obj.args[0]}[{obj.args[1]}]"


operands = {
    #################
    # call operands #
    #################

    "CallProperty": lambda obj: f"ACCU = {obj.args[0]}({', '.join(expand_reg_list(obj.args[1])[1:])})",
    "CallProperty0": lambda obj: f"ACCU = {obj.args[0]}()",
    "CallProperty1": lambda obj: f"ACCU = {obj.args[0]}({obj.args[2]})",
    "CallProperty2": lambda obj: f"ACCU = {obj.args[0]}({obj.args[2]}, {obj.args[3]})",
    "CallAnyReceiver": lambda obj: f"ACCU = {obj.args[0]}.call({', '.join(expand_reg_list(obj.args[1]))})",
    "CallUndefinedReceiver": lambda obj: f"ACCU = {obj.args[0]}({', '.join(expand_reg_list(obj.args[1]))})",
    "CallUndefinedReceiver0": lambda obj: f"ACCU = {obj.args[0]}()",
    "CallUndefinedReceiver1": lambda obj: f"ACCU = {obj.args[0]}({obj.args[1]})",
    "CallUndefinedReceiver2": lambda obj: f"ACCU = {obj.args[0]}({obj.args[1]}, {obj.args[2]})",
    "CallWithSpread": lambda obj: f"ACCU = {obj.args[0]}.call({expand_reg_list_spread(obj.args[1])})",
    "CallRuntime": lambda obj: f"ACCU = {obj.args[0][1:-1]}({', '.join(expand_reg_list(obj.args[1]))})",
    "CallJSRuntime": lambda obj: f"ACCU = {obj.args[0][1:-1]}({', '.join(expand_reg_list(obj.args[1]))})",
    "InvokeIntrinsic": lambda obj: invoke_intrinsic(obj.args),
    "Construct": lambda obj: f"ACCU = new {obj.args[0]}({_construct_args(obj)})",
    "ConstructWithSpread": lambda obj: f"ACCU = new {obj.args[0]}({expand_reg_list_spread(obj.args[1])})",
    "ConstructForwardAllArgs": lambda obj: f"ACCU = ConstructForwardAllArgs({obj.args[0]}, ACCU)",
    "FindNonDefaultConstructorOrConstruct": find_non_default_constructor_or_construct,

    ###################
    # Create operands #
    ###################

    "CreateEmptyArrayLiteral": lambda obj: f"ACCU = []",
    "CreateEmptyObjectLiteral": lambda obj: f"ACCU = {'{}'}",
    "CreateArrayLiteral": lambda obj: f"ACCU = mutable ConstPool{obj.args[0]}",
    "CreateObjectLiteral": lambda obj: f"ACCU = mutable ConstPool{obj.args[0]}",
    "CreateRegExpLiteral": lambda obj: f"ACCU = /ConstPool{obj.args[0]}/{parse_regex_flags(obj.args[2]) if len(obj.args) > 2 else ''}",
    "CreateArrayFromIterable": lambda obj: f"ACCU = Array.from(ACCU)",
    "CreateClosure": lambda obj: f"ACCU = new func ConstPool{obj.args[0]}",
    "CreateRestParameter": lambda obj: "ACCU = [...arguments]",
    "CreateMappedArguments": lambda obj: "ACCU = arguments",
    "CreateUnmappedArguments": lambda obj: "ACCU = arguments",

    #################
    # Jump operands #
    #################

    "Jump": lambda obj: add_jump_blocks(obj, "Jump") or "",
    "JumpLoop": lambda obj: add_jump_blocks(obj, "JumpLoop") or "",
    "JumpIfTrue": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU)",
    "JumpIfFalse": lambda obj: add_jump_blocks(obj, "If") or "if (!ACCU)",
    "JumpIfNull": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU == null)",
    "JumpIfNotNull": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU != null)",
    "JumpIfUndefined": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU == undefined)",
    "JumpIfNotUndefined": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU != undefined)",
    "JumpIfUndefinedOrNull": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU == undefined)",
    "JumpIfToBooleanTrue": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU)",
    "JumpIfToBooleanFalse": lambda obj: add_jump_blocks(obj, "If") or "if (!ACCU)",
    "JumpIfJSReceiver": lambda obj: add_jump_blocks(obj, "IfJSReceiver") or "if (JumpIfJSReceiver(ACCU))",
    "JumpIfForInDone": lambda obj: add_jump_blocks(obj, "If") or f"if ({get_register_name(obj.args[1])} >= {get_register_name(obj.args[2])})",

    "JumpConstant": lambda obj: add_jump_blocks(obj, "Jump") or "",
    "JumpLoopConstant": lambda obj: add_jump_blocks(obj, "JumpLoop") or "",
    "JumpIfTrueConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU)",
    "JumpIfFalseConstant": lambda obj: add_jump_blocks(obj, "If") or "if (!ACCU)",
    "JumpIfNullConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU == null)",
    "JumpIfNotNullConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU != null)",
    "JumpIfUndefinedConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU == undefined)",
    "JumpIfNotUndefinedConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU != undefined)",
    "JumpIfUndefinedOrNullConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU == undefined)",
    "JumpIfToBooleanTrueConstant": lambda obj: add_jump_blocks(obj, "If") or "if (ACCU)",
    "JumpIfToBooleanFalseConstant": lambda obj: add_jump_blocks(obj, "If") or "if (!ACCU)",
    "JumpIfJSReceiverConstant": lambda obj: add_jump_blocks(obj, "IfJSReceiver") or "if (!JumpIfJSReceiver(ACCU))",
    "JumpIfForInDoneConstant": lambda obj: add_jump_blocks(obj, "If") or f"if ({get_register_name(obj.args[1])} >= {get_register_name(obj.args[2])})",

    #################
    # Load operands #
    #################

    'LdaZero': lambda obj: f"ACCU = 0",
    'LdaUndefined': lambda obj: f"ACCU = undefined",
    'LdaTrue': lambda obj: f"ACCU = true",
    'LdaFalse': lambda obj: f"ACCU = false",
    'LdaNull': lambda obj: f"ACCU = null",
    'LdaSmi': lambda obj: f"ACCU = {obj.args[0][1:-1]}",
    "Ldar": lambda obj: f"ACCU = {obj.args[0]}",
    "Ldar0": lambda obj: f"ACCU = r0",
    "Ldar1": lambda obj: f"ACCU = r1",
    "Ldar2": lambda obj: f"ACCU = r2",
    "Ldar3": lambda obj: f"ACCU = r3",
    "Ldar4": lambda obj: f"ACCU = r4",
    "Ldar5": lambda obj: f"ACCU = r5",
    "Ldar6": lambda obj: f"ACCU = r6",
    "Ldar7": lambda obj: f"ACCU = r7",
    "Ldar8": lambda obj: f"ACCU = r8",
    "Ldar9": lambda obj: f"ACCU = r9",
    "Ldar10": lambda obj: f"ACCU = r10",
    "Ldar11": lambda obj: f"ACCU = r11",
    "Ldar12": lambda obj: f"ACCU = r12",
    "Ldar13": lambda obj: f"ACCU = r13",
    "Ldar14": lambda obj: f"ACCU = r14",
    "Ldar15": lambda obj: f"ACCU = r15",
    "LdaGlobalInsideTypeof": lambda obj: f"ACCU = typeof(ConstPool{obj.args[0]})",
    "LdaGlobal": lambda obj: f"ACCU = ConstPool{obj.args[0]}",
    "LdaLookupGlobalSlot": lambda obj: f"ACCU = ConstPool{obj.args[0]}",
    "LdaLookupSlot": lambda obj: f"ACCU = ConstPool{obj.args[0]}",
    "LdaContextSlot": lambda obj: f"ACCU = Scope[{get_scope_id(obj.args)}]{obj.args[1]}",
    "LdaLookupContextSlot": lambda obj: f"ACCU = Scope[CURRENT-{obj.args[2][1:-1]}]{obj.args[1]}",
    "LdaConstant": lambda obj: f"ACCU = ConstPoolLiteral{obj.args[0]}",
    "LdaNamedProperty": lambda obj: f"ACCU = {obj.args[0]}[ConstPoolLiteral{obj.args[1]}]",
    "LdaNamedPropertyFromSuper": lambda obj: f"ACCU = _getSuperProp(ACCU, ConstPoolLiteral{obj.args[1]})",
    "GetNamedPropertyFromSuper": lambda obj: f"ACCU = _getSuperProp(ACCU, ConstPoolLiteral{obj.args[1]})",
    "GetNamedProperty": lambda obj: f"ACCU = {obj.args[0]}[ConstPoolLiteral{obj.args[1]}]",
    "GetKeyedProperty": lambda obj: f"ACCU = {obj.args[0]}[ACCU]",
    "GetEnumeratedKeyedProperty": lambda obj: f"ACCU = {obj.args[0]}[ACCU]",
    "GetTemplateObject": lambda obj: f"ACCU = ConstPool{obj.args[0]}",
    "LdaKeyedProperty": lambda obj: f"ACCU = {obj.args[0]}[ACCU]",
    "LdaCurrentContextSlot": lambda obj: f"ACCU = Scope[CURRENT]{obj.args[0]}",
    'LdaImmutableCurrentContextSlot': lambda obj: f"ACCU = Scope[CURRENT]{obj.args[0]}",
    "LdaImmutableContextSlot": lambda obj: f"ACCU = Scope[{get_scope_id(obj.args)}]{obj.args[1]}",


    #################
    # Star operands #
    #################

    "Star0": lambda obj: f"r0 = ACCU",
    "Star1": lambda obj: f"r1 = ACCU",
    "Star2": lambda obj: f"r2 = ACCU",
    "Star3": lambda obj: f"r3 = ACCU",
    "Star4": lambda obj: f"r4 = ACCU",
    "Star5": lambda obj: f"r5 = ACCU",
    "Star6": lambda obj: f"r6 = ACCU",
    "Star7": lambda obj: f"r7 = ACCU",
    "Star8": lambda obj: f"r8 = ACCU",
    "Star9": lambda obj: f"r9 = ACCU",
    "Star10": lambda obj: f"r10 = ACCU",
    "Star11": lambda obj: f"r11 = ACCU",
    "Star12": lambda obj: f"r12 = ACCU",
    "Star13": lambda obj: f"r13 = ACCU",
    "Star14": lambda obj: f"r14 = ACCU",
    "Star15": lambda obj: f"r15 = ACCU",
    'Star': lambda obj: f"{obj.args[0]} = ACCU",
    "StaGlobal": lambda obj: f"ConstPool{obj.args[0]} = ACCU",
    "StaLookupSlot": lambda obj: f"ConstPool{obj.args[0]} = ACCU",
    "StaContextSlot": lambda obj: f"Scope[{get_scope_id(obj.args)}]{obj.args[1]} = ACCU",
    # "StaLookupContextSlot": lambda obj: f"Scope[{get_scope_id(obj.args)}]{obj.args[1]} = ACCU",
    "StaCurrentContextSlot": lambda obj: f"Scope[CURRENT]{obj.args[0]} = ACCU",
    "StaInArrayLiteral": lambda obj: f"{obj.args[0]}[{obj.args[1]}] = ACCU",
    "StaNamedOwnProperty": lambda obj: f"{obj.args[0]}[ConstPoolLiteral{obj.args[1]}] = ACCU",
    "StaNamedProperty": lambda obj: f"{obj.args[0]}[ConstPoolLiteral{obj.args[1]}] = ACCU",
    "StaKeyedProperty": lambda obj: f"{obj.args[0]}[{obj.args[1]}] = ACCU",
    "StaKeyedPropertyAsDefine": lambda obj: f"{obj.args[0]}[{obj.args[1]}] = ACCU",
    "StaDataPropertyInLiteral": lambda obj: f"{obj.args[0]}.{obj.args[1]} = ACCU",
    "SetNamedProperty": lambda obj: f"{obj.args[0]}[ConstPoolLiteral{obj.args[1]}] = ACCU",
    "SetKeyedProperty": lambda obj: f"{obj.args[0]}[{obj.args[1]}] = ACCU",
    "DefineNamedOwnProperty": lambda obj: f"{obj.args[0]}[ConstPoolLiteral{obj.args[1]}] = ACCU",
    "DefineKeyedOwnPropertyInLiteral": lambda obj: f"{obj.args[0]}[{obj.args[1]}] = ACCU",
    "DefineKeyedOwnProperty": lambda obj: f"{obj.args[0]}[{obj.args[1]}] = ACCU",

    #################
    # Test operands #
    #################

    "TestEqual": lambda obj: f"ACCU = ({obj.args[0]} == ACCU)",
    "TestEqualStrict": lambda obj: f"ACCU = ({obj.args[0]} === ACCU)",
    "TestGreaterThan": lambda obj: f"ACCU = ({obj.args[0]} > ACCU)",
    "TestGreaterThanOrEqual": lambda obj: f"ACCU = ({obj.args[0]} >= ACCU)",
    "TestLessThan": lambda obj: f"ACCU = ({obj.args[0]} < ACCU)",
    "TestLessThanOrEqual": lambda obj: f"ACCU = ({obj.args[0]} <= ACCU)",
    "TestIn": lambda obj: f"ACCU = ({obj.args[0]} in ACCU)",
    "TestInstanceOf": lambda obj: f"ACCU = ({obj.args[0]} instanceof ACCU)",
    "TestReferenceEqual": lambda obj: f"ACCU = ({obj.args[0]} === ACCU)",
    "TestUndetectable": lambda obj: f"ACCU = (ACCU == null)",
    "TestTypeOf": lambda obj: f"ACCU = (typeof ACCU === '{get_typeof_value(obj.args[0])}')",
    "TestNull": lambda obj: f"ACCU = (ACCU === null)",
    "TestUndefined": lambda obj: f"ACCU = (ACCU === undefined)",

    ###############
    # To operands #
    ###############

    "ToString": lambda obj: f"ACCU = String(ACCU)",
    "ToNumeric": lambda obj: f"ACCU = Number(ACCU)",
    "ToNumber": lambda obj: f"ACCU = Number(ACCU)",
    "ToObject": lambda obj: f"{obj.args[0]} = Object(ACCU)" if obj.args else "ACCU = Object(ACCU)",
    "ToBoolean": lambda obj: f"ACCU = Boolean(ACCU)",
    "ToName": lambda obj: f"ACCU = ToName(ACCU)",
    "ToBooleanLogicalNot": lambda obj: f"ACCU = !(ACCU)",
    "CloneObject": lambda obj: f"ACCU = {{ ...{obj.args[0]} }}",

    #######################
    # Arithmetic operands #
    #######################

    "Add": lambda obj: f"ACCU = ({obj.args[0]} + ACCU)",
    "Inc": lambda obj: f"ACCU = (ACCU + 1)",
    "Sub": lambda obj: f"ACCU = ({obj.args[0]} - ACCU)",
    "Dec": lambda obj: f"ACCU = (ACCU - 1)",
    "Mod": lambda obj: f"ACCU = ({obj.args[0]} % ACCU)",
    "Mul": lambda obj: f"ACCU = ({obj.args[0]} * ACCU)",
    "Exp": lambda obj: f"ACCU = ({obj.args[0]} ** ACCU)",
    "Div": lambda obj: f"ACCU = ({obj.args[0]} / ACCU)",
    "Negate": lambda obj: f"ACCU = (-ACCU)",
    "LogicalNot": lambda obj: f"ACCU = !(ACCU)",
    "BitwiseXor": lambda obj: f"ACCU = ({obj.args[0]} ^ ACCU)",
    "BitwiseOr": lambda obj: f"ACCU = ({obj.args[0]} | ACCU)",
    "BitwiseAnd": lambda obj: f"ACCU = ({obj.args[0]} & ACCU)",
    "BitwiseNot": lambda obj: f"ACCU = ~(ACCU)",
    "ShiftRightLogical": lambda obj: f"ACCU = ({obj.args[0]} >>> ACCU)",
    "ShiftRight": lambda obj: f"ACCU = ({obj.args[0]} >> ACCU)",
    "ShiftLeftLogical": lambda obj: f"ACCU = ({obj.args[0]} <<< ACCU)",
    "ShiftLeft": lambda obj: f"ACCU = ({obj.args[0]} << ACCU)",

    "AddSmi": lambda obj: f"ACCU = (ACCU + {obj.args[0][1:-1]})",
    "SubSmi": lambda obj: f"ACCU = (ACCU - {obj.args[0][1:-1]})",
    "ModSmi": lambda obj: f"ACCU = (ACCU % {obj.args[0][1:-1]})",
    "MulSmi": lambda obj: f"ACCU = (ACCU * {obj.args[0][1:-1]})",
    "ExpSmi": lambda obj: f"ACCU = (ACCU ** {obj.args[0]})",
    "DivSmi": lambda obj: f"ACCU = (ACCU / {obj.args[0][1:-1]})",
    "NegateSmi": lambda obj: f"ACCU = -(ACCU)",
    "BitwiseXorSmi": lambda obj: f"ACCU = (ACCU ^ {obj.args[0][1:-1]})",
    "BitwiseOrSmi": lambda obj: f"ACCU = (ACCU | {obj.args[0][1:-1]})",
    "BitwiseAndSmi": lambda obj: f"ACCU = (ACCU & {obj.args[0][1:-1]})",
    "BitwiseNotSmi": lambda obj: f"ACCU = ~(ACCU)",
    "ShiftRightLogicalSmi": lambda obj: f"ACCU = (ACCU >>> {obj.args[0][1:-1]})",
    "ShiftRightSmi": lambda obj: f"ACCU = (ACCU >> {obj.args[0][1:-1]})",
    "ShiftLeftLogicalSmi": lambda obj: f"ACCU = (ACCU <<< {obj.args[0][1:-1]})",
    "ShiftLeftSmi": lambda obj: f"ACCU = (ACCU << {obj.args[0][1:-1]})",

    ##################
    # throw operands #
    ##################

    "Throw": lambda obj: "throw ACCU",
    "ReThrow": lambda obj: "throw ACCU",
    "ThrowSuperNotCalledIfHole": lambda obj: "",
    "ThrowSuperAlreadyCalledIfNotHole": lambda obj: "",
    "ThrowIfNotSuperConstructor": lambda obj: "",
    "ThrowSymbolIteratorInvalid": lambda obj: "",
    "ThrowReferenceErrorIfHole": lambda obj: "",  # f"// ThrowReferenceErrorIfHole ConstPool{obj.args[0]}",

    #################
    # more operands #
    #################

    "Mov": lambda obj: f"{obj.args[1]} = {obj.args[0]}",
    "Return": lambda obj: f"return ACCU",
    "TypeOf": lambda obj: f"ACCU = typeof ACCU",
    "GetIterator": lambda obj: f"ACCU = GetIterator({obj.args[0]})",
    "GetSuperConstructor": lambda obj: f"{obj.args[0]} = super",
    "DeletePropertySloppy": lambda obj: f"delete {obj.args[0]}[ACCU]",
    "DeletePropertyStrict": lambda obj: f"delete {obj.args[0]}[ACCU]",

    ###################
    # ignore operands #
    ###################

    "SuspendGenerator": lambda obj: f"",
    "ResumeGenerator": lambda obj: f"",
    "SetPendingMessage": lambda obj: f"",
    "SwitchOnGeneratorState": lambda obj: "",
    "SwitchOnSmiNoFeedback": lambda obj: add_switch_on(obj) or "",
    "LdaTheHole": lambda obj: f"ACCU = undefined",
    "Debugger": lambda obj: f"//Debugger",

    ###################
    # context operands #
    ###################

    "PopContext": lambda obj: f"PopContext()",
    "PushContext": lambda obj: f"{obj.args[0]} = ACCU",
    "CreateFunctionContext": lambda obj: f"ACCU = PushContext(\"Function\")",
    "CreateBlockContext": lambda obj: f"ACCU = PushContext(\"Block\")",
    "CreateCatchContext": lambda obj: f"ACCU = PushContext(\"Catch\")",
    "CreateEvalContext": lambda obj: f"ACCU = PushContext(\"Eval\")",
    "CreateWithContext": lambda obj: f"ACCU = PushContext(\"With\")",

    ############
    # for loop #
    ############
    "ForInEnumerate": lambda obj: f"ACCU = _forInKeys({obj.args[0]})",
    "ForInPrepare": _for_in_prepare,
    "ForInContinue": lambda obj: f"ACCU = ({obj.args[0]} < {obj.args[1]})" if len(obj.args) >= 2 else "ACCU = true",
    "ForInNext": _for_in_next,
    "ForInStep": lambda obj: f"{obj.args[0]} = ({obj.args[0]} + 1)",

    "LdaLookupSlotInsideTypeof": lambda obj: f"ACCU = typeof ConstPool{obj.args[0]}",
    "LdaLookupContextSlotInsideTypeof": lambda obj: f"ACCU = typeof Scope[CURRENT-{obj.args[2][1:-1]}]{obj.args[1]}",
    "LdaLookupGlobalSlotInsideTypeof": lambda obj: f"ACCU = typeof ConstPool{obj.args[0]}",
    "LdaModuleVariable": lambda obj: f"ACCU = module_var_{obj.args[0]}",
    "StaModuleVariable": lambda obj: f"module_var_{obj.args[0]} = ACCU",
    "CollectTypeProfile": lambda obj: "",
    "CallRuntimeForPair": lambda obj: f"ACCU = {obj.args[0][1:-1]}({', '.join(expand_reg_list(obj.args[1]))})",
    "IncBlockCounter": lambda obj: "",
    "Abort": lambda obj: "throw new Error('Abort')",

    "Not Found": unsupported_operator,
}
