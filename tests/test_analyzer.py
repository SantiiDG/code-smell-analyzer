"""
Suite de pruebas unitarias para Clean Code Smell Analyzer.
Verifica todas las heurísticas AST, Polyglot, exportadores y auto-auditoría.
"""

from __future__ import annotations

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

from analyzer.agent_formatter import format_agent_prompt
from analyzer.cli import run_cli
from analyzer.engine import SmellAnalyzerEngine
from analyzer.exporters import ReportExporter
from analyzer.models import AnalysisConfig, CodeSmell, FileAnalysisResult, ProjectReport, Severity, SmellType
from analyzer.plain_renderer import select_detail_files
from analyzer.polyglot_analyzer import PolyglotHeuristicAnalyzer
from analyzer.python_analyzer import PythonASTAnalyzer

TEST_FUNC_LIMIT: int = 5
TEST_FILE_LIMIT: int = 10
TEST_PARAM_LIMIT: int = 3
TEST_NESTING_LIMIT: int = 2
TEST_CLASS_METHODS_LIMIT: int = 3
TEST_COMPLEXITY_LIMIT: int = 3
SAMPLE_SMELL_LINE: int = 15
SECOND_SMELL_LINE: int = 18
SAMPLE_LOC_COUNT: int = 20
SAMPLE_DURATION_SEC: float = 0.01
EXCESS_SMELLS_COUNT: int = 30
PERFECT_SCORE: float = 100.0


class TestPythonASTSmells(unittest.TestCase):
    """Pruebas unitarias para el analizador AST de Python."""

    def setUp(self) -> None:
        self.config = AnalysisConfig(
            path=Path("."),
            max_line_func=TEST_FUNC_LIMIT,
            max_line_file=TEST_FILE_LIMIT,
            max_params=TEST_PARAM_LIMIT,
            max_nesting=TEST_NESTING_LIMIT,
            max_methods_class=TEST_CLASS_METHODS_LIMIT,
            max_complexity=TEST_COMPLEXITY_LIMIT,
        )
        self.analyzer = PythonASTAnalyzer(self.config)
        self.dummy_path = Path("sample.py")

    def test_detects_long_method_excluding_docstring(self) -> None:
        code_with_docstring = (
            "def documented():\n"
            '    """\n'
            "    Línea 1\n"
            "    Línea 2\n"
            "    Línea 3\n"
            "    Línea 4\n"
            '    """\n'
            "    return 1\n"
        )
        smells = self.analyzer.analyze(self.dummy_path, code_with_docstring)
        self.assertFalse(any(s.smell_type == SmellType.LONG_METHOD for s in smells))

        long_code = "def too_long():\n" + "".join(
            f"    x_{i} = 1\n" for i in range(TEST_FUNC_LIMIT + 1)
        )
        smells_long = self.analyzer.analyze(self.dummy_path, long_code)
        self.assertTrue(any(s.smell_type == SmellType.LONG_METHOD for s in smells_long))

    def test_detects_long_parameter_list_and_ignores_self(self) -> None:
        code = (
            "class Service:\n"
            "    def ok_method(self, a, b, c):\n"
            "        return a\n"
            "    def bad_method(self, a, b, c, d):\n"
            "        return a\n"
        )
        smells = self.analyzer.analyze(self.dummy_path, code)
        param_smells = [s for s in smells if s.smell_type == SmellType.LONG_PARAMETER_LIST]
        self.assertEqual(len(param_smells), 1)
        self.assertEqual(param_smells[0].symbol_name, "bad_method")

    def test_detects_deep_nesting_and_allows_elif_ladder(self) -> None:
        elif_code = (
            "def check(x):\n"
            "    if x == 1:\n"
            "        return 1\n"
            "    elif x == 2:\n"
            "        return 2\n"
        )
        self.assertFalse(any(
            s.smell_type == SmellType.DEEP_NESTING
            for s in self.analyzer.analyze(self.dummy_path, elif_code)
        ))

        nested_code = (
            "def deep(a):\n"
            "    if a:\n"
            "        for i in a:\n"
            "            while i:\n"
            "                return 1\n"
        )
        self.assertTrue(any(
            s.smell_type == SmellType.DEEP_NESTING
            for s in self.analyzer.analyze(self.dummy_path, nested_code)
        ))

    def test_detects_magic_numbers_and_ignores_constants(self) -> None:
        code = (
            "MAX_TIMEOUT = 3600\n"
            "def calc(val):\n"
            "    return val * 42\n"
        )
        smells = self.analyzer.analyze(self.dummy_path, code)
        magic = [s for s in smells if s.smell_type == SmellType.MAGIC_NUMBER]
        self.assertEqual(len(magic), 1)
        self.assertIn("42", magic[0].diagnosis)

    def test_detects_complex_condition_and_mutable_defaults(self) -> None:
        code = (
            "def process(a, b, c, items=[]):\n"
            "    if a and b and c and not items:\n"
            "        return 1\n"
            "    return 0\n"
        )
        smells = self.analyzer.analyze(self.dummy_path, code)
        types = {s.smell_type for s in smells}
        self.assertIn(SmellType.COMPLEX_CONDITION, types)
        self.assertIn(SmellType.MUTABLE_DEFAULT_ARG, types)

    def test_detects_god_class_and_commented_code(self) -> None:
        code = (
            "# def old_fn():\n"
            "#     x = 10\n"
            "#     return x\n"
            "class Huge:\n"
            "    def m1(self): pass\n"
            "    def m2(self): pass\n"
            "    def m3(self): pass\n"
            "    def m4(self): pass\n"
        )
        smells = self.analyzer.analyze(self.dummy_path, code)
        types = {s.smell_type for s in smells}
        self.assertIn(SmellType.DEAD_COMMENTED_CODE, types)
        self.assertIn(SmellType.GOD_CLASS, types)


class TestPolyglotAndSelfAudit(unittest.TestCase):
    """Pruebas para analizador Polyglot, exportadores y auto-auditoría del repositorio."""

    def test_polyglot_javascript_analysis(self) -> None:
        config = AnalysisConfig(path=Path("."), max_params=TEST_PARAM_LIMIT, max_nesting=TEST_NESTING_LIMIT)
        analyzer = PolyglotHeuristicAnalyzer(config)
        js_code = (
            "function pay(a, b, c, d) {\n"
            '    const msg = "{ llaves en string ignoradas }";\n'
            "    if (a && b && c && d) {\n"
            "        for (let i = 0; i < 1; i++) {\n"
            "            while (a) {\n"
            "                console.log(999);\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "}\n"
        )
        smells = analyzer.analyze(Path("app.js"), js_code)
        types = {s.smell_type for s in smells}
        self.assertIn(SmellType.LONG_PARAMETER_LIST, types)
        self.assertIn(SmellType.COMPLEX_CONDITION, types)
        self.assertIn(SmellType.DEEP_NESTING, types)
        self.assertIn(SmellType.MAGIC_NUMBER, types)

    def test_exporters_markdown_and_json(self) -> None:
        project_root = Path(__file__).resolve().parent.parent
        config = AnalysisConfig(path=project_root)
        report = SmellAnalyzerEngine(config).run()

        with tempfile.TemporaryDirectory() as tmp_dir:
            md_path = Path(tmp_dir) / "report.md"
            json_path = Path(tmp_dir) / "report.json"
            ReportExporter.export(report, config, md_path)
            ReportExporter.export(report, config, json_path)
            self.assertTrue(md_path.exists())
            self.assertTrue(json_path.exists())

    def test_agent_prompt_formatter_groups_and_compacts_output(self) -> None:
        smells = [
            CodeSmell(Path("app/service.py"), SAMPLE_SMELL_LINE, SmellType.MAGIC_NUMBER, Severity.MEDIA, "Número mágico literal '42'.", "Extraer '42'."),
            CodeSmell(Path("app/service.py"), SECOND_SMELL_LINE, SmellType.MAGIC_NUMBER, Severity.MEDIA, "Número mágico literal '99'.", "Extraer '99'."),
        ]
        file_res = FileAnalysisResult(path=Path("app/service.py"), lines_count=SAMPLE_LOC_COUNT, smells=smells)
        report = ProjectReport(1, SAMPLE_LOC_COUNT, SAMPLE_DURATION_SEC, [file_res])
        prompt = format_agent_prompt(report, AnalysisConfig(path=Path(".")))

        self.assertIn("[app/service.py]", prompt)
        self.assertIn(f"L{SAMPLE_SMELL_LINE},{SECOND_SMELL_LINE} [MEDIA] Magic Number (2):", prompt)
        self.assertIn("42, 99", prompt)
        self.assertNotIn("│", prompt)

    def test_cli_agent_only_and_agent_file_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            agent_txt = Path(tmp_dir) / "agent.txt"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                exit_code = run_cli([
                    "--path", str(Path(__file__).resolve().parent.parent),
                    "--agent-only",
                    "--agent-file", str(agent_txt),
                ])
            self.assertEqual(exit_code, 0)
            self.assertIn("0 code smells detectados", buffer.getvalue())
            self.assertTrue(agent_txt.exists())

    def test_select_detail_files_prevents_terminal_overflow(self) -> None:
        many_files = [
            FileAnalysisResult(
                path=Path(f"mod_{idx}.py"),
                lines_count=SAMPLE_LOC_COUNT,
                smells=[
                    CodeSmell(
                        file_path=Path(f"mod_{idx}.py"),
                        line=SAMPLE_SMELL_LINE,
                        smell_type=SmellType.LONG_METHOD,
                        severity=Severity.ALTA,
                        diagnosis="Largo.",
                        suggestion="Extraer.",
                    )
                ],
            )
            for idx in range(EXCESS_SMELLS_COUNT)
        ]
        report = ProjectReport(
            total_files_scanned=EXCESS_SMELLS_COUNT,
            total_loc=SAMPLE_LOC_COUNT,
            duration_seconds=SAMPLE_DURATION_SEC,
            file_results=many_files,
        )
        shown, omitted = select_detail_files(report, full_report=False)
        self.assertGreater(omitted, 0)
        self.assertLess(len(shown), EXCESS_SMELLS_COUNT)
        shown_full, omitted_full = select_detail_files(report, full_report=True)
        self.assertEqual(omitted_full, 0)
        self.assertEqual(len(shown_full), EXCESS_SMELLS_COUNT)

    def test_project_self_audit_is_hundred_percent_clean(self) -> None:
        project_root = Path(__file__).resolve().parent.parent
        config = AnalysisConfig(path=project_root)
        report = SmellAnalyzerEngine(config).run()
        score, grade, _ = report.health_score
        self.assertEqual(len(report.all_smells), 0, f"Smells encontrados: {report.all_smells}")
        self.assertEqual(score, PERFECT_SCORE)
        self.assertEqual(grade, "A+")


if __name__ == "__main__":
    unittest.main()
