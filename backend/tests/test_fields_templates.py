import index_summary
import advisor


class TestCountFields:
    def test_count_fields_nested_and_multi_fields(self):
        """Test count_fields with nested properties and multi-fields."""
        properties = {
            "a": {"type": "keyword"},
            "b": {
                "properties": {
                    "c": {"type": "long"},
                    "d": {
                        "type": "text",
                        "fields": {
                            "raw": {"type": "keyword"}
                        }
                    }
                }
            }
        }
        # a=1, b=1, c=1, d=1, d.raw=1 => total 5
        assert index_summary.count_fields(properties) == 5

    def test_count_fields_empty(self):
        """Test count_fields with empty properties."""
        assert index_summary.count_fields({}) == 0


class TestFieldUsage:
    def test_field_usage_default_limit(self):
        """Test field_usage with default limit (1000)."""
        mapping = {
            "mappings": {
                "properties": {
                    "a": {"type": "keyword"}
                },
                "runtime": {
                    "r": {"type": "long"}
                }
            }
        }
        result = index_summary.field_usage(mapping, {})
        assert result == {"count": 2, "limit": 1000, "percent": 0.2}

    def test_field_usage_custom_limit(self):
        """Test field_usage with custom limit from flat settings."""
        mapping = {
            "mappings": {
                "properties": {
                    "a": {"type": "keyword"}
                },
                "runtime": {
                    "r": {"type": "long"}
                }
            }
        }
        flat = {"index.mapping.total_fields.limit": "4"}
        result = index_summary.field_usage(mapping, flat)
        assert result == {"count": 2, "limit": 4, "percent": 50.0}

    def test_field_usage_invalid_limit(self):
        """Test field_usage with invalid limit defaults to 1000."""
        mapping = {
            "mappings": {
                "properties": {
                    "a": {"type": "keyword"}
                },
                "runtime": {
                    "r": {"type": "long"}
                }
            }
        }
        flat = {"index.mapping.total_fields.limit": "x"}
        result = index_summary.field_usage(mapping, flat)
        assert result["limit"] == 1000


class TestTemplateChecks:
    def test_template_checks_none_with_error(self):
        """Test template_checks with None templates and an error message."""
        result = advisor.template_checks(None, {"legacy_templates": "missing privilege: monitor"})
        assert len(result) == 1
        check = result[0]
        assert check["status"] == "unknown"
        assert "missing privilege: monitor" in check["summary"]

    def test_template_checks_only_built_in(self):
        """Test template_checks with only built-in templates (starting with dot)."""
        templates = {
            ".monitoring-es": {"index_patterns": [".monitoring-es-7-*"]}
        }
        result = advisor.template_checks(templates, {})
        assert len(result) == 1
        check = result[0]
        assert check["status"] == "pass"

    def test_template_checks_legacy_templates(self):
        """Test template_checks with legacy templates."""
        templates = {
            "old": {"index_patterns": ["logs-*", "app-*"]},
            ".monitoring-es": {"index_patterns": ["x"]}
        }
        result = advisor.template_checks(templates, {})
        assert len(result) == 1
        check = result[0]
        assert check["status"] == "fail"
        assert check["severity"] == "info"
        assert check["items"] == ["old: logs-*, app-*"]
