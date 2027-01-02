"""Conservative lexical resolution of directly imported Python HTTP names.

This is intentionally not control-flow analysis: multiple bindings in one
scope are ambiguous, even when a particular execution order might resolve
them. Attribute and subscript stores do not bind their component names.
"""
from __future__ import annotations

import ast
from collections import defaultdict

CONSTRUCTORS = {'requests': {'Session', 'session'}, 'httpx': {'Client', 'AsyncClient'},
                'aiohttp': {'ClientSession'}}
VERBS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'request'}


class _Scope:
    def __init__(self, parent=None, kind='module'):
        self.parent = parent
        self.kind = kind
        self.bindings = defaultdict(set)
        self.globals = set()
        self.nonlocals = set()
        self.star_import = False

    def enclosing(self):
        # Class namespaces are not enclosing lexical scopes of methods,
        # nested classes or comprehensions.
        scope = self.parent
        while scope is not None and scope.kind == 'class':
            scope = scope.parent
        return scope

    def resolve(self, name):
        if self.star_import:
            return None
        if name in self.globals:
            scope = self
            while scope.parent is not None:
                scope = scope.parent
            return scope.resolve(name) if scope is not self else None
        if name in self.nonlocals:
            scope = self.enclosing()
            while scope is not None and scope.kind != 'module':
                if name in scope.bindings:
                    return scope.resolve(name)
                scope = scope.enclosing()
            return None
        if name in self.bindings:
            candidates = self.bindings[name]
            return next(iter(candidates)) if len(candidates) == 1 else None
        scope = self.enclosing()
        return scope.resolve(name) if scope is not None else None


class _Imports(ast.NodeVisitor):
    def __init__(self):
        self.scope = _Scope()
        self.scopes = [self.scope]
        self.references = []
        self.forward_annotations = []

    def _bind(self, name, value=None):
        if name is not None:
            self.scope.bindings[name].add(value)

    def _enter(self, kind):
        self.scope = _Scope(self.scope, kind)
        self.scopes.append(self.scope)

    def _leave(self):
        self.scope = self.scope.parent

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.references.append((node, self.scope))
        else:
            self._bind(node.id)

    def visit_Import(self, node):
        for item in node.names:
            self._bind(item.asname or item.name.split('.')[0])

    def visit_ImportFrom(self, node):
        library = node.module if not node.level else None
        for item in node.names:
            if item.name == '*':
                self.scope.star_import = True
                continue
            supported = library in CONSTRUCTORS and (
                item.name in CONSTRUCTORS[library] or
                item.name in (VERBS if library != 'aiohttp' else {'request'}))
            self._bind(item.asname or item.name, (library, item.name) if supported else None)

    def visit_Global(self, node):
        if self.scope.kind != 'module':
            self.scope.globals.update(node.names)

    def visit_Nonlocal(self, node):
        self.scope.nonlocals.update(node.names)

    def visit_ExceptHandler(self, node):
        self._bind(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        self._bind(node.name)
        self.generic_visit(node)

    def visit_MatchStar(self, node):
        self._bind(node.name)

    def visit_MatchMapping(self, node):
        self._bind(node.rest)
        self.generic_visit(node)

    def _arguments(self, args):
        return [*args.posonlyargs, *args.args, *args.kwonlyargs,
                *([args.vararg] if args.vararg else []),
                *([args.kwarg] if args.kwarg else [])]

    def _visit_function(self, node):
        args = self._arguments(node.args)
        # Defaults, decorators and annotations evaluate outside the body.
        for arg in args:
            if arg.annotation is not None:
                self.forward_annotations.extend(
                    (part, self.scope) for part in ast.walk(arg.annotation)
                    if isinstance(part, ast.Constant) and isinstance(part.value, str))
        for expr in [*node.args.defaults, *node.args.kw_defaults,
                     *(arg.annotation for arg in args),
                     *getattr(node, 'decorator_list', []), getattr(node, 'returns', None)]:
            if expr is not None:
                self.visit(expr)
        if not isinstance(node, ast.Lambda):
            self._bind(node.name)
        self._enter('function')
        for arg in args:
            self._bind(arg.arg)
        for param in getattr(node, 'type_params', []):
            self._bind(param.name)
        for expr in node.body if isinstance(node.body, list) else [node.body]:
            self.visit(expr)
        self._leave()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _visit_function

    def visit_ClassDef(self, node):
        for expr in [*node.bases, *node.keywords, *node.decorator_list]:
            self.visit(expr)
        self._bind(node.name)
        self._enter('class')
        for param in getattr(node, 'type_params', []):
            self._bind(param.name)
        for stmt in node.body:
            self.visit(stmt)
        self._leave()

    def _visit_comprehension(self, node):
        # Only the first iterable is evaluated in the surrounding scope.
        self.visit(node.generators[0].iter)
        self._enter('comprehension')
        for index, generator in enumerate(node.generators):
            if index:
                self.visit(generator.iter)
            self.visit(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        for expr in ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]):
            self.visit(expr)
        self._leave()

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _visit_comprehension

    def visit_NamedExpr(self, node):
        self.visit(node.value)
        scope = self.scope
        while scope.kind == 'comprehension':
            scope = scope.parent
        scope.bindings[node.target.id].add(None)

    def resolved(self):
        # A write through global/nonlocal can change an enclosing binding.
        # Do not guess which call executes before that write.
        for scope in self.scopes:
            for name in scope.bindings.keys() & (scope.globals | scope.nonlocals):
                target = scope.enclosing()
                while target is not None:
                    if (name in scope.globals and target.kind == 'module') or (
                            name in scope.nonlocals and name in target.bindings and target.kind != 'module'):
                        target.bindings[name].add(None)
                        break
                    target = target.enclosing()
        result = {}
        for node, scope in self.references:
            value = scope.resolve(node.id)
            if value is not None:
                # Both AST and tree-sitter use UTF-8 byte columns.
                result[(node.lineno - 1, node.col_offset)] = value
        for node, scope in self.forward_annotations:
            try:
                annotation = ast.parse(node.value, mode='eval')
            except (SyntaxError, ValueError, RecursionError):
                continue
            if any(isinstance(part, ast.Name) and
                   scope.resolve(part.id) in {('httpx', 'Client'), ('httpx', 'AsyncClient')}
                   for part in ast.walk(annotation)):
                # Mark only the annotation string, not arbitrary string literals.
                result[(node.lineno - 1, node.col_offset)] = ('httpx', 'Client')
        return result


def direct_http_imports(source):
    """Map name-reference coordinates to (library, imported name)."""
    try:
        tree = ast.parse(source.decode('utf-8-sig'))
        visitor = _Imports()
        visitor.visit(tree)
        result = visitor.resolved()
        if source.startswith(b'\xef\xbb\xbf'):
            return {(row, column + (3 if row == 0 else 0)): value
                    for (row, column), value in result.items()}
        return result
    except (SyntaxError, UnicodeError, RecursionError, ValueError):
        # Keep the tolerant tree-sitter scan running for incomplete source.
        return {}


_FUNCTIONS = {'function_definition', 'lambda'}
_COMPREHENSIONS = {'list_comprehension', 'set_comprehension', 'dictionary_comprehension', 'generator_expression'}
_BINDERS = {'assignment': 'left', 'augmented_assignment': 'left', 'for_statement': 'left',
            'named_expression': 'name', 'as_pattern': 'alias'}


def _names(node):
    """Bare names a binding target binds; `a.b = x` and `a[b] = x` bind none."""
    if node is None or node.type in {'attribute', 'subscript'}:
        return
    if node.type == 'identifier':
        yield node.text.decode('utf-8', 'replace')
    for child in node.named_children:
        yield from _names(child)


def _case_names(clause):
    """Yield the names captured by the patterns of a case clause, none when they do not parse."""
    stack = [child for child in clause.children if child.type == 'case_pattern']
    if any(child.is_error or child.is_missing for child in clause.children) or any(p.has_error for p in stack):
        return
    while stack:
        node = stack.pop()
        children = [child for child in node.named_children if not child.is_extra]
        target = None
        if node.type in {'dotted_name', 'splat_pattern'}:
            if len(children) == 1 and children[0].type == 'identifier':
                target = children[0]
        else:
            if node.type in {'class_pattern', 'keyword_pattern'}:
                children = children[1:]
            elif node.type == 'dict_pattern':  # a bare name is not a valid key
                children = [child for child in children if child.type in {'case_pattern', 'splat_pattern'}]
            elif node.type == 'as_pattern' and children and children[-1].type == 'identifier':
                target = children.pop()
            stack.extend(children)
        if target is not None and target.text != b'_':
            yield target.text.decode('utf-8', 'replace')


def _scope_key(node):
    """Cache key distinguishing scopes that share a start byte (e.g. module and first def)."""
    return (node.type, node.start_byte, node.end_byte)


def _scope_decls(scope, captures=False):
    """Collect (raw_names, globals_set, nonlocals_set) directly bound in `scope`.

    Names captured by `case` patterns are included only with `captures`.
    """
    names, globals_set, nonlocals_set = set(), set(), set()
    stack = [scope] if scope.type == 'module' else [
        scope.child_by_field_name('parameters'),
        scope.child_by_field_name('body'),
    ]
    while stack:
        node = stack.pop()
        if node is None:
            continue
        if node.type in {'parameters', 'lambda_parameters'}:
            for param in node.named_children:
                target = param.child_by_field_name('name')
                if target is None:
                    target = param.named_children[0] if param.type == 'typed_parameter' else param
                names.update(_names(target))
            continue
        if captures and node.type == 'case_clause':
            names.update(_case_names(node))
        if node.type == 'global_statement':
            globals_set.update(n.text.decode('utf-8', 'replace') for n in node.named_children)
        elif node.type == 'nonlocal_statement':
            nonlocals_set.update(n.text.decode('utf-8', 'replace') for n in node.named_children)
        if node.type in {'function_definition', 'class_definition'}:
            names.update(_names(node.child_by_field_name('name')))
        if node.type in _BINDERS:
            names.update(_names(node.child_by_field_name(_BINDERS[node.type])))
        if node.type not in _FUNCTIONS | {'class_definition'}:
            stack.extend(node.named_children)
    return names, globals_set, nonlocals_set


def _local_names(function, captures=False):
    names, globals_set, nonlocals_set = _scope_decls(function, captures)
    return names - (globals_set | nonlocals_set)


def _scope_imports(scope):
    """Return (bindings, has_star) for imports directly in `scope`."""
    bindings, has_star = defaultdict(set), False
    start = scope if scope.type == 'module' else scope.child_by_field_name('body')
    stack = [start]
    while stack:
        node = stack.pop()
        if node is None:
            continue
        if node.type == 'import_statement':
            for item in node.named_children:
                if item.type == 'aliased_import':
                    alias = item.child_by_field_name('alias')
                    original = item.child_by_field_name('name')
                    target = alias if alias is not None else original
                    if target is not None:
                        text = target.text.decode('utf-8', 'replace')
                        bindings[text if alias is not None else text.split('.')[0]].add(None)
                elif item.type == 'dotted_name':
                    bindings[item.text.decode('utf-8', 'replace').split('.')[0]].add(None)
            continue
        if node.type == 'import_from_statement':
            module_node = node.child_by_field_name('module_name')
            library = module_node.text.decode('utf-8', 'replace') if module_node is not None else None
            for item in node.named_children:
                if item == module_node:
                    continue
                if item.type == 'wildcard_import':
                    has_star = True
                    continue
                if item.type == 'aliased_import':
                    original = item.child_by_field_name('name')
                    alias = item.child_by_field_name('alias')
                elif item.type == 'dotted_name':
                    original, alias = item, None
                else:
                    continue
                if original is None:
                    continue
                orig_name = original.text.decode('utf-8', 'replace')
                bound = alias.text.decode('utf-8', 'replace') if alias is not None else orig_name
                supported = library in CONSTRUCTORS and orig_name in CONSTRUCTORS[library]
                bindings[bound].add((library, orig_name) if supported else None)
            continue
        if node.type not in _FUNCTIONS | {'class_definition'}:
            stack.extend(node.named_children)
    return bindings, has_star


def _module_global_writes(module):
    """Names declared `global` and assigned or imported in any nested scope."""
    written = set()
    stack = list(module.named_children)
    while stack:
        node = stack.pop()
        if node.type in _FUNCTIONS | {'class_definition'}:
            raw_names, globals_set, _ = _scope_decls(node, captures=True)
            if globals_set:
                imports, _ = _scope_imports(node)
                written.update(globals_set & (raw_names | imports.keys()))
        stack.extend(node.named_children)
    return written


def fallback_constructor(node, name, cache, import_cache):
    """Resolve a directly imported HTTP constructor in enclosing scopes when parsing failed."""
    in_function = False
    child = grandchild = None
    while node is not None:
        key = _scope_key(node)
        is_class = node.type == 'class_definition' and not in_function and child == node.child_by_field_name('body')
        is_func = node.type in _FUNCTIONS and child == node.child_by_field_name('body')
        is_module = node.type == 'module'
        if is_class or is_func or is_module:
            names_key = ('names', key)
            if names_key not in import_cache:
                import_cache[names_key] = _local_names(node, captures=True)
            if name in import_cache[names_key]:
                return None
            if not is_module:
                glob_key = ('globals', key)
                if glob_key not in import_cache:
                    _, import_cache[glob_key], _ = _scope_decls(node)
                if name in import_cache[glob_key]:
                    while node.parent is not None:
                        node = node.parent
                    child = grandchild = None
                    in_function = False
                    continue
            imp_key = ('imports', key)
            if imp_key not in import_cache:
                import_cache[imp_key] = _scope_imports(node)
            imports, has_star = import_cache[imp_key]
            if has_star:
                return None
            candidates = imports.get(name)
            if candidates:
                if is_module:
                    gw_key = ('global_writes', key)
                    if gw_key not in import_cache:
                        import_cache[gw_key] = _module_global_writes(node)
                    if name in import_cache[gw_key]:
                        return None
                return next(iter(candidates)) if len(candidates) == 1 else None
            if is_class or is_func:
                in_function = True
        if node.type in _COMPREHENSIONS:
            clauses = [c for c in node.named_children if c.type == 'for_in_clause']
            if not (clauses and child == clauses[0] and grandchild == clauses[0].child_by_field_name('right')):
                in_function = True
                if key not in cache:
                    cache[key] = {n for c in clauses for n in _names(c.child_by_field_name('left'))}
                if name in cache[key]:
                    return None
        grandchild, child = child, node
        node = node.parent
    return None


def binding_scope(node, name, cache):
    """Start byte of the function, class body or comprehension whose `name` is in view at `node`, else -1."""
    in_function = False
    child = grandchild = None
    while node is not None:
        key = _scope_key(node)
        # A class namespace is visible to its own body, never to its methods.
        if node.type == 'class_definition' and not in_function and child == node.child_by_field_name('body'):
            if key not in cache:
                cache[key] = _local_names(node)
            if name in cache[key]:
                return node.start_byte
            in_function = True
        if node.type in _FUNCTIONS and child == node.child_by_field_name('body'):
            in_function = True
            if key not in cache:
                cache[key] = _local_names(node)
            if name in cache[key]:
                return node.start_byte
        # A comprehension has its own variables and cannot see a class namespace either, except
        # from its outermost iterable, which the surrounding scope evaluates.
        if node.type in _COMPREHENSIONS:
            clauses = [c for c in node.named_children if c.type == 'for_in_clause']
            if not (clauses and child == clauses[0] and grandchild == clauses[0].child_by_field_name('right')):
                in_function = True
                if key not in cache:
                    cache[key] = {n for c in clauses for n in _names(c.child_by_field_name('left'))}
                if name in cache[key]:
                    return node.start_byte
        grandchild, child = child, node
        node = node.parent
    return -1
