"""
Formateador de texto plano optimizado para copiar y pegar hallazgos a un agente IA.
Agrupa por archivo, compacta literales repetidos y previene truncamiento en terminal.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

from analyzer.constants import AGENT_BACKUP_FILENAME, MAX_TERMINAL_AGENT_LINES
from analyzer.models import AnalysisConfig, CodeSmell, FileAnalysisResult, ProjectReport, SmellType

AGENT_BLOCK_START: str = "==================== COPIA ESTE TEXTO PARA TU AGENTE ===================="
AGENT_BLOCK_END: str = "========================================================================="
MAGIC_VALUE_REGEX = re.compile(r"'([^']+)'")


def _relative_display_path(file_path: Path, root_path: Path) -> str:
    """Convierte la ruta del archivo a formato relativo corto respecto al proyecto."""
    try:
        resolved_root = root_path.resolve()
        resolved_file = file_path.resolve()
        if resolved_root.is_file():
            return file_path.name
        return resolved_file.relative_to(resolved_root).as_posix()
    except ValueError:
        return file_path.as_posix()


def _get_prioritized_files(report: ProjectReport) -> List[FileAnalysisResult]:
    """Ordena los archivos con hallazgos por impacto descendente y ruta."""
    return sorted(
        report.files_with_smells,
        key=lambda f_res: (-f_res.penalty_score, str(f_res.path)),
    )


def _format_magic_numbers_line(magic_smells: List[CodeSmell]) -> str:
    """Compacta todos los Magic Numbers de un mismo archivo en una sola línea."""
    lines_str = ",".join(str(s.line) for s in magic_smells)
    values: List[str] = []
    for smell in magic_smells:
        match = MAGIC_VALUE_REGEX.search(smell.diagnosis)
        if match and match.group(1) not in values:
            values.append(match.group(1))
    values_preview = ", ".join(values)
    count = len(magic_smells)
    return (
        f"  L{lines_str} [MEDIA] Magic Number ({count}): "
        f"valores [{values_preview}] -> Extraer a constantes en MAYÚSCULAS o Enum."
    )


def _format_structural_line(smell: CodeSmell) -> str:
    """Formatea un smell estructural en una línea corta dentro de su grupo de archivo."""
    return (
        f"  L{smell.line} [{smell.severity.value}] {smell.smell_type.value}: "
        f"{smell.diagnosis} -> {smell.suggestion}"
    )


def _format_file_section(file_res: FileAnalysisResult, root_path: Path) -> List[str]:
    """Formatea todos los smells de un archivo agrupados bajo su cabecera."""
    rel_path = _relative_display_path(file_res.path, root_path)
    section: List[str] = [f"[{rel_path}]"]
    magic_smells = [s for s in file_res.smells if s.smell_type == SmellType.MAGIC_NUMBER]
    other_smells = [s for s in file_res.smells if s.smell_type != SmellType.MAGIC_NUMBER]

    for smell in other_smells:
        section.append(_format_structural_line(smell))
    if magic_smells:
        section.append(_format_magic_numbers_line(magic_smells))
    return section


def format_agent_prompt(report: ProjectReport, config: AnalysisConfig) -> str:
    """Genera un bloque compacto agrupado por archivo con todos los code smells."""
    score, grade, _ = report.health_score
    project_name = config.path.resolve().name or str(config.path)
    total_smells = len(report.all_smells)

    if total_smells == 0:
        return f"0 code smells detectados en '{project_name}' (Health Score: {grade} {score}/100)."

    lines: List[str] = [
        (
            f"Refactoriza los siguientes {total_smells} code smells detectados en "
            f"'{project_name}' (Health Score: {grade} {score}/100):"
        ),
        "",
    ]

    for file_res in _get_prioritized_files(report):
        lines.extend(_format_file_section(file_res, config.path))

    return "\n".join(lines)


def _get_clipboard_commands() -> List[List[str]]:
    """Devuelve la lista de comandos candidatos para copiar al portapapeles según el SO."""
    if sys.platform == "win32":
        return [
            ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
            ["clip"],
        ]
    if sys.platform == "darwin":
        return [["pbcopy"]]
    return [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"], ["wl-copy"]]


def copy_text_to_clipboard(text: str) -> bool:
    """Copia texto al portapapeles del sistema sin dependencias externas."""
    for cmd in _get_clipboard_commands():
        try:
            subprocess.run(cmd, input=text, text=True, encoding="utf-8", check=True)
            return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def save_agent_prompt_file(prompt_text: str, target_path: Optional[Path] = None) -> Optional[Path]:
    """Guarda el prompt completo en disco (o en archivo temporal si no se especifica ruta)."""
    destination = target_path or (Path(tempfile.gettempdir()) / AGENT_BACKUP_FILENAME)
    try:
        destination.write_text(prompt_text, encoding="utf-8")
        return destination
    except OSError:
        return None


def _print_overflow_hint(prompt_text: str) -> None:
    """Guarda respaldo temporal y advierte si el listado supera el buffer estándar de terminal."""
    line_count = prompt_text.count("\n") + 1
    if line_count <= MAX_TERMINAL_AGENT_LINES:
        return
    backup_path = save_agent_prompt_file(prompt_text)
    if backup_path is not None:
        print(f"💡 El listado tiene {line_count} líneas. Copia de seguridad completa en: {backup_path}")
    print("💡 Tip: Usa --copy para copiarlo directo al portapapeles o --severity ALTA para filtrar.\n")


def render_agent_section(report: ProjectReport, config: AnalysisConfig) -> None:
    """Imprime en terminal el bloque compacto listo para copiar y maneja copias/respaldos."""
    if not report.all_smells:
        return
    prompt_text = format_agent_prompt(report, config)
    print(AGENT_BLOCK_START)
    print(prompt_text)
    print(f"{AGENT_BLOCK_END}\n")
    _print_overflow_hint(prompt_text)
