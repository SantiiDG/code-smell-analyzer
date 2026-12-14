"""
Formateador de texto plano optimizado para copiar y pegar hallazgos a un agente IA.
"""

from __future__ import annotations

from typing import List

from analyzer.models import AnalysisConfig, CodeSmell, FileAnalysisResult, ProjectReport

AGENT_BLOCK_START: str = "==================== COPIA ESTE TEXTO PARA TU AGENTE ===================="
AGENT_BLOCK_END: str = "========================================================================="


def _format_smell_line(smell: CodeSmell) -> str:
    """Formatea un Code Smell en una única línea concisa y accionable para LLMs."""
    return (
        f"- {smell.file_path}:{smell.line} [{smell.severity.value}] "
        f"{smell.smell_type.value}: {smell.diagnosis} -> {smell.suggestion}"
    )


def _get_prioritized_files(report: ProjectReport) -> List[FileAnalysisResult]:
    """Ordena los archivos con hallazgos por impacto descendente y ruta."""
    return sorted(
        report.files_with_smells,
        key=lambda f_res: (-f_res.penalty_score, str(f_res.path)),
    )


def format_agent_prompt(report: ProjectReport, config: AnalysisConfig) -> str:
    """Genera un bloque de texto plano con todos los code smells listo para un agente IA."""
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
        for smell in file_res.smells:
            lines.append(_format_smell_line(smell))

    return "\n".join(lines)


def render_agent_section(report: ProjectReport, config: AnalysisConfig) -> None:
    """Imprime en terminal el bloque de texto plano delimitado cuando hay hallazgos."""
    if not report.all_smells:
        return
    print(AGENT_BLOCK_START)
    print(format_agent_prompt(report, config))
    print(f"{AGENT_BLOCK_END}\n")
