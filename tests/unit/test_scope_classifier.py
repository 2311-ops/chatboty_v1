"""Unit tests for the deterministic hardware/certification scope classifier."""

from app.compliance.scope_classifier import classify_requirement_scope


class TestClassifyRequirementScope:
    def test_plain_software_requirement_is_software(self):
        text = "The system shall provide role-based access control with multi-level authentication."
        assert classify_requirement_scope(text) == "software"

    def test_standards_citation_is_certification(self):
        text = (
            "The system design, components, installation, and commissioning shall comply with "
            "the latest editions of IEC 62053 Series and ISO 4064."
        )
        assert classify_requirement_scope(text) == "certification"

    def test_iso_iec_cybersecurity_standard_is_certification(self):
        text = "Standards Compliance: The system shall comply with ISO/IEC 27001, NIST CSF, and IEC 62443."
        assert classify_requirement_scope(text) == "certification"

    def test_current_transformer_spec_is_hardware(self):
        text = (
            "6 Core Material High Grade CRGO Steel 7 Highest Voltage Um = 0.72Kv 8 Rated Power "
            "Frequency withstand voltage 4kV/1min. Casing Unbreakable, flame retardant, "
            "self-extinguishing Nylon casing."
        )
        assert classify_requirement_scope(text) == "hardware"

    def test_spare_parts_guarantee_is_hardware(self):
        text = (
            "The supplier shall provide a written guarantee confirming that all spare parts "
            "shall remain available for purchase for a minimum period of ten years."
        )
        assert classify_requirement_scope(text) == "hardware"

    def test_certification_takes_priority_over_hardware_signal(self):
        text = (
            "4.2. RING TYPE CURRENT TRANSFORMERS (CTS) S/No Parameter Requirement 1 Applicable "
            "Standards IEC 60044-1 2 Rated Voltage"
        )
        assert classify_requirement_scope(text) == "certification"

    def test_case_insensitive(self):
        assert classify_requirement_scope("shall comply with iec 62053") == "certification"
