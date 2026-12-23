"""C++: C's rules plus classes, `throw`/`catch` and `this->field`."""
from __future__ import annotations

import re

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, register
from .c import EXIT_CALL, function_name

SPEC = register(LanguageSpec(
    name="cpp",
    suffixes=(".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".c++", ".h++"),
    language_for=lambda path: _g.CPP_LANGUAGE,
    function_nodes=frozenset({"function_definition"}),
    class_nodes=frozenset({"class_specifier", "struct_specifier"}),
    call_nodes=frozenset({"call_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset({"throw_statement"}),
    branch_nodes=frozenset({"if_statement"}),
    exit_nodes=frozenset({"return_statement", "throw_statement", "continue_statement", "break_statement", "goto_statement"}),
    catch_nodes=frozenset({"catch_clause"}),
    assign_nodes=frozenset({"assignment_expression"}),
    decorators=lambda node, src: (),
    function_name=function_name,
    status_literals=re.compile(r"(?!)"),
    exit_call=EXIT_CALL,
    case_nodes=frozenset({"case_statement"}),
    self_names=frozenset({"this"}),
    field_nodes=frozenset({"field_expression"}),
))
