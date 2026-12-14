"""
Utilidades de parsing de firmas, parámetros y anotaciones para lenguajes tipo C/Algol.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import List, Optional, Tuple

from analyzer.models import CodeSmell

CONTROL_NAMES = frozenset({
    "if", "for", "while", "switch", "catch", "return",
    "sizeof", "new", "throw", "else", "super", "this", "synchronized",
})

SPRING_BEAN_ANNOTATIONS = (
    "@Service", "@Component", "@RestController", "@Controller", "@Repository",
)

COMMENT_INLINE_REGEX = re.compile(r"//.*$")
STRING_LITERAL_REGEX = re.compile(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`)')
INLINE_ANNOTATION_REGEX = re.compile(r"@[A-Za-z_]\w*(?:\([^)]*\))?\s*")
JS_FUNCTION_REGEX = re.compile(
    r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([a-zA-Z_]\w*)\s*\((.*)\)\s*\{?$"
)
JS_ARROW_REGEX = re.compile(
    r"^(?:export\s+(?:default\s+)?)?(?:const|let|var)\s+([a-zA-Z_]\w*)\s*=\s*"
    r"(?:async\s*)?(?:\((.*)\)|([a-zA-Z_]\w*))\s*=>\s*(.*)$"
)
GO_FUNC_REGEX = re.compile(
    r"^func\s+(?:\([^)]+\)\s*)?([a-zA-Z_]\w*)\s*\((.*)\)\s*(?:[^{]*)\{$"
)
TYPED_METHOD_REGEX = re.compile(
    r"^(?:(?:public|private|protected|static|final|synchronized|abstract|default|override|virtual|async)\s+)*"
    r"(?:[\w.$]+(?:<[^(){};]+>)?(?:\[\])*)\s+([a-zA-Z_]\w*)\s*\((.*)\)\s*(?:throws\s+[\w.,\s]+)?\{$"
)
UNTYPED_METHOD_REGEX = re.compile(
    r"^(?:(?:public|private|protected|static|async)\s+)*"
    r"([a-zA-Z_]\w*)\s*\((.*)\)\s*(?:throws\s+[\w.,\s]+)?\{$"
)
ARROW_CONTINUATION_ENDINGS: Tuple[str, ...] = (
    "(", "?", ":", "&&", "||", "+", "-", ",", "=", "=>",
)
NON_DECL_PREFIXES: Tuple[str, ...] = ("return ", "throw ", "new ", "else ")
ARROW_SINGLE_PARAM_GROUP: int = 3
ARROW_TAIL_GROUP: int = 4


@dataclass(frozen=True)
class ParsedSignature:
    """Resultado estructurado de una firma de función o método."""

    name: str
    params: List[str]
    is_destructured_props: bool = False
    is_arrow_expression: bool = False
    arrow_body_tail: str = ""


JSX_EXTENSIONS = frozenset({".jsx", ".tsx"})


@dataclass
class LexicalContext:
    """Estado del escáner léxico para un archivo poliglota."""

    file_path: Path
    smells: List[CodeSmell] = field(default_factory=list)
    line_num: int = 0
    clean_line: str = ""
    brace_depth: int = 0
    paren_depth: int = 0
    in_block_comment: bool = False
    annotation_paren_depth: int = 0
    pending_spring_bean: bool = False
    pending_fn_lines: List[str] = field(default_factory=list)
    pending_fn_start: Optional[int] = None
    fn_start_line: Optional[int] = None
    fn_name: str = ""
    fn_base_depth: int = 0
    fn_base_paren_depth: int = 0
    fn_uses_braces: bool = True
    fn_opened_brace: bool = False
    fn_pending_arrow_body: bool = False
    class_start_line: Optional[int] = None
    class_name: str = ""
    class_base_depth: int = 0
    class_methods: int = 0
    class_is_record: bool = False
    class_is_spring_bean: bool = False

    @property
    def is_jsx(self) -> bool:
        return self.file_path.suffix.lower() in JSX_EXTENSIONS

    @property
    def is_java(self) -> bool:
        return self.file_path.suffix.lower() == ".java"

    @property
    def at_declaration_level(self) -> bool:
        if self.fn_start_line is not None:
            return False
        if self.class_start_line is None:
            return self.brace_depth == 0
        return self.brace_depth == self.class_base_depth + 1


def sanitize_code_line(raw_line: str) -> str:
    """Reemplaza literales de texto por marcador seguro y elimina comentarios //."""
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("//"):
        return ""
    no_strings = STRING_LITERAL_REGEX.sub(" __STR__ ", stripped)
    return COMMENT_INLINE_REGEX.sub("", no_strings).strip()


def update_block_comment_state(raw_line: str, in_block_comment: bool) -> Tuple[bool, bool]:
    """Gestiona comentarios de bloque /* ... */ y /** ... */. Retorna (omitir, nuevo_estado)."""
    stripped = raw_line.strip()
    if in_block_comment:
        return True, ("*/" not in stripped)
    if stripped.startswith("/*"):
        closes_inline = "*/" in stripped[2:]
        return True, not closes_inline
    return False, False


def is_spring_bean_annotation(clean_line: str) -> bool:
    """Detecta anotaciones de componentes Spring (@Service, @RestController, etc.)."""
    return any(clean_line.startswith(ann) for ann in SPRING_BEAN_ANNOTATIONS)


def _split_top_level(raw_text: str) -> List[str]:
    """Divide una cadena por comas respetando anidación de <>, (), [] y {}."""
    items: List[str] = []
    current: List[str] = []
    depth = 0
    for ch in raw_text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}" and depth > 0:
            depth -= 1
        if ch == "," and depth == 0:
            token = "".join(current).strip()
            if token:
                items.append(token)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        items.append(tail)
    return items


def parse_parameter_list(raw_params: str) -> Tuple[List[str], bool]:
    """Analiza parámetros de una firma, detectando props desestructuradas { ... } en React."""
    trimmed = raw_params.strip()
    if not trimmed:
        return [], False
    if trimmed.startswith("{") and trimmed.endswith("}"):
        inner = trimmed[1:-1].strip()
        return _split_top_level(inner), True
    return _split_top_level(trimmed), False


def _parse_arrow_signature(clean_line: str) -> Optional[ParsedSignature]:
    """Analiza declaraciones de arrow functions const fn = (...) => ..."""
    match = JS_ARROW_REGEX.match(clean_line)
    if not match:
        return None
    name = match.group(1)
    raw_params = match.group(2) if match.group(2) is not None else (match.group(ARROW_SINGLE_PARAM_GROUP) or "")
    tail = (match.group(ARROW_TAIL_GROUP) or "").strip()
    params, is_destructured = parse_parameter_list(raw_params)
    is_expr = bool(tail) and not tail.startswith("{")
    return ParsedSignature(
        name=name,
        params=params,
        is_destructured_props=is_destructured,
        is_arrow_expression=is_expr,
        arrow_body_tail=tail,
    )


def extract_function_signature(clean_header: str) -> Optional[ParsedSignature]:
    """Extrae firma de función/método JS, TS, Java, C#, C++ o Go."""
    if re.search(r"\brecord\b", clean_header):
        return None
    normalized = INLINE_ANNOTATION_REGEX.sub("", clean_header).strip()
    if normalized.startswith(NON_DECL_PREFIXES):
        return None

    if arrow_sig := _parse_arrow_signature(normalized):
        return arrow_sig

    for pattern in (JS_FUNCTION_REGEX, GO_FUNC_REGEX, TYPED_METHOD_REGEX, UNTYPED_METHOD_REGEX):
        match = pattern.match(normalized)
        if not match:
            continue
        name, raw_params = match.group(1), match.group(2) or ""
        if name in CONTROL_NAMES or "=>" in raw_params or "->" in raw_params:
            return None
        params, is_destructured = parse_parameter_list(raw_params)
        return ParsedSignature(name=name, params=params, is_destructured_props=is_destructured)
    return None


def arrow_expression_closes_on_line(tail: str, paren_delta: int) -> bool:
    """Determina si una arrow expression termina en la línea actual."""
    if tail.endswith(";"):
        return True
    if paren_delta > 0:
        return False
    return not tail.endswith(ARROW_CONTINUATION_ENDINGS)
