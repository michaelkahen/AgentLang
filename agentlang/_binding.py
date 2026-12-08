"""Resolve implicit helper loads without walking the full Python syntax tree."""

from types import CodeType


def code_names(code):
    """Include nested scopes and annotations compiled to separate code objects."""
    names = set(code.co_names)
    for value in code.co_consts:
        if isinstance(value, CodeType):
            names.update(code_names(value))
    return names


def needed_helpers(code, source, filename, candidates):
    if not candidates:
        return set()

    # Python's public scope API filters out attributes, local callbacks and
    # closure variables without depending on interpreter-specific opcodes.
    import symtable

    root = symtable.symtable(source, filename, 'exec')
    reads, shadowed = set(), set()
    pending = [root]
    while pending:
        scope = pending.pop()
        # get_type() returns a string through 3.12 and a string enum after that.
        is_class = scope.get_type() == 'class'
        for name in candidates.intersection(scope.get_identifiers()):
            symbol = scope.lookup(name)
            if symbol.is_global() or (is_class and symbol.is_local() and not symbol.is_free()):
                if symbol.is_referenced():
                    reads.add(name)
                if symbol.is_assigned() or symbol.is_imported():
                    shadowed.add(name)
        pending.extend(scope.get_children())

    ordered = reads & shadowed
    if ordered:
        import sys

        # Instruction names and control flow are interpreter-specific. With an
        # unknown layout keep possible fallbacks, rather than missing a helper.
        if sys.implementation.name != 'cpython' or not (3, 10) <= sys.version_info[:2] <= (3, 14):
            return reads
        reads = (reads - ordered) | _unbound_loads(code, ordered)
    return reads


def _unbound_loads(code, candidates):
    """Find reads not definitely preceded by a store, including across branches.

    Functions can run as soon as they are created. Only assume a module binding
    in a child if it was already established at creation and not subject to a
    static deletion. Calls, dynamic globals and exec are not analyzed.
    """
    import dis

    def instructions(child):
        return dis.Bytecode(child)

    def global_deletions(child, module=False):
        if not candidates.intersection(code_names(child)):
            return set()
        result = {op.argval for op in instructions(child)
                  if op.opname == 'DELETE_GLOBAL' or (module and op.opname == 'DELETE_NAME')}
        for value in child.co_consts:
            if isinstance(value, CodeType):
                result.update(global_deletions(value))
        return result

    deleted = global_deletions(code, module=True)
    needed = set()
    jumps = set(dis.hasjabs) | set(dis.hasjrel) | set(getattr(dis, 'hasjump', ()))

    def visit(child, inherited, module=False):
        if not candidates.intersection(code_names(child)):
            return
        bytecode = instructions(child)
        ops = list(bytecode)
        by_offset = {op.offset: i for i, op in enumerate(ops)}
        incoming, pending = {}, []
        # Track class-local bindings separately from global bindings. A LOAD_NAME
        # tries both, but a method (or class comprehension) does not see locals.
        def merge(index, local, glob):
            if index >= len(ops):
                return
            previous = incoming.get(index)
            state = (local, glob) if previous is None else (previous[0] & local, previous[1] & glob)
            if previous != state:
                incoming[index] = state
                pending.append(index)

        # CPython 3.11+ has out-of-line exception tables. Include an edge from
        # each reachable instruction in a protected range: an import can fail
        # before its store, and a handler can continue into the ordinary flow.
        handlers = [[] for _ in ops]
        for entry in getattr(bytecode, 'exception_entries', ()):
            target = by_offset[entry.target]
            for index in range(by_offset[entry.start], by_offset.get(entry.end, len(ops))):
                handlers[index].append(target)

        merge(0, set(), inherited)
        while pending:
            index = pending.pop()
            op = ops[index]
            local, glob = incoming[index]
            for target in handlers[index]:
                merge(target, local, glob)
            kind, name = op.opname, op.argval
            if kind in {'STORE_NAME', 'DELETE_NAME', 'STORE_GLOBAL', 'DELETE_GLOBAL'} and name in candidates:
                if kind.endswith('_GLOBAL') or module:
                    glob = glob | {name} if kind.startswith('STORE') else glob - {name}
                else:
                    local = local | {name} if kind.startswith('STORE') else local - {name}
            if op.opcode in jumps and op.argval in by_offset:
                merge(by_offset[op.argval], local, glob)
            if kind not in {'RETURN_VALUE', 'RETURN_CONST', 'RAISE_VARARGS', 'RERAISE', 'INTERPRETER_EXIT',
                            'JUMP', 'JUMP_ABSOLUTE', 'JUMP_FORWARD', 'JUMP_BACKWARD', 'JUMP_BACKWARD_NO_INTERRUPT'}:
                merge(index + 1, local, glob)

        seen_children = set()
        for index, (local, glob) in incoming.items():
            op = ops[index]
            kind, name = op.opname, op.argval
            if (kind in {'LOAD_GLOBAL', 'LOAD_NAME', 'LOAD_FROM_DICT_OR_GLOBALS'} and name in candidates
                    and name not in glob and not (kind == 'LOAD_NAME' and name in local)):
                needed.add(name)
            if kind == 'LOAD_CONST' and isinstance(name, CodeType):
                seen_children.add(name)
                visit(name, glob - deleted)
        # Some versions create lazy annotation scopes without LOAD_CONST.
        for value in child.co_consts:
            if isinstance(value, CodeType) and value not in seen_children:
                visit(value, set())

    visit(code, set(), module=True)
    return needed
