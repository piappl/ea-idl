import click
import json
import logging
import re
import warnings
from pathlib import Path
from functools import wraps
from eaidl.load import ModelParser
from eaidl.change import ModelChanger
from eaidl.utils import load_config, LogFormatter
from eaidl.tree_utils import collect_packages
from eaidl.generate import generate
from eaidl.diagram import PackageDiagramGenerator
from eaidl.html_export import export_html
from eaidl.transforms import flatten_abstract_classes, apply_transforms
from eaidl.json_schema_importer import JsonSchemaImporter
from eaidl.xmi_source import is_xmi, materialised, write_back, xmi_path
from eacore.backends.xmi import XmiPatchError, format_warnings, provisional_warning

log = logging.getLogger(__name__)


#: How a command treats an XMI ``database_url`` (see ``setup_command``).
XMI_READ, XMI_OWN, XMI_REFUSE = "read", "own", "refuse"


def setup_command(func=None, *, xmi=XMI_READ):
    """Decorator to handle common CLI setup (logging, config loading, version, XMI source).

    ``xmi`` says what happens when ``database_url`` is an EA XMI file:

    - ``XMI_READ`` (default): the command runs on a temporary ``.qea`` materialised from the XMI;
      parsers it opened are closed and the file is removed when it returns. Nothing is written back.
    - ``XMI_OWN``: the command gets the configuration unchanged (it handles XMI itself, or never
      opens the database).
    - ``XMI_REFUSE``: a write command; it exits with an error instead of writing to a temporary copy.
    """
    if func is None:
        return lambda f: setup_command(f, xmi=xmi)

    @wraps(func)
    def wrapper(config, debug, version=None, **kwargs):
        # Handle --version flag
        if version is not None and version:
            import tomllib

            with open("pyproject.toml", "rb") as f:
                data = tomllib.load(f)
            click.echo(data["project"]["version"])
            return

        # Setup logging
        log_handler = logging.StreamHandler()
        log_handler.setFormatter(LogFormatter())
        logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=[log_handler])

        # Load config
        config_obj = load_config(config)
        if debug:
            log.debug(json.dumps(config_obj.model_dump(), indent=4))

        if xmi == XMI_OWN or not is_xmi(config_obj.database_url):
            return func(config_obj=config_obj, debug=debug, **kwargs)
        if xmi == XMI_REFUSE:
            name = click.get_current_context().info_name
            raise click.ClickException(
                f"{name} cannot write to an XMI file yet; import-notes is the only XMI write in this version"
            )
        # Read-only command on XMI: run it on a temporary .qea, then release and remove that file
        with materialised(config_obj) as (model_config, _xmi), ModelParser.closing_opened():
            return func(config_obj=model_config, debug=debug, **kwargs)

    return wrapper


@click.group()
def cli():
    pass


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--version", is_flag=True, help="Show the application's version.")
@setup_command
def run(config_obj, debug):
    """Generate IDL from EA model."""
    parser = ModelParser(config_obj)
    model = parser.load()
    print(generate(config_obj, model))


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--version", is_flag=True, help="Show the application's version.")
@click.option("--check-enum-prefixes", is_flag=True, help="Check enum attribute prefixes for correctness.")
@click.option("--fix-enum-prefixes", is_flag=True, help="Fix enum attribute prefixes to match enum name.")
@click.option("--enum-name", default=None, help="Specific enum name to check/fix (default: all enums).")
@click.option("--dry-run/--no-dry-run", default=True, help="Dry run mode (show changes without committing).")
@setup_command(xmi=XMI_REFUSE)
def change(config_obj, debug, check_enum_prefixes, fix_enum_prefixes, enum_name, dry_run):
    """Make bulk changes to EA model database (enums, connectors, etc.)."""
    changer = ModelChanger(config_obj)

    if check_enum_prefixes:
        issues = changer.check_enum_prefixes(enum_name)
        if not issues:
            click.echo("✓ All enum prefixes are correct!")
        else:
            click.echo(f"Found prefix issues in {len(issues)} enum(s):\n")
            for enum, enum_issues in issues.items():
                click.echo(f"Enum: {enum}")
                for issue in enum_issues:
                    click.echo(f"  {issue['current']} -> {issue['expected']}")
                click.echo()
            click.echo(f"Total: {sum(len(e) for e in issues.values())} attributes need correction")
            if not fix_enum_prefixes:
                click.echo("\nRun with --fix-enum-prefixes to apply changes")
    elif fix_enum_prefixes:
        stats = changer.fix_enum_prefixes(enum_name, dry_run=dry_run)
        if dry_run:
            click.echo(
                f"\nDry run complete: would fix {stats['checked']} attributes in {stats['enums_affected']} enums"
            )
            click.echo("Run with --no-dry-run to apply changes")
        else:
            click.echo(f"✓ Fixed {stats['fixed']} attributes in {stats['enums_affected']} enums")
    else:
        # Run custom change() method
        changer.change()
        click.echo("✓ Custom changes completed")


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--output", default=None, help="Output file path (default: stdout).")
@click.option("--max-depth", default=None, type=int, help="Maximum package nesting depth to show.")
@click.option("--show-empty/--no-show-empty", default=True, help="Include packages with no classes.")
@setup_command
def diagram(config_obj, debug, output, max_depth, show_empty):
    """Generate a PlantUML diagram of package structure and dependencies."""
    parser = ModelParser(config_obj)
    model = parser.load()

    # Flatten all packages for diagram generation
    all_packages = collect_packages(model)

    # Generate diagram
    generator = PackageDiagramGenerator(
        packages=all_packages,
        get_all_depends_on=parser.get_all_depends_on,
        get_all_class_id=parser.get_all_class_id,
        max_depth=max_depth,
        show_empty=show_empty,
    )

    diagram_content = generator.generate_plantuml()

    if output:
        with open(output, "w") as f:
            f.write(diagram_content)
        click.echo(f"Diagram written to {output}")
    else:
        click.echo(diagram_content)


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--output", default=None, help="Output file path (default: stdout).")
@click.option(
    "--format", type=click.Choice(["json", "csv", "text"], case_sensitive=False), default="text", help="Output format."
)
@setup_command
def packages(config_obj, debug, output, format):
    """Generate a list of package names (namespaced) and package GUIDs."""
    parser = ModelParser(config_obj)
    model = parser.load()

    # Flatten all packages
    all_packages = collect_packages(model)

    # Generate output based on format
    if format == "json":
        package_list = [
            {"namespace": "::".join(pkg.namespace), "name": pkg.name, "guid": pkg.guid} for pkg in all_packages
        ]
        output_content = json.dumps(package_list, indent=2)
    elif format == "csv":
        import csv
        from io import StringIO

        output_stream = StringIO()
        writer = csv.writer(output_stream)
        writer.writerow(["Namespace", "Name", "GUID"])
        for pkg in all_packages:
            writer.writerow(["::".join(pkg.namespace), pkg.name, pkg.guid])
        output_content = output_stream.getvalue()
    else:  # text format
        lines = []
        for pkg in all_packages:
            namespaced_name = "::".join(pkg.namespace)
            lines.append(f"{namespaced_name}\t{pkg.guid}")
        output_content = "\n".join(lines)

    if output:
        with open(output, "w") as f:
            f.write(output_content)
        click.echo(f"Package list written to {output}")
    else:
        click.echo(output_content)


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--output", default="./_docs", help="Output directory for HTML documentation.")
@click.option(
    "--raw",
    is_flag=True,
    help="Render the raw loaded model without applying model transforms "
    "(stereotype filtering, privatization, empty-union collapse, map "
    "conversion, abstract-class flattening, unused-class pruning). By default "
    "the docs mirror the IDL produced by the 'run' command.",
)
@setup_command
def docs(config_obj, debug, output, raw):
    """Generate interactive HTML documentation from EA model.

    By default the same model transforms used by the 'run' command are applied,
    so the documentation mirrors the generated IDL. Pass --raw to skip them and
    render the unprocessed loaded model.
    """
    parser = ModelParser(config_obj)
    model = parser.load()

    if not raw and config_obj.documentation.apply_transforms:
        apply_transforms(config_obj, model)

    output_path = Path(output)
    export_html(config_obj, model, output_path)

    click.echo(f"✓ HTML documentation generated in {output_path}")
    click.echo(f"  Open {output_path / 'index.html'} in your browser")


@click.command()
@click.option("--config", required=True, help="Configuration file with database connection.")
@click.option("--schema", required=True, help="Path to JSON schema file.")
@click.option("--package", default="imported_schema", help="Root package name for imported schema.")
@click.option("--debug", is_flag=True, help="Enable debug logging.")
@setup_command(xmi=XMI_REFUSE)
def import_schema(config_obj, schema, package, debug):
    """Import JSON schema into EA database as IDL structures."""
    importer = JsonSchemaImporter(config_obj, schema, package)
    model_package = importer.parse_schema()
    importer.import_to_database(model_package)
    click.echo(f"✓ Imported {schema} as package '{package}'")
    click.echo(f"  Created {len(model_package.classes)} classes")


@click.command()
@click.option("--config", required=True, help="Configuration file.")
@click.option("--output", required=True, help="Output file path (.yaml or .docx).")
@click.option(
    "--format",
    type=click.Choice(["yaml", "docx"], case_sensitive=False),
    default=None,
    help="Output format (auto-detected from file extension if not specified).",
)
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@setup_command(xmi=XMI_OWN)
def export_notes(config_obj, debug, output, format):
    """Export EA model notes to YAML or DOCX format for editing."""
    from eaidl.notes_core import NotesCollector
    from eaidl.notes_formats import YamlFormatter, DocxFormatter

    # Auto-detect format from file extension if not specified
    if format is None:
        if output.endswith(".yaml") or output.endswith(".yml"):
            format = "yaml"
        elif output.endswith(".docx"):
            format = "docx"
        else:
            click.echo("Error: Cannot detect format from file extension. Use --format to specify yaml or docx.")
            return

    # Load model (an XMI source is read through a temporary .qea)
    with materialised(config_obj) as (model_config, _xmi):
        parser = ModelParser(model_config)
        try:
            packages = parser.load()

            # Collect notes
            click.echo("Collecting notes from model...")
            collector = NotesCollector(config_obj, packages)
            notes_export = collector.collect_all_notes()
        finally:
            parser.close()  # releases the temporary .qea before it is removed

    # Export to chosen format
    click.echo(f"Exporting {notes_export.metadata.note_count} notes to {output}...")
    if format == "yaml":
        YamlFormatter.export(notes_export, output)
    else:  # docx
        DocxFormatter.export(notes_export, output)

    click.echo(f"✓ Successfully exported {notes_export.metadata.note_count} notes to {output}")


@click.command()
@click.option("--config", required=True, help="Configuration file.")
@click.option("--input", required=True, help="Input file path (.yaml or .docx).")
@click.option(
    "--format",
    type=click.Choice(["yaml", "docx"], case_sensitive=False),
    default=None,
    help="Input format (auto-detected from file extension if not specified).",
)
@click.option("--dry-run/--no-dry-run", default=True, help="Dry run (no database changes).")
@click.option("--strict", is_flag=True, help="Fail on any checksum mismatch.")
@click.option("--report", default=None, help="Save detailed report to file (JSON).")
@click.option(
    "--output",
    default=None,
    type=click.Path(dir_okay=False, path_type=Path),
    help="XMI source only: file to write (default: <stem>.notes-imported.xmi next to the source).",
)
@click.option("--in-place", is_flag=True, help="XMI source only: rewrite the source file.")
@click.option("--allow-unverified", is_flag=True, help="XMI source only: write although the exporter is not verified.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@setup_command(xmi=XMI_OWN)
def import_notes(config_obj, debug, input, format, dry_run, strict, report, output, in_place, allow_unverified):
    """Import edited notes from YAML or DOCX back to EA database."""
    from eaidl.notes_core import NotesImporter
    from eaidl.notes_formats import YamlFormatter, DocxFormatter
    import json

    # Auto-detect format from file extension if not specified
    if format is None:
        if input.endswith(".yaml") or input.endswith(".yml"):
            format = "yaml"
        elif input.endswith(".docx"):
            format = "docx"
        else:
            click.echo("Error: Cannot detect format from file extension. Use --format to specify yaml or docx.")
            return

    dest = None
    if is_xmi(config_obj.database_url):
        if in_place and output is not None:
            raise click.UsageError("--in-place and --output are mutually exclusive.")
        source = xmi_path(config_obj.database_url)
        if not in_place:
            dest = output if output is not None else source.with_name(f"{source.stem}.notes-imported.xmi")
            if not dry_run and output is None and dest.exists():
                raise click.ClickException(f"{dest} already exists; remove it, or pass --output PATH or --in-place.")

    # Parse document
    click.echo(f"Parsing notes from {input}...")
    if format == "yaml":
        parsed_notes = YamlFormatter.parse(input)
    else:  # docx
        parsed_notes = DocxFormatter.parse(input)
    click.echo(f"Parsed {len(parsed_notes)} notes from document")

    def save_report(summary):
        """Save the detailed report, if requested."""
        if not report:
            return
        report_data = {
            "total_notes": summary.total_notes,
            "imported": summary.imported,
            "skipped_checksum": summary.skipped_checksum,
            "skipped_unchanged": summary.skipped_unchanged,
            "not_found": summary.not_found,
            "errors": summary.errors,
            "results": [
                {
                    "note_type": r.note_type.value,
                    "path": r.path,
                    "status": r.status.value,
                    "message": r.message,
                }
                for r in summary.results
            ],
        }
        with open(report, "w") as f:
            json.dump(report_data, f, indent=2)
        click.echo(f"\n📄 Detailed report saved to {report}")

    # An XMI source is imported into a temporary .qea, then patched back into the XMI
    with materialised(config_obj, warn_formats=False) as (model_config, xmi):
        # an XMI's format warnings, shown once here (dry run or not) and not repeated as Python warnings
        shown = format_warnings(xmi.backend.info) if xmi is not None else []
        for warning in shown:
            click.echo(warning, err=True)
        # Load model parser (for database access)
        parser = ModelParser(model_config)
        try:
            parser.load()  # Initialize session

            # Validate and import
            mode = "DRY RUN" if dry_run else "LIVE IMPORT"
            click.echo(f"\n{mode}: Validating and importing notes...")
            importer = NotesImporter(model_config, parser)
            summary = importer.validate_and_import(parsed_notes, dry_run=dry_run, strict=strict)
        finally:
            parser.close()  # releases the (temporary) .qea before it is patched back or removed

        # Print summary
        summary.print_report()

        if xmi is not None and not dry_run:
            if xmi.backend.info.status == "provisional":
                shown.insert(0, provisional_warning(xmi.backend.info))
                click.echo(shown[0], err=True)
            written = dest if dest is not None else xmi.backend.path
            try:
                with warnings.catch_warnings():
                    # shown above through click; not repeated as Python warnings
                    for warning in shown:
                        warnings.filterwarnings("ignore", message=re.escape(warning))
                    changes = write_back(xmi, dest, allow_unverified=allow_unverified)
            except XmiPatchError as exc:
                click.echo("\nThe import above was not applied: nothing was written to the XMI.", err=True)
                save_report(summary)
                # the flag lifts the exporter gate only: no hint when a format refusal stands either way
                unverified = "not verified" in str(exc) and "edits are refused" not in str(exc)
                hint = " (pass --allow-unverified to write anyway)" if unverified else ""
                raise click.ClickException(f"{exc}{hint}") from exc
            if changes.is_empty():
                click.echo("\nNo note changed; no XMI file written.")
            else:
                click.echo(f"\nWrote {len(changes.updates)} note change(s) to {written}")

    # Save detailed report if requested
    save_report(summary)


@click.command()
@click.option("--config", required=True, help="Configuration file.")
@click.option("--output", required=True, help="Output file path.")
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["yaml", "markdown"], case_sensitive=False),
    default="yaml",
    help="Output format (default: yaml).",
)
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option(
    "--diagrams-dir", default=None, help="Directory containing exported diagram images (relative to output file)."
)
@setup_command
def export_model(config_obj, debug, output, output_format, diagrams_dir):
    """Export full model structure to YAML or Markdown."""
    from eaidl.model_export import export_model_yaml, export_model_markdown

    parser = ModelParser(config_obj)
    model = parser.load()

    if config_obj.flatten_abstract_classes:
        flatten_abstract_classes(model)

    if output_format == "markdown":
        export_model_markdown(config_obj, parser, model, output, diagrams_dir=diagrams_dir)
    else:
        export_model_yaml(config_obj, parser, model, output)

    click.echo(f"Model exported to {output}")


@click.command("export-diagrams")
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--output", "-o", default=None, help="Output directory (default: current dir).")
@click.option(
    "--format",
    "output_format",
    default="yaml",
    type=click.Choice(["yaml", "json", "svg", "excalidraw"]),
    show_default=True,
    help="Serialisation format for the exported diagram AST.",
)
@click.option("--diagram-id", default=None, type=int, help="Export only this diagram ID.")
@setup_command
def export_diagrams(config_obj, debug, output, output_format, diagram_id):
    """Export EA-authored diagram layouts to a portable YAML/JSON AST.

    Each diagram is written to a separate file named
    ``<diagram_id>_<name>.<format>`` in the output directory.
    """
    import yaml
    from pathlib import Path
    from eaidl.native_diagram_extractor import NativeDiagramExtractor

    out_dir = Path(output) if output else Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)

    extractor = NativeDiagramExtractor.from_url(config_obj.database_url)
    try:
        if diagram_id is not None:
            diagrams = [extractor.extract_by_id(diagram_id)]
        else:
            diagrams = extractor.extract_all()
    finally:
        extractor.close()

    if not diagrams:
        click.echo("No diagrams found.")
        return

    for diag in diagrams:
        safe_name = "".join(c if c.isalnum() or c in "-_." else "_" for c in diag.name)
        filename = f"{diag.diagram_id}_{safe_name}.{output_format}"
        dest = out_dir / filename
        if output_format == "svg":
            from eaidl.native_diagram_svg import render_svg

            dest.write_text(render_svg(diag, config_obj.diagrams.native_diagram_style), encoding="utf-8")
        elif output_format == "excalidraw":
            from eaidl.native_diagram_excalidraw import render_excalidraw

            dest.write_text(render_excalidraw(diag, config_obj.diagrams.native_diagram_style), encoding="utf-8")
        elif output_format == "json":
            import json

            dest.write_text(json.dumps(diag.model_dump(), indent=2), encoding="utf-8")
        else:
            dest.write_text(yaml.dump(diag.model_dump(), allow_unicode=True, sort_keys=False), encoding="utf-8")

    click.echo(f"Exported {len(diagrams)} diagram(s) to {out_dir}")


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@setup_command
def spellcheck(config_obj, debug):
    """Generate a spelling report for the EA model."""
    from eaidl.validation.spellcheck import check_spelling, reset_backend
    from eaidl.tree_utils import traverse_packages

    if not config_obj.spellcheck.enabled:
        click.echo("Spellcheck is disabled in configuration")
        return

    # Reset backend to ensure clean state
    reset_backend()

    parser = ModelParser(config_obj)
    model = parser.load()

    sc = config_obj.spellcheck
    all_custom_words = list(sc.custom_words) + [a.lower() for a in config_obj.allowed_abbreviations]
    issues = []

    def check_and_collect(qualified_name: str, check_type: str, text: str):
        """Check text and collect issues."""
        if not text or not text.strip():
            return
        errors = check_spelling(
            text=text,
            language=sc.language,
            min_word_length=sc.min_word_length,
            custom_words=all_custom_words,
            backend=sc.backend,
        )
        for err in errors:
            suggestions = err.get("suggestions", [])
            sugg_str = ", ".join(suggestions[:3]) if suggestions else "?"
            issues.append(
                {
                    "path": qualified_name,
                    "check_type": check_type,
                    "word": err["word"],
                    "suggestions": sugg_str,
                }
            )

    def visit_package(pkg):
        ns = "::".join(pkg.namespace + [pkg.name]) if pkg.namespace else pkg.name
        if sc.check_identifiers:
            check_and_collect(ns, "name", pkg.name)
        if sc.check_notes:
            check_and_collect(ns, "notes", pkg.notes)

    def visit_class(cls, pkg):
        ns = "::".join(cls.namespace + [cls.name])
        if sc.check_identifiers:
            check_and_collect(ns, "name", cls.name)
        if sc.check_notes:
            check_and_collect(ns, "notes", cls.notes)

        # Check attributes
        for attr in cls.attributes:
            attr_path = f"{ns}.{attr.name}"
            if sc.check_identifiers:
                check_and_collect(attr_path, "name", attr.name)
            if sc.check_notes:
                check_and_collect(attr_path, "notes", attr.notes)

    traverse_packages(model, package_visitor=visit_package, class_visitor=visit_class)

    if not issues:
        click.echo("No spelling issues found")
        return

    # Calculate column widths for alignment
    max_path = max(len(i["path"]) for i in issues)
    max_word = max(len(i["word"]) for i in issues)

    for i in issues:
        path_col = i["path"].ljust(max_path)
        type_col = f"[{i['check_type']}]".ljust(7)  # [name] or [notes]
        word_col = i["word"].ljust(max_word)
        click.echo(f"  {path_col}  {type_col}  {word_col}  \u2192 {i['suggestions']}")

    # Count unique items with issues
    unique_items = len(set(i["path"] for i in issues))
    click.echo(f"\nFound {len(issues)} spelling issue(s) across {unique_items} item(s)")


@click.command()
@click.option("--config", default="config.yaml", help="Configuration file.")
@click.option("--debug", default=False, is_flag=True, help="Enable debug.")
@click.option("--output", "-o", required=True, help="Output catalogue YAML file.")
@setup_command(xmi=XMI_OWN)  # never opens the database
def catalogue(config_obj, debug, output):
    """Write the IDL stereotype catalogue (eacore catalogue format)."""
    from eaidl.catalogue import idl_catalogue

    idl_catalogue(config_obj).save_yaml(output)
    click.echo(f"Wrote {output}")


cli.add_command(run)
cli.add_command(change)
cli.add_command(diagram)
cli.add_command(packages)
cli.add_command(docs)
cli.add_command(import_schema)
cli.add_command(export_notes)
cli.add_command(import_notes)
cli.add_command(export_model)
cli.add_command(export_diagrams)
cli.add_command(spellcheck)
cli.add_command(catalogue)

if __name__ == "__main__":
    cli()
