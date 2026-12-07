class CodeLine:
    def __init__(self, opcode="", line="", inst="", translated="", decompiled=""):
        self.v8_opcode = opcode
        self.line_num = line
        self.v8_instruction = inst
        self.translated = translated
        self.decompiled = decompiled
        self.visible = True
        self.metadata = None

    def set_metadata(self, meta_type, meta_val):
        """
        Set metadata of a particular type for the code line
        """
        if not self.metadata:
            self.metadata = dict()
        self.metadata[meta_type] = meta_val

    def get_metadata(self, meta_type):
        """
        Retrieve metadata of particular type from the code line
        """
        if not self.metadata:
            return None
        if not isinstance(self.metadata, dict):
            return None
        if meta_type not in self.metadata:
            return None
        return self.metadata[meta_type]

    def drop_metadata(self, meta_type):
        """
        Remove metadata of particular type from the code line
        """
        if not self.metadata:
            return False   
        if not isinstance(self.metadata, dict):
            return False
        if not meta_type in self.metadata:
            return False
        self.metadata.pop(meta_type, None)
        return True

class JumpBlocks:
    def __init__(self, name, code, jump_table):
        self.function_name = name
        self.code_list = code
        self.code = {i.line_num: i for i in code}
        self.code_offset = list(self.code)
        self.jump_table = jump_table

    def jump_done(self, jmp):
        jmp.done = True
        if jmp.start in self.jump_table[jmp.type]:
            del self.jump_table[jmp.type][jmp.start]

    def get_relative_offset(self, offset, n):
        # return a relative line offset to a given offset
        try:
            base_idx = self.code_offset.index(offset)
        except ValueError:
            raise KeyError(f"offset {offset} not found in code offsets")
        new_idx = base_idx + n
        if 0 <= new_idx < len(self.code_offset):
            return self.code_offset[new_idx]
        raise IndexError(f"relative offset {new_idx} from {offset} out of range")

    def get_all_jump_list(self):
        # Combine all jumps from the jump tables into one list
        jump_list = [jmp for table in self.jump_table.values() for jmp in table.values()]

        # Adjust the end offset
        for jmp in jump_list:
            if jmp.start == jmp.end:
                self.jump_done(jmp)
                continue

            if jmp.type not in {"Loop", "IntSwitch"}:
                jmp.end = self.get_relative_offset(jmp.end, -1)

        jump_list.sort(key=lambda x: (float(x.start), float(x.end)))
        return jump_list

    def close_section(self, start, end):
        # If this section started *inside* a try block and tries to close at or
        # past that try block's catch boundary, close it before the earliest
        # such catch boundary so braces never cross try/catch.
        crossing_catches = [
            catch.start
            for catch in self.jump_table["Catch"].values()
            if getattr(catch, "try_start", -1) < start < catch.start <= end
        ]
        if crossing_catches:
            end = min(crossing_catches)

        # Similarly, never close past an enclosing `}\nelse\n{` boundary that
        # was already emitted at an offset strictly inside (start, end].
        try:
            s_idx = self.code_offset.index(start)
            e_idx = self.code_offset.index(end)
        except ValueError:
            s_idx = e_idx = -1
        if 0 <= s_idx < e_idx:
            for k in range(s_idx + 1, e_idx + 1):
                off = self.code_offset[k]
                if "\n}\nelse\n{" in (self.code[off].translated or ""):
                    end = off
                    break

        text = self.code[end].translated
        opens_block = (
            text.startswith(("{", "\n{", "while ", "try\n", "if (", "switch "))
            or "\n{" in text
            or end in self.jump_table["If"]
        )
        if "\n}\ncatch" in text:
            self.code[end].translated = text.replace("\n}\ncatch", "\n}\n}\ncatch", 1)
        elif "\n}\nelse\n{" in text:
            self.code[end].translated = text.replace("\n}\nelse\n{", "\n}\n}\nelse\n{", 1)
        elif opens_block:
            self.code[end].translated = "\n}\n" + text
        else:
            self.code[end].translated += "\n}\n"

        return end

    def handle_switch_break(self, idx):
        break_jump = self.jump_table["Jump"].get(idx) or self.jump_table["If"].get(idx)
        if not break_jump:
            return
        self.code[break_jump.start].translated += " break" if break_jump.type == "If" else "break"
        self.jump_done(break_jump)
        return break_jump.end

    def handle_break(self, range_start, range_end):
        statement = "break"
        end_jumps = set()
        jumps = list(self.jump_table["If"].values()) + list(self.jump_table["Jump"].values())
        for break_jump in jumps:
            if not range_start <= break_jump.start <= range_end < break_jump.end:
                continue

            if break_jump.type == "If":
                self.code[break_jump.start].translated += f" {statement}"
                end_jumps.add(break_jump.end)
                self.jump_done(break_jump)
                continue

            if "{" in self.code[break_jump.end].translated:
                self.code[break_jump.start].translated = statement + self.code[break_jump.start].translated
            else:
                self.code[break_jump.start].translated += statement

            end_jumps.add(break_jump.end)
            self.jump_done(break_jump)

        return end_jumps

    _TERMINAL_OPCODES = {"Return", "Throw", "ReThrow"}

    @staticmethod
    def _opcode(code_line):
        """Return the base V8 opcode, without operands or .Wide suffixes."""
        instruction = (getattr(code_line, "v8_instruction", "") or "").strip()
        if not instruction:
            return ""
        return instruction.split(None, 1)[0].split(".", 1)[0]

    def _continue_target_reaches_latch(self, continue_jump, range_end):
        """Check that a continue candidate can fall through to the loop latch.

        get_all_jump_list() shifts non-loop jump ends one instruction backward,
        so the actual branch target is the instruction after continue_jump.end.
        handle_loop() passes the instruction immediately before JumpLoop as
        range_end, making the following instruction the loop latch.

        A jump into a terminal block near the end of a loop is an alternate exit,
        not a continue.  Treating it as a continue loses the branch structure and
        can leave two textual returns next to each other.
        """
        try:
            target = self.get_relative_offset(continue_jump.end, 1)
            loop_latch = self.get_relative_offset(range_end, 1)
        except (KeyError, ValueError, IndexError):
            return False

        current = target
        while current != loop_latch:
            if self._opcode(self.code[current]) in self._TERMINAL_OPCODES:
                return False
            try:
                current = self.get_relative_offset(current, 1)
            except (KeyError, ValueError, IndexError):
                return False

        return True

    def handle_continue(self, range_start, range_end):
        statement = "continue"
        end_jumps = set()
        jumps = list(self.jump_table["If"].values()) + list(self.jump_table["Jump"].values())
        for continue_jump in jumps:
            # Only emit `continue` when the jump targets the exact JumpLoop latch
            # (continue_jump.end == range_end). Jumps targeting earlier instructions
            # (e.g. a `for`-loop's `i++` update before JumpLoop) must remain normal
            # `if` blocks so `continue` does not skip the loop increment.
            if not (range_start <= continue_jump.start and continue_jump.end == range_end):
                continue

            # Skip If jumps that end in a Jump.
            if continue_jump.type == "If" and continue_jump.end in self.jump_table["Jump"]:
                continue

            # Do not rewrite a jump inside a nested inner loop as `continue`:
            # in JS `continue` targets the innermost enclosing loop, whereas a
            # jump from inside an inner loop to the outer loop's latch is a
            # `break` out of the inner loop.
            if any(
                range_start <= inner.start <= continue_jump.start <= inner.end <= range_end
                for inner in self.jump_table["Loop"].values()
            ):
                continue

            # A target block that returns/throws before the JumpLoop latch is an
            # alternate loop exit. Leave it for the normal if/jump handlers.
            if not self._continue_target_reaches_latch(continue_jump, range_end):
                continue

            if continue_jump.type == "If":
                self.code[continue_jump.start].translated += f" {statement}"
                end_jumps.add(continue_jump.end)
                self.jump_done(continue_jump)
                continue

            if "{" in self.code[continue_jump.end].translated:
                self.code[continue_jump.start].translated = statement + self.code[continue_jump.start].translated
            else:
                self.code[continue_jump.start].translated += statement

            end_jumps.add(continue_jump.end)
            self.jump_done(continue_jump)

    def handle_loop(self, loop):
        if loop.type != 'Loop':
            return False

        # Wrap loop start and end in while (true) { }
        self.code[loop.start].translated = "while (true)\n{\n" + self.code[loop.start].translated
        self.close_section(loop.start, loop.end)
        self.jump_done(loop)

        # Check for existence of loop break/continue
        # Since we shifted jumps one step back will send the shift also loop end
        self.handle_break(loop.start, self.get_relative_offset(loop.end, -1))
        self.handle_continue(loop.start, self.get_relative_offset(loop.end, -1))

        return True

    def handle_exception(self, try_jmp):
        if try_jmp.type != "Exception":
            return

        # Wrap try block around the start and end of try_jmp
        self.code[try_jmp.start].translated = "try\n{\n" + self.code[try_jmp.start].translated

        # Find the corresponding catch jump (either at try_jmp.end or the
        # instruction immediately preceding the catch handler).
        catch_jump = self.jump_table["Jump"].get(try_jmp.end, None)
        if catch_jump is None:
            try:
                prev_offset = self.get_relative_offset(try_jmp.end, -1)
                cand = self.jump_table["Jump"].get(prev_offset, None)
                if cand is not None and cand.end > try_jmp.end:
                    catch_jump = cand
            except (KeyError, ValueError, IndexError):
                pass
        if catch_jump:
            self.code[catch_jump.start].translated += "\n}\ncatch (_err)\n{\nACCU = _err"
            catch_end = self.close_section(catch_jump.start, catch_jump.end)
            catch_jump.end = catch_end
            catch_jump.try_start = try_jmp.start
            self.jump_table["Catch"][catch_jump.start] = catch_jump
            self.jump_done(catch_jump)
        else:
            self.code[try_jmp.end].translated += "\n}\ncatch {}\n"
            # Record even fallback empty catches so inner sections don't cross them
            try_jmp.try_start = try_jmp.start
            # Create a lightweight marker with start=try_jmp.end, end=try_jmp.end
            marker = type("_CatchMarker", (), {"start": try_jmp.end, "end": try_jmp.end, "try_start": try_jmp.start, "done": False})()
            self.jump_table["Catch"][try_jmp.end] = marker
        self.jump_done(try_jmp)
        return True

    def handle_int_switch_case(self, swt):
        if "switch" not in swt.case_line:
            return

        # Begin the translation of the switch statement
        self.code[swt.start].translated += f"\n{swt.case_line}\n{{\n"

        switch_end = set()
        case = self.jump_table[swt.type].get(swt.end)
        prev_start = swt.start

        while case:
            # Translate case line
            self.code[case.start].translated = f'\n}}\n{case.case_line}\n{{\n' + self.code[case.start].translated

            # Check for existence of case break
            # Since we shifted jumps one step back will shift also case start witch is the end of last case
            switch_end |= self.handle_break(prev_start, self.get_relative_offset(case.start, -1))

            prev_start = case.start
            self.jump_done(case)
            case = self.jump_table[case.type].get(case.end)

        if switch_end:
            switch_end |= self.handle_break(swt.last_case_start, self.get_relative_offset(min(switch_end), -1))

        switch_end = list(filter(lambda x: x > swt.last_case_start, sorted(switch_end)))

        # Handle switch with no end to last case, so close it immediately
        if not switch_end:
            self.code[swt.last_case_start].translated = self.code[swt.last_case_start].translated.replace("\n{\n", "\n{}\n") + "\n}\n"
            return True

        # `add_switch_on` already emitted the fallthrough `default:` clause at
        # the top of `switch (ACCU)`, so never emit a second `default:` here.
        # Close the last case and the switch at the earliest exit target after
        # `swt.last_case_start`.
        end = self.close_section(swt.last_case_start, switch_end[0])
        self.close_section(swt.last_case_start, end)
        return True

    def handle_int_switch(self, jmp):
        if jmp.type == "IntSwitch":
            self.handle_int_switch_case(jmp)
            return True

    def handle_nullish_coalesced_false_branch(self, first_if):
        """Structure `(value ?? fallback)` used as a false-branch condition.

        V8 can compile a nullish-coalesced boolean test as:

            JumpIfUndefinedOrNull fallback
            JumpIfToBooleanTrue    continuation
            Jump                   body
        fallback:
            ... compute fallback into ACCU ...
            JumpIfToBooleanTrue    continuation
        body:
            ...
        continuation:

        The generic switch heuristic mistakes this diamond for a switch because
        it sees two conditional jumps plus a following unconditional jump.
        Reconstruct the nullish fallback first, then emit one `if (!ACCU)` for
        the shared false branch.
        """
        if first_if.type != "If":
            return False

        if self._opcode(self.code[first_if.start]) not in {
            "JumpIfUndefinedOrNull", "JumpIfUndefinedOrNullConstant"
        }:
            return False

        try:
            primary_test_start = self.get_relative_offset(first_if.start, 1)
            primary_test = self.jump_table["If"].get(primary_test_start)
            if not primary_test:
                return False

            if self._opcode(self.code[primary_test.start]) not in {
                "JumpIfToBooleanTrue", "JumpIfToBooleanTrueConstant"
            }:
                return False

            skip_start = self.get_relative_offset(primary_test.start, 1)
            skip_fallback = self.jump_table["Jump"].get(skip_start)
            if not skip_fallback or first_if.end != skip_fallback.start:
                return False

            fallback_test = self.jump_table["If"].get(skip_fallback.end)
            if not fallback_test:
                return False

            if self._opcode(self.code[fallback_test.start]) not in {
                "JumpIfToBooleanTrue", "JumpIfToBooleanTrueConstant"
            }:
                return False

            if fallback_test.end != primary_test.end:
                return False
        except (KeyError, ValueError, IndexError):
            return False

        # The nullish edge enters the fallback block. The non-nullish edge skips
        # it. Both paths then share the same truthiness test.
        self.code[first_if.start].translated += "\n{"
        self.code[primary_test.start].translated = ""
        self.code[skip_fallback.start].translated = ""
        self.code[fallback_test.start].translated = "\n}\nif (!ACCU)\n{"
        self.close_section(fallback_test.start, fallback_test.end)

        self.jump_done(first_if)
        self.jump_done(primary_test)
        self.jump_done(skip_fallback)
        self.jump_done(fallback_test)
        return True

    def handle_switch(self, swt):
        # Ensure the jump type is 'If'
        if swt.type != "If":
            return False

        # Collect all 'If' jump cases within the switch jump's range
        cases = [c for c in self.jump_table['If'].values() if swt.start <= c.start <= swt.end <= c.end]

        # Identify the default case as a 'Jump' right after the last case's start
        default_case = self.jump_table['Jump'].get(self.get_relative_offset(cases[-1].start, 1), None)

        # Validate that there are at least two distinct end values among the cases and that a default case exists
        if len(set(c.end for c in cases)) < 2 or not default_case or swt.end < default_case.start:
            return False

        # Append the default case and sort cases by their end value
        cases.append(default_case)
        cases.sort(key=lambda x: x.end)

        # Initialize switch-case statement and end marker
        case_line = "switch (true)\n{\n"
        switch_end = set()
        prev_case_start = None

        # Iterate over cases to build the switch-case structure
        last_case_header = None
        for idx, case in enumerate(cases):
            # Differentiate between default case and regular cases
            if case == default_case:
                case_line += "default:\n"
            else:
                case_line += f"case CASE_{idx}:\n"
                self.code[case.start].translated = f"CASE_{idx} = ACCU"

            # Mark the jump as processed
            self.jump_done(case)

            # Continue to the next iteration if the current and next case share the same end value
            if idx + 1 < len(cases) and case.end == cases[idx + 1].end:
                continue

            # Identify break jumps and append 'break' statements if necessary
            if prev_case_start:
                # Since we shifted jumps one step back will shift case start back one step
                switch_end |= self.handle_break(self.get_relative_offset(prev_case_start, 1), case.end)

            # Defer emitting the very last case header so we know whether it
            # closes immediately (empty default/last case) and can place it
            # before any enclosing switch's `}\ncase ` / `}\ndefault:` at the
            # same offset.
            if idx == len(cases) - 1:
                last_case_header = case_line
                prev_case_start = case.end
                break

            # Close the current case block and prepare for the next
            self.code[case.end].translated += (case_line + "{\n")
            prev_case_start = case.end
            case_line = "\n}\n"

        # Close the switch block at the end
        if not switch_end or max(switch_end) == default_case.end:
            closing_fragment = (last_case_header or "") + "{}\n}\n"
            existing = self.code[cases[-1].end].translated
            # If an enclosing switch/if/try already emitted a sibling header at
            # this exact offset, close this inner switch *before* it.
            placed = False
            for marker in ("\n}\ncase ", "\n}\ndefault:", "\n}\nelse\n{", "\n}\ncatch", "\n}\n"):
                if marker in existing:
                    self.code[cases[-1].end].translated = existing.replace(
                        marker, closing_fragment + marker, 1
                    )
                    placed = True
                    break
            if not placed:
                self.code[cases[-1].end].translated = existing + closing_fragment
            return True

        self.code[cases[-1].end].translated += (last_case_header or "") + "{\n"
        end = self.close_section(cases[-1].start, max(switch_end))
        self.close_section(cases[-1].start, end)
        self.handle_break(cases[-1].start, self.get_relative_offset(end, -1))
        return True

    def get_last_if_in_statement(self, jmp):
        # Initialize last_if with the provided jump
        last_if = jmp

        # Check for nested if statements
        while self.jump_table['If'].get(last_if.end, last_if) != last_if:
            if self.jump_table['If'].get(last_if.end, last_if).start == self.jump_table['If'].get(last_if.end, last_if).end:
                break
            last_if = self.jump_table['If'].get(last_if.end, last_if)

        # Check for multiple && if's by looking for an else jump
        else_jump = self.jump_table['Jump'].get(last_if.end, None)
        if else_jump:
            # Return the maximum (last) 'If' jump ending where the else jump starts
            last_if = max(
                (j for j in self.jump_table['If'].values() if j.end == else_jump.start),
                key=lambda x: x.start
            )

        # If last_if jumps right over an unconditional jump (far jump), rewrite
        # last_if to target the far jump's destination and invert its condition
        # so the enter-body polarity is preserved.
        far_jump = self.jump_table['Jump'].get(self.get_relative_offset(last_if.start, 1), None)
        if far_jump and last_if.end == far_jump.start:
            last_if.end = far_jump.end
            last_if._body_entry_end = far_jump.start
            self.invert_if_statement(last_if)
            self.jump_done(far_jump)
        else:
            last_if._body_entry_end = last_if.start

        return last_if

    def invert_if_statement(self, statement):
        line = self.code[statement.start].translated
        if " != " in line:
            self.code[statement.start].translated = line.replace(" != ", " == ", 1)
            return
        if " == " in line:
            self.code[statement.start].translated = line.replace(" == ", " != ", 1)
            return
        if " !== " in line:
            self.code[statement.start].translated = line.replace(" !== ", " === ", 1)
            return
        if " === " in line:
            self.code[statement.start].translated = line.replace(" === ", " !== ", 1)
            return
        if "!" in line:
            self.code[statement.start].translated = line.replace("!", "", 1)
            return
        self.code[statement.start].translated = line.replace("(", "(!", 1)

    def get_or_and_table(self, all_if, last_if):
        body_entry_end = getattr(last_if, "_body_entry_end", last_if.start)
        known_type_table = {body_entry_end: "||", last_if.end: "&&"}
        known_types = [(body_entry_end, "||"), (last_if.end, "&&")]

        while known_types:
            known_start, known_type = known_types.pop(0)
            for jmp in all_if:
                if jmp.end == known_start and jmp.start not in known_type_table:
                    current_type = "||" if known_type == "&&" else "&&"
                    known_type_table[jmp.start] = current_type
                    known_types.append((jmp.start, current_type))
        return known_type_table

    _BLOCK_STMT_MARKERS = ("{", "}", "return ", "return\n", "throw ", "break", "continue", "try\n", "catch", "switch ", "while ", "for ", "if (")

    def _try_fold_inline_diamond(self, inner_if, limit_offset):
        """Fold a self-contained expression diamond (e.g. optional chaining `?.`,
        nullish coalescing `??`, or ternary `?:`) inside a compound `if` condition
        into a JS ternary expression so it doesn't emit block statements inside `if (...)`.
        """
        if inner_if.done or not (inner_if.start < inner_if.end < limit_offset):
            return False

        header = (self.code[inner_if.start].translated or "").strip()
        if not (header.startswith("if (") and header.endswith(")")):
            return False
        cond = header[4:-1]

        else_jump = self.jump_table["Jump"].get(inner_if.end)
        if else_jump is not None:
            if else_jump.done or else_jump.start == else_jump.end or else_jump.end >= limit_offset:
                return False
            diamond_end = else_jump.end
        else:
            diamond_end = inner_if.end

        # Ensure no other active jump starts inside (inner_if.start, diamond_end]
        for jtype, table in self.jump_table.items():
            for start, j in table.items():
                if j.done:
                    continue
                if j is inner_if or j is else_jump:
                    continue
                if inner_if.start < start <= diamond_end:
                    return False

        def _collect(start_off, end_off):
            stmts = []
            cur = start_off
            while cur != end_off:
                cur = self.get_relative_offset(cur, 1)
                txt = (self.code[cur].translated or "").strip()
                if not txt:
                    continue
                if any(m in txt for m in self._BLOCK_STMT_MARKERS) or txt in ("return", "throw"):
                    return None
                # Avoid folding register assignments (`rN = ...`) onto a single
                # line because normalize.py substitutes registers across the
                # entire RHS and can corrupt embedded LHS register names.
                if not txt.startswith("ACCU = ") and "=" in txt:
                    return None
                stmts.append(txt)
            return stmts

        then_stmts = _collect(inner_if.start, inner_if.end)
        if then_stmts is None:
            return False
        else_stmts = []
        if else_jump is not None:
            else_stmts = _collect(inner_if.end, diamond_end)
            if else_stmts is None:
                return False

        def _branch_expr(stmts, default_val):
            if not stmts:
                return default_val
            if len(stmts) == 1 and stmts[0].startswith("ACCU = "):
                return f"({stmts[0][7:]})"
            return f"({', '.join(stmts)})"

        then_expr = _branch_expr(then_stmts, "undefined")
        else_expr = _branch_expr(else_stmts, "undefined") if else_jump is not None else "ACCU"

        self.code[inner_if.start].translated = f"ACCU = (({cond}) ? {then_expr} : {else_expr})"
        cur = inner_if.start
        while cur != diamond_end:
            cur = self.get_relative_offset(cur, 1)
            self.code[cur].translated = ""

        self.jump_done(inner_if)
        if else_jump is not None:
            self.jump_done(else_jump)
        return True

    def handle_if_statement(self, first_if):
        if first_if.type != "If":
            return False

        # If its a if that jump that ends in the same line add {} (open and close) after the if end bracket (
        if first_if.start == first_if.end:
            self.code[first_if.start].translated = self.code[first_if.start].translated.replace(")", ") {}\n")
            self.jump_done(first_if)
            return True

        last_if = self.get_last_if_in_statement(first_if)

        all_if = [i for i in self.jump_table['If'].values() if first_if.start <= i.start <= last_if.start and i.start != i.end]
        and_or_table = self.get_or_and_table(all_if, last_if)

        matched_ifs = [i for i in all_if if i.end in and_or_table]
        if len(matched_ifs) > 1:
            matched_set = set(matched_ifs)
            # Fold inner expression diamonds (?. / ?? / ?:) inside-out before merging
            unmatched_ifs = sorted(
                [i for i in all_if if i not in matched_set and first_if.start < i.start < last_if.start],
                key=lambda x: x.start,
                reverse=True,
            )
            for inner in unmatched_ifs:
                self._try_fold_inline_diamond(inner, last_if.start)

            # If any unconsumed control-flow jump still sits strictly inside
            # (first_if.start, last_if.start), don't merge across it.
            blocker = None
            for jtype in ("If", "Loop", "Exception", "IntSwitch"):
                for j in self.jump_table[jtype].values():
                    if not j.done and j not in matched_set and first_if.start < j.start < last_if.start:
                        if blocker is None or j.start < blocker:
                            blocker = j.start
            if blocker is not None:
                prefix = [m for m in matched_ifs if m.start < blocker]
                if prefix and all(and_or_table.get(m.end) == "&&" for m in prefix):
                    matched_ifs = prefix
                    last_if = matched_ifs[-1]
                else:
                    matched_ifs = [first_if]
                    last_if = first_if

        last_statement = "if"
        for idx, if_jmp in enumerate(matched_ifs):
            if and_or_table[if_jmp.end] == "&&":
                self.invert_if_statement(if_jmp)

            # Replace "if" with the last statement (&& or ||); wrap multi-clause
            # conditions in outer parens so JS parses `if ((A) || (B))` cleanly.
            if idx == 0 and len(matched_ifs) > 1:
                self.code[if_jmp.start].translated = self.code[if_jmp.start].translated.replace("if (", "if ((", 1)
            else:
                self.code[if_jmp.start].translated = self.code[if_jmp.start].translated.replace("if", last_statement, 1)
            last_statement = "\t" + and_or_table[if_jmp.end]
            self.jump_done(if_jmp)

        if len(matched_ifs) > 1:
            self.code[last_if.start].translated += ")\n{"
        else:
            self.code[last_if.start].translated += "\n{"

        # Handle the else part if there is an else_jump
        else_jump = self.jump_table['Jump'].get(last_if.end, None)
        if else_jump and else_jump.start != else_jump.end:
            self.code[else_jump.start].translated += "\n}\nelse\n{"
            self.close_section(else_jump.start, else_jump.end)
            self.jump_done(else_jump)
        else:
            self.close_section(last_if.start, last_if.end)

        return True

    def handle_if(self, jmp):
        if self.handle_nullish_coalesced_false_branch(jmp):
            return
        if self.handle_switch(jmp):
            return
        self.handle_if_statement(jmp)

    def handle_jump(self, jmp):
        if jmp.start == jmp.end or self.get_relative_offset(jmp.start, 1) == jmp.end:
            return True
        # print("Warning unknown jump", jmp.__dict__, "in function", self.function_name)

    def remove_if_js_receiver(self):
        exc_ends = [exc.end for exc in self.jump_table["Exception"].values()]
        for jmp in list(self.jump_table["IfJSReceiver"].values()):
            # Do not wipe past an enclosing try block's exit jump / catch handler
            # (V8's for..of iterator cleanup jumps over both ThrowIteratorResultNotAnObject
            # and the catch handler).
            stop_at = jmp.end
            crossing = [e for e in exc_ends if jmp.start < e <= jmp.end]
            if crossing:
                stop_at = self.get_relative_offset(min(crossing), -1)

            # Clear code within the jump range
            idx = jmp.start
            while idx != stop_at:
                self.code[idx].translated = ""
                idx = self.get_relative_offset(idx, 1)

                # Mark Jumps in the current jump range as done
                for table in self.jump_table.values():
                    if idx in table:
                        self.jump_done(table[idx])

            self.code[idx].translated = ""
            self.jump_done(jmp)

        return True

    def expand_code_list(self):
        self.code_list.insert(0, CodeLine(translated="{"))
        i = 0
        while i < len(self.code_list):
            lines = self.code_list[i].translated.split('\n')
            if len(lines) > 1:
                self.code_list[i].translated = lines[0]
                for line in lines[1:]:
                    if not line:
                        continue
                    self.code_list.insert(i + 1, CodeLine(translated=line))
                    i += 1
            i += 1
        self.code_list.append(CodeLine(translated="}"))

    def convert(self):
        jump_type_handle = {"Loop": self.handle_loop,
                            "Exception": self.handle_exception,
                            "IntSwitch": self.handle_int_switch,
                            "If": self.handle_if,
                            "Jump": self.handle_jump}

        jump_list = self.get_all_jump_list()
        self.remove_if_js_receiver()

        for jmp in jump_list:
            if jmp.done:
                continue
            jump_type_handle.get(jmp.type, lambda x: print("unsupported logic for jump type", x.__dict__, "if function", self.function_name))(jmp)
        self.expand_code_list()


def convert_jumps_to_logical_flow(name, code, jump_table):
    JumpBlocks(name, code, jump_table).convert()
