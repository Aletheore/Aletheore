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


def unparsed_http_verbs(root):
    """Verb imports to trust in a tree-sitter tree of source `ast` could not parse.

    There is no scope to resolve here, so a name counts only when one import
    binds it and every other mention of it in the file is a call to it.
    """
    bound, mentions, calls = defaultdict(list), defaultdict(int), defaultdict(list)
    stack = [root]
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type == 'wildcard_import':
            return {}
        if node.type == 'import_from_statement':
            module = node.child_by_field_name('module_name')
            library = module.text.decode('utf-8', 'replace') if module is not None else None
            for item in node.children_by_field_name('name'):
                aliased = item.type == 'aliased_import'
                original, alias = (item.child_by_field_name('name'), item.child_by_field_name('alias')) if aliased else (item, item)
                if original is None or alias is None or library not in CONSTRUCTORS:
                    continue
                verb = original.text.decode('utf-8', 'replace')
                if verb in (VERBS if library != 'aiohttp' else {'request'}):
                    bound[alias.text.decode('utf-8', 'replace')].append((library, verb))
        if node.type != 'identifier' or node.parent is None:
            continue
        parent = node.parent
        # `cache.get` and `f(get=1)` mention the word, not the imported name.
        if ((parent.type == 'attribute' and parent.child_by_field_name('attribute') == node) or
                (parent.type == 'keyword_argument' and parent.child_by_field_name('name') == node)):
            continue
        name = node.text.decode('utf-8', 'replace')
        mentions[name] += 1
        if parent.type == 'call' and parent.child_by_field_name('function') == node:
            calls[name].append(node)
    return {tuple(node.start_point): values[0] for name, values in bound.items()
            if len(values) == 1 and mentions[name] == 1 + len(calls[name]) for node in calls[name]}


_FUNCTIONS = {'function_definition', 'lambda'}
_BINDERS = {'assignment': 'left', 'augmented_assignment': 'left', 'for_statement': 'left',
            'for_in_clause': 'left', 'named_expression': 'name', 'as_pattern': 'alias'}


def _names(node):
    """Bare names a binding target binds; `a.b = x` and `a[b] = x` bind none."""
    if node is None or node.type in {'attribute', 'subscript'}:
        return
    if node.type == 'identifier':
        yield node.text.decode('utf-8', 'replace')
    for child in node.named_children:
        yield from _names(child)


def _local_names(function):
    names, shared = set(), set()
    stack = [function.child_by_field_name('parameters'), function.child_by_field_name('body')]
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
        if node.type in {'global_statement', 'nonlocal_statement'}:
            shared.update(n.text.decode('utf-8', 'replace') for n in node.named_children)
        if node.type in _BINDERS:
            names.update(_names(node.child_by_field_name(_BINDERS[node.type])))
        if node.type not in _FUNCTIONS | {'class_definition'}:
            stack.extend(node.named_children)
    return names - shared


def binding_scope(node, name, cache):
    """Start byte of the function or class body whose `name` is in view at `node`, else -1."""
    in_function = False
    while node is not None:
        # A class namespace is visible to its own body, never to its methods.
        if node.type == 'class_definition' and not in_function:
            if node.start_byte not in cache:
                cache[node.start_byte] = _local_names(node)
            if name in cache[node.start_byte]:
                return node.start_byte
            in_function = True
        if node.type in _FUNCTIONS:
            in_function = True
            if node.start_byte not in cache:
                cache[node.start_byte] = _local_names(node)
            if name in cache[node.start_byte]:
                return node.start_byte
        node = node.parent
    return -1
