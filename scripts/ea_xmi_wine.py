"""Export and import EA packages as XMI through EA's COM API (native Windows or Wine).

Run it through ``ea_xmi.sh``, which picks native Python or Wine's 32-bit Python, like
``export_diagrams.sh``. EA must be installed and the model must not be open in EA.

Commands:
    export       --model M.qea --package GUID --output OUT.xmi [--xmi-type N] [--no-diagrams]
    import       --model M.qea --package GUID --input IN.xmi [--strip-guids]
    tree         --model M.qea
    probe-types  --model M.qea --package GUID --output DIR [--max-type N]

``import`` gives EA the package GUID it should import at, as in "Import Package from XMI" on
that package. ``tree`` prints the package tree, so a duplicated package after an import shows up.
``probe-types`` exports the package once per EnumXMIType value and prints the XMI version each
one produces. Use it when ``export`` reports a version other than the one expected.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_diagrams_wine import convert_to_windows_path, open_repository  # noqa: E402

#: EnumXMIType value believed to be xmiEA21 ("XMI 2.1"); `export` checks the result.
DEFAULT_XMI_TYPE = 11


def xmi_header(path):
    """XML declaration encoding, xmi version and the xmi:Documentation tag from the file's start."""
    head = Path(path).read_bytes()[:4096].decode("latin-1")
    encoding = re.search(r"encoding=[\"']([^\"']+)[\"']", head)
    version = re.search(r'xmi[:.]version="([^"]+)"', head)
    documentation = re.search(r"<xmi:Documentation[^>]*>|<XMI\.documentation>.*?</XMI\.documentation>", head, re.S)
    return {
        "encoding": encoding.group(1) if encoding else None,
        "xmi_version": version.group(1) if version else None,
        "documentation": documentation.group(0) if documentation else None,
    }


def export_package(repo, package_guid, output, xmi_type, diagrams):
    project = repo.GetProjectInterface()
    xml_guid = project.GUIDtoXML(package_guid)
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # ExportPackageXMI(PackageGUID, XMIType, DiagramXML, DiagramImage, FormatXML, UseDTD, FileName)
    result = project.ExportPackageXMI(
        xml_guid, xmi_type, 1 if diagrams else 0, -1, 1, 0, convert_to_windows_path(str(output))
    )
    if result:
        print(f"EA says: {result}")
    if not output.exists():
        print(f"FAIL export: {output} was not written. GetLastError: {project.GetLastError()}")
        return None
    header = xmi_header(output)
    print(f"OK   export xmi-type={xmi_type} -> {output}")
    for key, value in header.items():
        print(f"     {key}: {value}")
    return header


def cmd_export(repo, args):
    header = export_package(repo, args.package, args.output, args.xmi_type, not args.no_diagrams)
    if header is None:
        return 1
    if args.expect_version and header["xmi_version"] != args.expect_version:
        print(
            f"FAIL expected XMI {args.expect_version}, got {header['xmi_version']}. "
            "Run probe-types to find the right --xmi-type."
        )
        return 1
    return 0


def cmd_import(repo, args):
    project = repo.GetProjectInterface()
    xml_guid = project.GUIDtoXML(args.package)
    source = convert_to_windows_path(str(Path(args.input).resolve()))
    # ImportPackageXMI(PackageGUID, Filename, ImportDiagrams, StripGUID)
    result = project.ImportPackageXMI(xml_guid, source, 1, 1 if args.strip_guids else 0)
    print(f"EA says: {result!r}")
    last_error = project.GetLastError()
    if last_error:
        print(f"GetLastError: {last_error}")
    print(f"OK   import {args.input} at {args.package}")
    repo.RefreshModelView(0)
    print_tree(repo)
    return 0


def print_tree(repo):
    def walk(package, depth):
        print(f"     {'  ' * depth}{package.Name}  {package.PackageGUID}  id={package.PackageID}")
        for index in range(package.Packages.Count):
            walk(package.Packages.GetAt(index), depth + 1)

    print("     package tree:")
    for index in range(repo.Models.Count):
        walk(repo.Models.GetAt(index), 0)


def cmd_tree(repo, _args):
    print_tree(repo)
    return 0


def cmd_probe(repo, args):
    out = Path(args.output)
    for xmi_type in range(args.max_type + 1):
        try:
            header = export_package(repo, args.package, out / f"type{xmi_type:02d}.xmi", xmi_type, True)
        except Exception as exc:  # EA raises for values it does not know
            print(f"FAIL xmi-type={xmi_type}: {exc}")
            continue
        if header:
            print(f"PROBE type={xmi_type} version={header['xmi_version']}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("export")
    p.add_argument("--model", required=True)
    p.add_argument("--package", required=True, help="Package GUID, e.g. {753A4DFC-...}")
    p.add_argument("--output", required=True)
    p.add_argument("--xmi-type", type=int, default=DEFAULT_XMI_TYPE)
    p.add_argument("--expect-version", default="2.1", help="Fail unless the file has this xmi:version ('' = any)")
    p.add_argument("--no-diagrams", action="store_true")

    p = sub.add_parser("import")
    p.add_argument("--model", required=True)
    p.add_argument("--package", required=True, help="Package GUID to import at")
    p.add_argument("--input", required=True)
    p.add_argument("--strip-guids", action="store_true")

    p = sub.add_parser("tree")
    p.add_argument("--model", required=True)

    p = sub.add_parser("probe-types")
    p.add_argument("--model", required=True)
    p.add_argument("--package", required=True)
    p.add_argument("--output", required=True, help="Directory for typeNN.xmi files")
    p.add_argument("--max-type", type=int, default=25)

    args = parser.parse_args()
    repo = open_repository(str(Path(args.model).resolve()))
    try:
        handler = {"export": cmd_export, "import": cmd_import, "tree": cmd_tree, "probe-types": cmd_probe}
        return handler[args.command](repo, args)
    finally:
        repo.CloseFile()
        try:
            repo.Exit()  # otherwise EA can stay alive under Wine and repeated runs exhaust window handles
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
