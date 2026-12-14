"""
Analizador léxico y heurístico para lenguajes tipo C/Algol (JS, JSX, TS, Java, C#, C++, Go).
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import List, Optional

from analyzer.constants import (
    ALLOWED_NUMERIC_LITERALS,
    CRITICAL_MULTIPLIER,
    CRITICAL_NESTING_OFFSET,
    DEFAULT_MAX_DESTRUCTURED_PROPS,
    DEFAULT_MAX_LINE_CLASS_JAVA,
    DEFAULT_MAX_LINE_JSX_FUNC,
    DEFAULT_MAX_METHODS_CLASS_JAVA,
    HIGH_PARAM_OFFSET,
    MIN_COMPLEX_BOOL_OPS,
)
from analyzer.models import AnalysisConfig, CodeSmell, Severity, SmellType
from analyzer.polyglot_signatures import (
    LexicalContext,
    ParsedSignature,
    arrow_expression_closes_on_line,
    extract_function_signature,
    is_spring_bean_annotation,
    sanitize_code_line,
    update_block_comment_state,
)
from analyzer.python_analyzer import check_file_level_smells

CLASS_SIGNATURE_REGEX = re.compile(r"\bclass\s+([a-zA-Z_]\w*)")
RECORD_SIGNATURE_REGEX = re.compile(r"\brecord\s+([a-zA-Z_]\w*)")
CONTROL_KEYWORD_REGEX = re.compile(r"\b(if|for|while|switch|catch)\s*\(")
CONDITION_EXPR_REGEX = re.compile(r"\b(?:if|while)\s*\((.*?)\)")
LOGICAL_OP_REGEX = re.compile(r"&&|\|\|")
NUMERIC_LITERAL_REGEX = re.compile(r"(?<![a-zA-Z0-9_\$])(\d+(?:\.\d+)?)(?![a-zA-Z0-9_\$])")
JAVA_CONST_DECL_REGEX = re.compile(r"\b(?:static\s+final|final\s+static|static\s+readonly|#define)\b")
JS_UPPER_CONST_REGEX = re.compile(r"\b(?:export\s+)?const\s+[A-Z][A-Z0-9_]*\s*=")
UPPER_ASSIGN_REGEX = re.compile(r"\b[A-Z][A-Z0-9_]+\s*=")
TOP_DECL_PREFIXES = ("export ", "function ", "async function ", "const ", "let ", "var ", "class ")


def _detect_magic_number(ctx: LexicalContext) -> Optional[CodeSmell]:
    """Detecta literales numéricos sin nombrar excluyendo constantes y anotaciones."""
    line = ctx.clean_line
    if JAVA_CONST_DECL_REGEX.search(line) or JS_UPPER_CONST_REGEX.search(line) or UPPER_ASSIGN_REGEX.search(line):
        return None
    for match in NUMERIC_LITERAL_REGEX.finditer(line):
        raw_val = match.group(1)
        val = float(raw_val) if "." in raw_val else int(raw_val)
        if val in ALLOWED_NUMERIC_LITERALS:
            continue
        return CodeSmell(
            file_path=ctx.file_path, line=ctx.line_num, smell_type=SmellType.MAGIC_NUMBER,
            severity=Severity.MEDIA,
            diagnosis=f"Número mágico literal '{val}' en lógica ejecutable.",
            suggestion=f"Extraer '{val}' a una constante con nombre descriptivo en MAYÚSCULAS.",
        )
    return None


def _check_complex_condition(ctx: LexicalContext) -> None:
    """Evalúa condiciones booleanas encadenadas con && o || en sentencias de control."""
    cond_match = CONDITION_EXPR_REGEX.search(ctx.clean_line)
    if not cond_match:
        return
    op_count = len(LOGICAL_OP_REGEX.findall(cond_match.group(1)))
    if op_count >= MIN_COMPLEX_BOOL_OPS:
        ctx.smells.append(CodeSmell(
            file_path=ctx.file_path, line=ctx.line_num, smell_type=SmellType.COMPLEX_CONDITION,
            severity=Severity.ALTA,
            diagnosis=f"Condición booleana compleja con {op_count} operadores lógicos encadenados.",
            suggestion="Extraer subcondiciones a variables explicativas booleanas intermedias.",
        ))


def _update_annotation_state(ctx: LexicalContext) -> bool:
    """Actualiza estado de anotaciones @Min/@Size/@Service y retorna si la línea es anotación."""
    in_ann = ctx.annotation_paren_depth > 0 or ctx.clean_line.startswith("@")
    if ctx.clean_line.startswith("@") and is_spring_bean_annotation(ctx.clean_line):
        ctx.pending_spring_bean = True
    if in_ann:
        delta = ctx.clean_line.count("(") - ctx.clean_line.count(")")
        ctx.annotation_paren_depth = max(0, ctx.annotation_paren_depth + delta)
    return in_ann


def _try_enter_class_or_record(ctx: LexicalContext) -> None:
    """Registra la entrada a una clase o record Java/JS/TS/C#."""
    if ctx.class_start_line is not None:
        return
    record_match = RECORD_SIGNATURE_REGEX.search(ctx.clean_line)
    match = record_match or CLASS_SIGNATURE_REGEX.search(ctx.clean_line)
    if not match:
        return
    ctx.class_start_line = ctx.line_num
    ctx.class_name = match.group(1)
    ctx.class_base_depth = ctx.brace_depth
    ctx.class_methods = 0
    ctx.class_is_record = bool(record_match)
    ctx.class_is_spring_bean = ctx.pending_spring_bean
    ctx.pending_spring_bean = False


def _looks_like_multiline_fn_header(line: str) -> bool:
    """Detecta encabezados de métodos Java/JS multilínea pendientes de cierre ') {'."""
    if any(tok in line for tok in ("=", ";", "{")) or line.startswith("@"):
        return False
    if CONTROL_KEYWORD_REGEX.search(line) or RECORD_SIGNATURE_REGEX.search(line):
        return False
    return "(" in line and line.count("(") > line.count(")")


def _check_control_nesting(ctx: LexicalContext, max_nesting: int) -> None:
    """Detecta bloques de control anidados por encima del límite configurado."""
    if not CONTROL_KEYWORD_REGEX.search(ctx.clean_line):
        return
    base = ctx.fn_base_depth if ctx.fn_start_line is not None else 0
    nesting = ctx.brace_depth - base
    if nesting > max_nesting:
        sev = Severity.CRITICA if nesting >= max_nesting + CRITICAL_NESTING_OFFSET else Severity.ALTA
        ctx.smells.append(CodeSmell(
            file_path=ctx.file_path, line=ctx.line_num, smell_type=SmellType.DEEP_NESTING,
            severity=sev,
            diagnosis=f"Estructura de control alcanza nivel de anidación {nesting} (límite: {max_nesting}).",
            suggestion="Aplicar 'Guard Clauses' (retornos tempranos) o descomponer ramas anidadas.",
        ))


class PolyglotHeuristicAnalyzer:
    """Analizador heurístico con soporte para React JSX, Java/Spring records y arrow functions."""

    def __init__(self, config: AnalysisConfig) -> None:
        self.config = config

    def analyze(self, file_path: Path, content: str) -> List[CodeSmell]:
        lines = content.splitlines()
        initial_smells = check_file_level_smells(file_path, lines, self.config.max_line_file)
        ctx = LexicalContext(file_path=file_path, smells=initial_smells)

        for line_num, raw_line in enumerate(lines, start=1):
            skip_block, ctx.in_block_comment = update_block_comment_state(raw_line, ctx.in_block_comment)
            if skip_block:
                continue
            clean_line = sanitize_code_line(raw_line)
            if not clean_line:
                continue
            ctx.line_num = line_num
            ctx.clean_line = clean_line
            self._inspect_line(ctx)

        return ctx.smells

    def _inspect_line(self, ctx: LexicalContext) -> None:
        if ctx.fn_pending_arrow_body:
            ctx.fn_pending_arrow_body = False
            ctx.fn_uses_braces = ctx.clean_line.startswith("{")
        self._close_arrow_if_new_declaration(ctx)
        was_in_ann = _update_annotation_state(ctx)
        _check_complex_condition(ctx)
        if not was_in_ann and (magic := _detect_magic_number(ctx)):
            ctx.smells.append(magic)
        if not was_in_ann or "{" in ctx.clean_line:
            self._check_scope_entries(ctx)
        _check_control_nesting(ctx, self.config.max_nesting)
        self._update_delimiters_and_closures(ctx)

    def _close_arrow_if_new_declaration(self, ctx: LexicalContext) -> None:
        if ctx.fn_start_line is None or ctx.fn_uses_braces:
            return
        if ctx.brace_depth == ctx.fn_base_depth and ctx.clean_line.startswith(TOP_DECL_PREFIXES):
            self._close_function_scope(ctx, end_line=ctx.line_num - 1)

    def _check_scope_entries(self, ctx: LexicalContext) -> None:
        _try_enter_class_or_record(ctx)
        if not ctx.at_declaration_level:
            return
        if sig := self._resolve_function_signature(ctx):
            self._enter_function_scope(ctx, sig)

    def _resolve_function_signature(self, ctx: LexicalContext) -> Optional[ParsedSignature]:
        if ctx.pending_fn_lines:
            ctx.pending_fn_lines.append(ctx.clean_line)
            if ctx.clean_line.endswith(";"):
                ctx.pending_fn_lines.clear()
                ctx.pending_fn_start = None
                return None
            if ctx.clean_line.endswith("{"):
                joined = " ".join(ctx.pending_fn_lines)
                ctx.pending_fn_lines.clear()
                return extract_function_signature(joined)
            return None

        if sig := extract_function_signature(ctx.clean_line):
            ctx.pending_fn_start = ctx.line_num
            return sig
        if _looks_like_multiline_fn_header(ctx.clean_line):
            ctx.pending_fn_lines = [ctx.clean_line]
            ctx.pending_fn_start = ctx.line_num
        return None

    def _enter_function_scope(self, ctx: LexicalContext, sig: ParsedSignature) -> None:
        start_line = ctx.pending_fn_start or ctx.line_num
        ctx.pending_fn_start = None
        ctx.fn_start_line = start_line
        ctx.fn_name = sig.name
        ctx.fn_base_depth = ctx.brace_depth
        ctx.fn_base_paren_depth = ctx.paren_depth
        ctx.fn_uses_braces = not sig.is_arrow_expression
        ctx.fn_opened_brace = "{" in ctx.clean_line
        ctx.fn_pending_arrow_body = (
            not sig.is_arrow_expression and not ctx.fn_opened_brace and "=>" in ctx.clean_line
        )
        if ctx.class_start_line is not None and not ctx.class_is_record:
            ctx.class_methods += 1
        if param_smell := self._build_param_smell(ctx, start_line, sig):
            ctx.smells.append(param_smell)

    def _build_param_smell(
        self, ctx: LexicalContext, line_num: int, sig: ParsedSignature
    ) -> Optional[CodeSmell]:
        if ctx.class_is_record or (ctx.class_is_spring_bean and sig.name == ctx.class_name):
            return None
        limit = max(self.config.max_params, DEFAULT_MAX_DESTRUCTURED_PROPS) if sig.is_destructured_props else self.config.max_params
        param_count = len(sig.params)
        if param_count <= limit:
            return None
        sev = Severity.ALTA if param_count >= limit + HIGH_PARAM_OFFSET else Severity.MEDIA
        return CodeSmell(
            file_path=ctx.file_path, line=line_num, smell_type=SmellType.LONG_PARAMETER_LIST,
            severity=sev,
            diagnosis=f"Función '{sig.name}' recibe {param_count} parámetros (límite: {limit}).",
            suggestion="Agrupar parámetros en un objeto de configuración o DTO.",
            symbol_name=sig.name,
        )

    def _update_delimiters_and_closures(self, ctx: LexicalContext) -> None:
        open_braces, close_braces = ctx.clean_line.count("{"), ctx.clean_line.count("}")
        paren_delta = ctx.clean_line.count("(") - ctx.clean_line.count(")")
        ctx.brace_depth += open_braces - close_braces
        ctx.paren_depth += paren_delta

        self._update_function_closure(ctx, open_braces, close_braces, paren_delta)
        if ctx.class_start_line is not None and close_braces > 0 and ctx.brace_depth <= ctx.class_base_depth:
            self._close_class_scope(ctx)

    def _update_function_closure(
        self, ctx: LexicalContext, open_braces: int, close_braces: int, paren_delta: int
    ) -> None:
        if ctx.fn_start_line is None:
            return
        if not ctx.fn_uses_braces:
            if ctx.paren_depth <= ctx.fn_base_paren_depth and arrow_expression_closes_on_line(ctx.clean_line, paren_delta):
                self._close_function_scope(ctx)
            return
        if open_braces > 0:
            ctx.fn_opened_brace = True
        if ctx.fn_opened_brace and close_braces > 0 and ctx.brace_depth <= ctx.fn_base_depth:
            self._close_function_scope(ctx)

    def _close_function_scope(self, ctx: LexicalContext, end_line: Optional[int] = None) -> None:
        start_line = ctx.fn_start_line or ctx.line_num
        actual_end = end_line if end_line is not None else ctx.line_num
        fn_length = max(1, (actual_end - start_line) + 1)
        limit = max(self.config.max_line_func, DEFAULT_MAX_LINE_JSX_FUNC) if ctx.is_jsx else self.config.max_line_func
        if fn_length > limit:
            sev = Severity.CRITICA if fn_length >= limit * CRITICAL_MULTIPLIER else Severity.ALTA
            ctx.smells.append(CodeSmell(
                file_path=ctx.file_path, line=start_line, smell_type=SmellType.LONG_METHOD,
                severity=sev,
                diagnosis=f"Función '{ctx.fn_name}' tiene {fn_length} líneas (límite: {limit}).",
                suggestion="Aplicar 'Extract Method' para descomponer la función en unidades atómicas.",
                symbol_name=ctx.fn_name,
            ))
        ctx.fn_start_line = None
        ctx.fn_opened_brace = False
        ctx.fn_pending_arrow_body = False

    def _close_class_scope(self, ctx: LexicalContext) -> None:
        start_line = ctx.class_start_line or ctx.line_num
        class_lines = (ctx.line_num - start_line) + 1
        line_limit = max(self.config.max_line_class, DEFAULT_MAX_LINE_CLASS_JAVA) if ctx.is_java else self.config.max_line_class
        method_limit = max(self.config.max_methods_class, DEFAULT_MAX_METHODS_CLASS_JAVA) if ctx.is_java else self.config.max_methods_class

        is_god = (class_lines > line_limit) or (not ctx.class_is_record and ctx.class_methods > method_limit)
        if is_god:
            ctx.smells.append(CodeSmell(
                file_path=ctx.file_path, line=start_line, smell_type=SmellType.GOD_CLASS,
                severity=Severity.ALTA,
                diagnosis=f"Clase '{ctx.class_name}' tiene {class_lines} líneas y {ctx.class_methods} métodos.",
                suggestion="Aplicar Single Responsibility Principle (SRP) dividiendo la clase.",
                symbol_name=ctx.class_name,
            ))
        ctx.class_start_line = None
        ctx.class_is_record = False
        ctx.class_is_spring_bean = False
