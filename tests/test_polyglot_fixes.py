"""
Pruebas de regresión para exclusiones de rutas, parser JS/JSX, Java/Spring y JSDoc.
"""

from __future__ import annotations

from pathlib import Path
import unittest

from analyzer.comment_detector import detect_commented_code_blocks
from analyzer.discovery import is_ignored_path
from analyzer.models import AnalysisConfig, SmellType
from analyzer.polyglot_analyzer import PolyglotHeuristicAnalyzer

STRICT_FUNC_LIMIT: int = 10
STRICT_PARAM_LIMIT: int = 4
MIN_EXPECTED_JAVA_METHODS: int = 4
JSX_PADDING_LINES: int = 50


class TestExclusionRules(unittest.TestCase):
    """Verifica el filtrado de carpetas de build, docs, tests, mocks y plantillas."""

    def test_ignores_build_docs_tests_mocks_and_templates(self) -> None:
        ignored_samples = [
            "backend/target/classes/App.java",
            ".mvn-home/wrapper/Helper.java",
            ".allure/report.js",
            "docs/snippet.js",
            "backend/src/test/java/GameServiceTest.java",
            "frontend/src/components/Button.test.jsx",
            "frontend/src/utils/math.test.js",
            "frontend/src/App.spec.tsx",
            "frontend/src/setupTests.js",
            "frontend/src/test-utils.jsx",
            "frontend/src/mocks/handlers.js",
            "frontend/src/__mocks__/api.js",
            "frontend/src/components/formGenerator/DynamicForm.jsx",
            "frontend/src/public/sw.js",
            "allurerc.mjs",
        ]
        for sample in ignored_samples:
            self.assertTrue(is_ignored_path(Path(sample)), f"Debió ignorarse: {sample}")

        valid_samples = [
            "backend/src/main/java/GameController.java",
            "frontend/src/components/FriendRequestsPanel.jsx",
            "frontend/src/hooks/useFetchState.js",
        ]
        for sample in valid_samples:
            self.assertFalse(is_ignored_path(Path(sample)), f"No debió ignorarse: {sample}")


class TestJsxAndArrowParsing(unittest.TestCase):
    """Verifica cierre de arrow functions, JSDoc y umbrales para JSX."""

    def test_arrow_functions_do_not_swallow_following_export_function(self) -> None:
        config = AnalysisConfig(path=Path("."), max_line_func=STRICT_FUNC_LIMIT)
        analyzer = PolyglotHeuristicAnalyzer(config)
        filler = "\n".join(f"    const item_{idx} = props.value;" for idx in range(STRICT_FUNC_LIMIT + 1))
        jsx_code = (
            "const formatTime = (s) => `${Math.floor(s / 60)}:${s % 60}`;\n"
            "const errorMessage = (err) =>\n"
            "    err?.response?.data?.message || 'Error';\n"
            "\n"
            "export default function ProfileView({ a, b, c, d, e, f }) {\n"
            f"{filler}\n"
            "    return <div>{formatTime(10)}</div>;\n"
            "}\n"
        )
        smells = analyzer.analyze(Path("ProfileView.js"), jsx_code)
        long_methods = [s for s in smells if s.smell_type == SmellType.LONG_METHOD]
        self.assertEqual([s.symbol_name for s in long_methods], ["ProfileView"])

    def test_jsx_tolerates_markup_length_and_destructured_props(self) -> None:
        config = AnalysisConfig(path=Path("."), max_line_func=STRICT_FUNC_LIMIT, max_params=STRICT_PARAM_LIMIT)
        analyzer = PolyglotHeuristicAnalyzer(config)
        jsx_body = "\n".join("        <button onClick={onSave}>Guardar</button>" for _ in range(JSX_PADDING_LINES))
        jsx_code = (
            "export default function FriendRequestsPanel({ a, b, c, d, e, f }) {\n"
            "    return (\n"
            "        <div>\n"
            f"{jsx_body}\n"
            "        </div>\n"
            "    );\n"
            "}\n"
        )
        smells = analyzer.analyze(Path("FriendRequestsPanel.jsx"), jsx_code)
        types = {s.smell_type for s in smells}
        self.assertNotIn(SmellType.LONG_METHOD, types)
        self.assertNotIn(SmellType.LONG_PARAMETER_LIST, types)

    def test_ignores_jsdoc_example_blocks_in_dead_code_detector(self) -> None:
        lines = [
            "/**",
            " * Hook personalizado.",
            " * @example",
            " * const data = useFetchState('/api');",
            " * const result = data.items;",
            " * return result;",
            " */",
            "export function useFetchState() {",
            "    return {};",
            "}",
        ]
        blocks = detect_commented_code_blocks(lines)
        self.assertEqual(blocks, [])


class TestJavaAndSpringFixes(unittest.TestCase):
    """Verifica records, constantes, anotaciones, constructores Spring y conteo de métodos."""

    def test_ignores_java_constants_and_jpa_validation_annotations(self) -> None:
        config = AnalysisConfig(path=Path("."))
        analyzer = PolyglotHeuristicAnalyzer(config)
        java_code = (
            "public class LobbyEventService {\n"
            "    private static final long EMITTER_TIMEOUT_MS = 30 * 60 * 1000L;\n"
            "    private static final Duration TTL = Duration.ofSeconds(10);\n"
            "    @Min(1)\n"
            "    @Max(100)\n"
            "    @Size(min = 3, max = 50)\n"
            "    @Column(length = 255)\n"
            "    private int maxPlayers;\n"
            "}\n"
        )
        smells = analyzer.analyze(Path("LobbyEventService.java"), java_code)
        self.assertFalse(any(s.smell_type == SmellType.MAGIC_NUMBER for s in smells))

    def test_excludes_java_records_and_spring_injection_constructors(self) -> None:
        config = AnalysisConfig(path=Path("."), max_line_func=STRICT_FUNC_LIMIT, max_params=STRICT_PARAM_LIMIT)
        analyzer = PolyglotHeuristicAnalyzer(config)
        padding = "\n".join("    public int v() { return 1; }" for _ in range(STRICT_FUNC_LIMIT + 1))
        record_code = (
            "public record FinalRanking(\n"
            "    Long id, String a, String b, int c, int d, int e, int f\n"
            ") {\n"
            f"{padding}\n"
            "}\n"
        )
        record_smells = analyzer.analyze(Path("FinalRanking.java"), record_code)
        self.assertFalse(any(s.smell_type in (SmellType.LONG_METHOD, SmellType.LONG_PARAMETER_LIST) for s in record_smells))

        service_code = (
            "@Service\n"
            "public class FriendService {\n"
            "    public FriendService(RepoA a, RepoB b, RepoC c, RepoD d, RepoE e) {\n"
            "        this.a = a;\n"
            "    }\n"
            "}\n"
        )
        svc_smells = analyzer.analyze(Path("FriendService.java"), service_code)
        self.assertFalse(any(s.smell_type == SmellType.LONG_PARAMETER_LIST for s in svc_smells))

    def test_counts_annotated_and_multiline_java_methods_without_false_god_class(self) -> None:
        config = AnalysisConfig(path=Path("."), max_methods_class=MIN_EXPECTED_JAVA_METHODS - 1)
        analyzer = PolyglotHeuristicAnalyzer(config)
        java_code = (
            "@RestController\n"
            "public class GameController {\n"
            "    @GetMapping\n"
            "    public ResponseEntity<?> list(Map<String, Object> filters) {\n"
            "        return null;\n"
            "    }\n"
            "    @PostMapping\n"
            "    public ResponseEntity<GameDto> create(\n"
            "            @Valid @RequestBody CreateReq req,\n"
            "            @AuthenticationPrincipal User user\n"
            "    ) {\n"
            "        return null;\n"
            "    }\n"
            "    @DeleteMapping\n"
            "    public void remove(Long id) {\n"
            "    }\n"
            "    @PatchMapping\n"
            "    public void update(Long id) {\n"
            "    }\n"
            "}\n"
        )
        smells = analyzer.analyze(Path("GameController.java"), java_code)
        self.assertFalse(any(s.smell_type == SmellType.GOD_CLASS for s in smells))
        self.assertFalse(any(s.smell_type == SmellType.LONG_PARAMETER_LIST for s in smells))


if __name__ == "__main__":
    unittest.main()
