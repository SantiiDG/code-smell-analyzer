"""
Renderizador de respaldo en texto plano / ANSI cuando 'rich' no está disponible o se usa --no-color.
"""

from __future__ import annotations

from typing import List, Tuple

from analyzer.constants import MAX_TERMINAL_DETAIL_SMELLS, PLAIN_SEPARATOR_WIDTH
from analyzer.models import AnalysisConfig, FileAnalysisResult, ProjectReport
from analyzer.ui_theme import build_progress_bar, format_rank_medal, get_smell_label


def select_detail_files(
    report: ProjectReport, full_report: bool
) -> Tuple[List[FileAnalysisResult], int]:
    """Limita las tablas/listas detalladas en terminal si hay exceso de hallazgos."""
    ordered = sorted(report.files_with_smells, key=lambda item: item.penalty_score, reverse=True)
    if full_report or len(report.all_smells) <= MAX_TERMINAL_DETAIL_SMELLS:
        return ordered, 0
    selected: List[FileAnalysisResult] = []
    shown_smells = 0
    for f_res in ordered:
        if selected and shown_smells + len(f_res.smells) > MAX_TERMINAL_DETAIL_SMELLS:
            break
        selected.append(f_res)
        shown_smells += len(f_res.smells)
    return selected, len(report.all_smells) - shown_smells


class PlainConsoleRenderer:
    """Renderizador estándar en consola usando secuencias ANSI opcionales."""

    def __init__(self, no_color: bool = False) -> None:
        self.no_color = no_color
        self.c_reset = "" if no_color else "\033[0m"
        self.c_bold = "" if no_color else "\033[1m"
        self.c_cyan = "" if no_color else "\033[96m"
        self.c_green = "" if no_color else "\033[92m"

    def render(self, report: ProjectReport, config: AnalysisConfig) -> None:
        sep = "=" * PLAIN_SEPARATOR_WIDTH
        print(f"\n{self.c_bold}{self.c_cyan}{sep}{self.c_reset}")
        print(f"{self.c_bold} ⚡ CLEAN CODE SMELL ANALYZER v2.0 — REPORTE DE AUDITORÍA{self.c_reset}")
        print(f" 📁 Destino: {config.path.resolve()} | 🌐 Lenguaje: {config.lang.upper()}")
        print(f"{self.c_bold}{self.c_cyan}{sep}{self.c_reset}\n")

        self._print_files(report, config.full_report)
        self._print_summary(report)

    def _print_files(self, report: ProjectReport, full_report: bool) -> None:
        if not report.files_with_smells:
            print(f"{self.c_green}✔ EXCELENTE: 0 Code Smells detectados en los archivos escaneados.{self.c_reset}\n")
            return

        shown_files, omitted = select_detail_files(report, full_report)
        for file_res in shown_files:
            header = f"📂 {file_res.path} ({len(file_res.smells)} smells | {file_res.lines_count} LOC | {file_res.penalty_score} pts)"
            print(f"{self.c_bold}{header}{self.c_reset}")
            print("-" * PLAIN_SEPARATOR_WIDTH)
            for smell in file_res.smells:
                sev_col = "" if self.no_color else smell.severity.color_ansi
                label = get_smell_label(smell.smell_type)
                print(f"  [L{smell.line:>4}] {sev_col}[{smell.severity.value:<7}]{self.c_reset} {self.c_bold}{label}{self.c_reset}")
                print(f"         📌 Diagnóstico: {smell.diagnosis}")
                print(f"         {self.c_green}🛠️ Refactor:    {smell.suggestion}{self.c_reset}")
            print()

        if omitted > 0:
            print(f"ℹ️ Se omitieron {omitted} hallazgos en el detalle superior. Usa --full para ver todos.\n")

    def _print_summary(self, report: ProjectReport) -> None:
        score, grade, desc = report.health_score
        bar = build_progress_bar(score)
        line = "-" * PLAIN_SEPARATOR_WIDTH
        print(f"{self.c_bold}{self.c_cyan}{line}{self.c_reset}")
        print(f"{self.c_bold}🏆 HEALTH SCORE GLOBAL: {grade} ({score}/100)  [{bar}]{self.c_reset}")
        print(f"Evaluación: {desc}")
        print(f"Archivos: {report.total_files_scanned} | LOC: {report.total_loc} | Tiempo: {report.duration_seconds:.2f}s")
        print(f"{self.c_bold}{self.c_cyan}{line}{self.c_reset}\n")

        top_files = report.top_priority_files
        if top_files:
            print(f"{self.c_bold}🎯 Top 3 Archivos de Mayor Prioridad a Refactorizar:{self.c_reset}")
            for rank, f_res in enumerate(top_files, start=1):
                medal = format_rank_medal(rank)
                print(f"  {medal} {f_res.path} — {len(f_res.smells)} smells ({f_res.penalty_score} pts) -> Foco: {f_res.dominant_smell}")
            print()
