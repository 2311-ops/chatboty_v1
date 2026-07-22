"""Security tests: safe filenames and spreadsheet formula-injection escaping."""

from app.output.filenames import deliverable_basename, escape_formula_injection, safe_slug


class TestSafeSlug:
    def test_strips_path_traversal(self):
        assert ".." not in safe_slug("../../etc/passwd")
        assert "/" not in safe_slug("../../etc/passwd")

    def test_strips_special_characters(self):
        result = safe_slug('Customer "Name" <script>')
        assert all(c.isalnum() or c in "_-" for c in result)

    def test_handles_empty_input(self):
        assert safe_slug("") == "unnamed"
        assert safe_slug("   ") == "unnamed"

    def test_truncates_long_input(self):
        result = safe_slug("a" * 500)
        assert len(result) <= 60


class TestDeliverableBasename:
    def test_combines_customer_and_project(self):
        name = deliverable_basename("Ethiopian Airlines", "Bole Airport Metering")
        assert name == "Ethiopian_Airlines_Bole_Airport_Metering_Technical_Compliance"

    def test_rejects_path_traversal_in_names(self):
        name = deliverable_basename("../../etc", "passwd")
        assert ".." not in name
        assert "/" not in name


class TestFormulaInjectionEscape:
    def test_escapes_equals_prefix(self):
        assert escape_formula_injection("=cmd|'/c calc'!A1").startswith("'=")

    def test_escapes_plus_prefix(self):
        assert escape_formula_injection("+1+1").startswith("'+")

    def test_escapes_minus_prefix(self):
        assert escape_formula_injection("-2+3").startswith("'-")

    def test_escapes_at_prefix(self):
        assert escape_formula_injection("@SUM(A1:A2)").startswith("'@")

    def test_leaves_normal_text_untouched(self):
        text = "The system supports RBAC via the Management module."
        assert escape_formula_injection(text) == text
