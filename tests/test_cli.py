"""Tests for CLI commands."""

import json
import pytest
from click.testing import CliRunner
from eaidl.cli import cli, run, change, diagram, packages, export_diagrams, docs


@pytest.fixture
def runner():
    """Click test runner."""
    return CliRunner()


@pytest.fixture
def temp_config(tmp_path, test_db_path):
    """Create temporary config file for testing."""
    config = tmp_path / "test_config.yaml"
    config.write_text(f"""database_url: "sqlite+pysqlite:///{test_db_path.as_posix()}"
root_packages:
  - "{{753A4DFC-7876-4b00-BB5A-6274AD3817C3}}"
reserved_words_action: "allow"
""")
    return config


class TestRunCommand:
    """Tests for the 'run' command."""

    def test_basic_execution(self, runner, temp_config):
        """Test basic IDL generation."""
        result = runner.invoke(run, ["--config", str(temp_config)])
        assert result.exit_code == 0
        # Check for IDL keywords in output
        assert "module" in result.output or "typedef" in result.output or "struct" in result.output

    def test_version_flag(self, runner):
        """Test --version displays version number."""
        result = runner.invoke(run, ["--version"])
        assert result.exit_code == 0
        # Version should be in format x.y.z
        assert "." in result.output
        # Should not load config or generate anything when showing version
        assert "module" not in result.output.lower()

    def test_debug_flag(self, runner, temp_config):
        """Test --debug flag enables logging."""
        result = runner.invoke(run, ["--config", str(temp_config), "--debug"])
        assert result.exit_code == 0
        # Output should still contain IDL
        assert "module" in result.output or "typedef" in result.output or "struct" in result.output

    def test_invalid_config(self, runner):
        """Test error handling with missing config file."""
        result = runner.invoke(run, ["--config", "nonexistent.yaml"])
        assert result.exit_code != 0


class TestChangeCommand:
    """Tests for the 'change' command."""

    def test_basic_execution(self, runner, temp_config):
        """Test change command (currently a placeholder)."""
        result = runner.invoke(change, ["--config", str(temp_config)])
        # CliRunner keeps exceptions in result.exception, not in the output.
        assert result.exception is None, repr(result.exception)
        assert result.exit_code == 0
        assert "Custom changes completed" in result.output

    def test_check_enum_prefixes(self, runner, temp_config):
        """--check-enum-prefixes only reads the model and reports."""
        result = runner.invoke(change, ["--config", str(temp_config), "--check-enum-prefixes"])
        assert result.exception is None, repr(result.exception)
        assert result.exit_code == 0

    def test_version_flag(self, runner):
        """Test --version displays version number."""
        result = runner.invoke(change, ["--version"])
        assert result.exit_code == 0
        assert "." in result.output

    def test_debug_flag(self, runner, temp_config):
        """Test --debug flag works."""
        result = runner.invoke(change, ["--config", str(temp_config), "--debug"])
        assert result.exception is None, repr(result.exception)
        assert result.exit_code == 0


class TestDiagramCommand:
    """Tests for the 'diagram' command."""

    def test_stdout_output(self, runner, temp_config):
        """Test PlantUML generation to stdout."""
        result = runner.invoke(diagram, ["--config", str(temp_config)])
        assert result.exit_code == 0
        assert "@startuml" in result.output
        assert "@enduml" in result.output

    def test_file_output(self, runner, temp_config, tmp_path):
        """Test PlantUML generation to file."""
        output = tmp_path / "diagram.puml"
        result = runner.invoke(diagram, ["--config", str(temp_config), "--output", str(output)])
        assert result.exit_code == 0
        assert output.exists()
        content = output.read_text()
        assert "@startuml" in content
        assert "@enduml" in content
        # Should also have confirmation message
        assert "Diagram written to" in result.output

    def test_max_depth_option(self, runner, temp_config):
        """Test --max-depth filtering."""
        result = runner.invoke(diagram, ["--config", str(temp_config), "--max-depth", "2"])
        assert result.exit_code == 0
        assert "@startuml" in result.output

    def test_show_empty_flag(self, runner, temp_config):
        """Test --show-empty flag."""
        result1 = runner.invoke(diagram, ["--config", str(temp_config), "--show-empty"])
        assert result1.exit_code == 0
        assert "@startuml" in result1.output

    def test_no_show_empty_flag(self, runner, temp_config):
        """Test --no-show-empty flag."""
        result = runner.invoke(diagram, ["--config", str(temp_config), "--no-show-empty"])
        assert result.exit_code == 0
        assert "@startuml" in result.output

    def test_debug_flag(self, runner, temp_config):
        """Test --debug flag works with diagram command."""
        result = runner.invoke(diagram, ["--config", str(temp_config), "--debug"])
        assert result.exit_code == 0
        assert "@startuml" in result.output


class TestPackagesCommand:
    """Tests for the 'packages' command."""

    def test_json_format(self, runner, temp_config):
        """Test JSON output format."""
        result = runner.invoke(packages, ["--config", str(temp_config), "--format", "json"])
        assert result.exit_code == 0
        # Should be valid JSON
        data = json.loads(result.output)
        assert isinstance(data, list)
        assert len(data) > 0
        # Each package should have required fields
        for pkg in data:
            assert "namespace" in pkg
            assert "name" in pkg
            assert "guid" in pkg

    def test_csv_format(self, runner, temp_config):
        """Test CSV output format."""
        result = runner.invoke(packages, ["--config", str(temp_config), "--format", "csv"])
        assert result.exit_code == 0
        # Should have CSV header
        assert "Namespace,Name,GUID" in result.output
        lines = result.output.strip().split("\n")
        assert len(lines) > 1  # Header + at least one data row

    def test_text_format(self, runner, temp_config):
        """Test text output format (default)."""
        result = runner.invoke(packages, ["--config", str(temp_config), "--format", "text"])
        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert len(lines) > 0
        # Text format should have content (namespace + tab + guid format)
        # Each line should either have a tab or be a GUID-like string
        for line in lines:
            if line:  # Skip empty lines
                # Line should contain either a tab (namespace\tguid) or look like a GUID
                assert "\t" in line or "{" in line or "-" in line

    def test_default_format(self, runner, temp_config):
        """Test that text format is the default."""
        result = runner.invoke(packages, ["--config", str(temp_config)])
        assert result.exit_code == 0
        # Should be text format by default - verify it's not JSON or CSV
        assert not result.output.strip().startswith("[")  # Not JSON
        assert not result.output.strip().startswith("{")  # Not JSON
        assert "Namespace,Name,GUID" not in result.output  # Not CSV
        # Should have some output
        assert len(result.output.strip()) > 0

    def test_file_output_json(self, runner, temp_config, tmp_path):
        """Test JSON output to file."""
        output = tmp_path / "packages.json"
        result = runner.invoke(packages, ["--config", str(temp_config), "--format", "json", "--output", str(output)])
        assert result.exit_code == 0
        assert output.exists()
        # Should have confirmation message
        assert "Package list written to" in result.output
        # Verify file contents
        data = json.loads(output.read_text())
        assert isinstance(data, list)
        assert len(data) > 0

    def test_file_output_csv(self, runner, temp_config, tmp_path):
        """Test CSV output to file."""
        output = tmp_path / "packages.csv"
        result = runner.invoke(packages, ["--config", str(temp_config), "--format", "csv", "--output", str(output)])
        assert result.exit_code == 0
        assert output.exists()
        content = output.read_text()
        assert "Namespace,Name,GUID" in content

    def test_debug_flag(self, runner, temp_config):
        """Test --debug flag works with packages command."""
        result = runner.invoke(packages, ["--config", str(temp_config), "--debug", "--format", "json"])
        assert result.exit_code == 0
        # Should still output valid JSON
        data = json.loads(result.output)
        assert isinstance(data, list)


class TestCLIGroup:
    """Tests for the CLI group and integration."""

    def test_cli_group(self, runner):
        """Test CLI group is accessible."""
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        # Should list available commands
        assert "run" in result.output or "change" in result.output or "diagram" in result.output

    def test_run_via_cli_group(self, runner):
        """Test running command via CLI group."""
        result = runner.invoke(cli, ["run", "--version"])
        assert result.exit_code == 0
        assert "." in result.output

    def test_diagram_via_cli_group(self, runner, temp_config):
        """Test diagram command via CLI group."""
        result = runner.invoke(cli, ["diagram", "--config", str(temp_config)])
        assert result.exit_code == 0
        assert "@startuml" in result.output

    def test_packages_via_cli_group(self, runner, temp_config):
        """Test packages command via CLI group."""
        result = runner.invoke(cli, ["packages", "--config", str(temp_config), "--format", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert isinstance(data, list)


class TestExportDiagramsCommand:
    """Tests for the 'export-diagrams' command."""

    def test_yaml_output(self, runner, temp_config, tmp_path):
        """Test default YAML export writes files to output directory."""
        result = runner.invoke(
            export_diagrams,
            ["--config", str(temp_config), "--output", str(tmp_path), "--format", "yaml"],
        )
        assert result.exit_code == 0
        yaml_files = list(tmp_path.glob("*.yaml"))
        assert len(yaml_files) > 0
        assert "Exported" in result.output

    def test_json_output(self, runner, temp_config, tmp_path):
        """Test JSON export produces valid JSON files."""
        result = runner.invoke(
            export_diagrams,
            ["--config", str(temp_config), "--output", str(tmp_path), "--format", "json"],
        )
        assert result.exit_code == 0
        json_files = list(tmp_path.glob("*.json"))
        assert len(json_files) > 0
        # Verify produced valid JSON
        data = json.loads(json_files[0].read_text())
        assert "name" in data

    def test_svg_output(self, runner, temp_config, tmp_path):
        """Test SVG export produces SVG files."""
        result = runner.invoke(
            export_diagrams,
            ["--config", str(temp_config), "--output", str(tmp_path), "--format", "svg"],
        )
        assert result.exit_code == 0
        svg_files = list(tmp_path.glob("*.svg"))
        assert len(svg_files) > 0
        assert "<svg" in svg_files[0].read_text()

    def test_invalid_diagram_id(self, runner, temp_config, tmp_path):
        """Test --diagram-id with a non-existent ID."""
        result = runner.invoke(
            export_diagrams,
            ["--config", str(temp_config), "--output", str(tmp_path), "--diagram-id", "999999"],
        )
        # Should fail or report no diagrams — not crash with a traceback
        assert "Traceback" not in result.output

    def test_via_cli_group(self, runner, temp_config, tmp_path):
        """Test export-diagrams is reachable via the CLI group."""
        result = runner.invoke(
            cli,
            ["export-diagrams", "--config", str(temp_config), "--output", str(tmp_path)],
        )
        assert result.exit_code == 0
        assert "Exported" in result.output


class TestDocsCommand:
    """Tests for the 'docs' command."""

    @pytest.fixture
    def filter_config(self, tmp_path, test_db_path):
        config = tmp_path / "docs_config.yaml"
        config.write_text(
            f'database_url: "sqlite+pysqlite:///{test_db_path.as_posix()}"\n'
            "root_packages:\n"
            '  - "core"\n'
            "filter_stereotypes:\n"
            '  - "idlEnum"\n'
            'reserved_words_action: "allow"\n'
        )
        return config

    def test_docs_applies_transforms_by_default(self, runner, filter_config, tmp_path):
        out = tmp_path / "docs_out"
        result = runner.invoke(docs, ["--config", str(filter_config), "--output", str(out)])
        assert result.exit_code == 0, result.output
        page = out / "classes" / "core" / "data" / "MeasurementTypeEnum.html"
        assert not page.exists()

    def test_docs_raw_skips_transforms(self, runner, filter_config, tmp_path):
        out = tmp_path / "docs_out_raw"
        result = runner.invoke(docs, ["--config", str(filter_config), "--output", str(out), "--raw"])
        assert result.exit_code == 0, result.output
        page = out / "classes" / "core" / "data" / "MeasurementTypeEnum.html"
        assert page.exists()
