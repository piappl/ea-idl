#!/usr/bin/env python3
"""
Export diagrams from Enterprise Architect to image formats using COM API.

Supported formats: PNG, BMP, JPG, GIF, EMF (vector)

This script supports both:
- Native Windows with Python + pywin32
- Linux with Wine + 32-bit Python + pywin32

The script automatically detects the platform and adjusts paths accordingly.

Requirements (Windows):
- Python 3.x (32-bit or 64-bit)
- pywin32 (pip install pywin32)
- EA model file (.qea or .eap)

Requirements (Linux with Wine):
- Wine 32-bit environment (WINEPREFIX=~/.wine32, WINEARCH=win32)
- Python 3.x 32-bit installed in Wine
- pywin32 installed in Wine Python
- EA model file (.qea or .eap)

Usage:
    # On Windows:
    python export_diagrams_wine.py --model C:\\path\\to\\model.qea --output .\\diagrams

    # On Linux with Wine:
    wine python.exe export_diagrams_wine.py --model /path/to/model.qea --output ./diagrams
"""

import argparse
import copy
import os
import platform
import re
import struct
import sys
import time

import win32com.client
import yaml
from pathlib import Path


def is_running_under_wine():
    """Detect if we're running under Wine (Linux with Wine) vs native Windows."""
    # Check if we're on Windows
    if platform.system() == "Windows":
        # Check if we're running under Wine by looking for Wine-specific environment
        # Wine sets WINEPREFIX and other Wine-specific variables
        if os.environ.get("WINEPREFIX") or os.environ.get("WINEARCH"):
            return True
        # Another check: Wine's sys.platform is still 'win32' but we can detect Wine DLLs
        # For simplicity, if on Windows and no Wine env vars, assume native Windows
        return False
    else:
        # On Linux/Unix, we must be using Wine to access win32com
        return True


def convert_to_windows_path(path_str):
    """Convert a path to Windows format.

    On Wine (Linux): Converts Unix paths to Wine Z: drive format
    On Windows: Returns path as-is (already in Windows format)

    Args:
        path_str: Path string (can be Unix or Windows format)

    Returns:
        Windows-formatted path string
    """
    if not path_str:
        return path_str

    is_wine = is_running_under_wine()

    if is_wine:
        # Running under Wine - convert Unix paths to Z: drive format
        if path_str.startswith("/"):
            # Unix absolute path - convert to Wine Z: drive
            return f"Z:{path_str.replace('/', '\\')}"
        else:
            # Already in Windows format or relative path
            return path_str
    else:
        # Native Windows - path should already be in Windows format
        # Convert forward slashes to backslashes if needed
        return path_str.replace("/", "\\")


def open_repository(model_path):
    """Open EA repository via COM API.

    Args:
        model_path: Path to the EA model file

    Returns:
        EA Repository object
    """
    try:
        print(f"Opening repository: {model_path}")

        # Create EA Repository object
        repo = win32com.client.Dispatch("EA.Repository")

        # Convert path to Windows format (Wine Z: drive on Linux, native on Windows)
        windows_path = convert_to_windows_path(model_path)

        # Open the file
        success = repo.OpenFile2(windows_path, "", "")
        if not success:
            print(f"ERROR: Failed to open repository at {windows_path}")
            sys.exit(1)

        print("Repository opened successfully")
        print(f"Models count: {repo.Models.Count}")

        # Try to get EA version info
        try:
            version = repo.LibraryVersion
            print(f"EA Library Version: {version}")
        except Exception:
            pass

        return repo
    except Exception as e:
        print(f"ERROR opening repository: {e}")
        sys.exit(1)


def get_element_diagrams(element, element_path, seen_diagram_ids):
    """Get diagrams from an element (composite diagrams and embedded diagrams).

    Elements like composite states can have child diagrams that are not
    directly accessible through package.Diagrams. These are accessed via:
    - element.CompositeDiagram - The linked child diagram for composite elements
    - element.Diagrams - Collection of diagrams embedded within the element

    Args:
        element: EA Element object
        element_path: List representing the path to this element
        seen_diagram_ids: Set of diagram IDs already collected (to avoid duplicates)

    Returns:
        List of diagram info dictionaries
    """
    diagrams = []

    # Check for CompositeDiagram (child diagram linked to composite elements like states)
    try:
        composite_diagram = element.CompositeDiagram
        if composite_diagram is not None:
            diagram_id = composite_diagram.DiagramID
            if diagram_id not in seen_diagram_ids:
                seen_diagram_ids.add(diagram_id)
                diagrams.append(
                    {
                        "diagram": composite_diagram,
                        "package_name": element.Name,
                        "package_path": element_path,
                        "diagram_name": composite_diagram.Name,
                        "diagram_id": diagram_id,
                        "diagram_guid": composite_diagram.DiagramGUID,
                        "type": composite_diagram.Type,
                        "source": "CompositeDiagram",
                    }
                )
    except Exception:
        # Element may not have CompositeDiagram property or it's not accessible
        pass

    # Check for Diagrams collection (diagrams embedded in the element)
    try:
        for i in range(element.Diagrams.Count):
            diagram = element.Diagrams.GetAt(i)
            diagram_id = diagram.DiagramID
            if diagram_id not in seen_diagram_ids:
                seen_diagram_ids.add(diagram_id)
                diagrams.append(
                    {
                        "diagram": diagram,
                        "package_name": element.Name,
                        "package_path": element_path,
                        "diagram_name": diagram.Name,
                        "diagram_id": diagram_id,
                        "diagram_guid": diagram.DiagramGUID,
                        "type": diagram.Type,
                        "source": "Element.Diagrams",
                    }
                )
    except Exception:
        # Element may not have Diagrams collection
        pass

    # Recursively check nested elements (element.Elements collection)
    try:
        for i in range(element.Elements.Count):
            nested_element = element.Elements.GetAt(i)
            nested_path = element_path + [nested_element.Name]
            diagrams.extend(get_element_diagrams(nested_element, nested_path, seen_diagram_ids))
    except Exception:
        # Element may not have Elements collection
        pass

    return diagrams


def get_all_diagrams(repo, package=None, package_path=None, seen_diagram_ids=None):
    """Recursively get all diagrams from a package, its sub-packages, and elements.

    This function collects diagrams from:
    1. Package.Diagrams - Diagrams directly in packages
    2. Element.CompositeDiagram - Child diagrams of composite elements (e.g., composite states)
    3. Element.Diagrams - Diagrams embedded within elements

    Args:
        repo: EA Repository object
        package: Current package to process (None to start from root)
        package_path: List of parent package names (for building hierarchy)
        seen_diagram_ids: Set of diagram IDs already collected (to avoid duplicates)

    Returns:
        List of diagram info dictionaries with package hierarchy
    """
    diagrams = []

    if seen_diagram_ids is None:
        seen_diagram_ids = set()

    if package is None:
        # Start from all models
        for i in range(repo.Models.Count):
            model = repo.Models.GetAt(i)
            # Start with model name as the root of the path
            diagrams.extend(get_all_diagrams(repo, model, package_path=[model.Name], seen_diagram_ids=seen_diagram_ids))
    else:
        # Initialize package_path if not provided
        if package_path is None:
            package_path = [package.Name]

        # Get diagrams from current package
        for i in range(package.Diagrams.Count):
            diagram = package.Diagrams.GetAt(i)
            diagram_id = diagram.DiagramID
            if diagram_id not in seen_diagram_ids:
                seen_diagram_ids.add(diagram_id)
                diagrams.append(
                    {
                        "diagram": diagram,
                        "package_name": package.Name,  # Immediate package name
                        "package_path": package_path,  # Full hierarchy as list
                        "diagram_name": diagram.Name,
                        "diagram_id": diagram_id,
                        "diagram_guid": diagram.DiagramGUID,
                        "type": diagram.Type,
                        "source": "Package.Diagrams",
                    }
                )

        # Get diagrams from elements in this package (composite diagrams, embedded diagrams)
        for i in range(package.Elements.Count):
            element = package.Elements.GetAt(i)
            element_path = package_path + [element.Name]
            diagrams.extend(get_element_diagrams(element, element_path, seen_diagram_ids))

        # Recurse into sub-packages
        for i in range(package.Packages.Count):
            sub_package = package.Packages.GetAt(i)
            # Extend the package path with the sub-package name
            sub_path = package_path + [sub_package.Name]
            diagrams.extend(
                get_all_diagrams(repo, sub_package, package_path=sub_path, seen_diagram_ids=seen_diagram_ids)
            )

    return diagrams


def sanitize_filename(name, max_length=200):
    """Convert a name to a safe cross-platform filename or directory name.

    Removes or replaces characters that are invalid in Windows and/or Linux filesystems.

    Args:
        name: The original name to sanitize
        max_length: Maximum length for the component (default 200)

    Returns:
        Sanitized name safe for both Windows and Linux filesystems
    """
    if not name:
        return "unnamed"

    safe_name = name

    # Windows forbidden characters: < > : " / \ | ? *
    # Linux forbidden characters: / and \0
    replacements = {
        "<": "",
        ">": "",
        ":": "_",
        '"': "",
        "/": "_",
        "\\": "_",
        "|": "_",
        "?": "",
        "*": "",
        "\0": "",
        "\r": "",
        "\n": "_",
        "\t": "_",
    }

    for old_char, new_char in replacements.items():
        safe_name = safe_name.replace(old_char, new_char)

    # Remove/replace control characters (ASCII 0-31) and DEL (127)
    safe_name = "".join(char if 32 <= ord(char) < 127 or ord(char) > 127 else "_" for char in safe_name)

    # Replace multiple consecutive underscores/spaces with single underscore
    safe_name = re.sub(r"[\s_]+", "_", safe_name)

    # Remove leading/trailing spaces, dots, and underscores
    safe_name = safe_name.strip(" ._")

    # Handle Windows reserved names (CON, PRN, AUX, NUL, COM1-9, LPT1-9)
    windows_reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
    }
    base_name = safe_name.split(".")[0] if "." in safe_name else safe_name
    if base_name.upper() in windows_reserved:
        safe_name = f"_{safe_name}"

    # Truncate to max length
    if len(safe_name) > max_length:
        safe_name = safe_name[:max_length].rstrip("_.")

    # Final check: ensure we have a valid name
    if not safe_name or safe_name in (".", ".."):
        safe_name = "unnamed"

    return safe_name


def diagram_relpath(diagram_info, ext="png"):
    """Relative path (from the output dir, forward slashes) of one diagram's export.

    File names are "<sanitized diagram name>__<diagram_id>.<ext>": the
    "__<diagram_id>" suffix makes every written path unique by construction,
    even when two diagrams share a package and a name. Consumers must read
    the "file" field of diagrams.yaml rather than re-deriving this path.
    """
    package_path = diagram_info.get("package_path") or [diagram_info.get("package_name", "")]
    components = [sanitize_filename(pkg) for pkg in package_path]
    stem = sanitize_filename(diagram_info["diagram_name"]) + f"__{diagram_info['diagram_id']}"
    return "/".join(components + [f"{stem}.{ext}"])


def png_size(path):
    """Return (width, height) read from a PNG's IHDR header, or None.

    Stdlib only (struct): this exporter runs under 32-bit Wine Python where
    Pillow is not available. Width and height are big-endian uint32 at byte
    offsets 16 and 20 of the file.
    """
    try:
        with open(path, "rb") as stream:
            header = stream.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack_from(">II", header, 16)


def export_diagram(repo, diagram_info, output_dir, formats=["png"]):
    """Export a single diagram to specified formats.

    The file is written as "<sanitized name>__<diagram_id>.<ext>" under the
    sanitized package directory, so the path is unique by construction even
    for duplicate diagram names. On success the function records "file" (the
    path relative to output_dir, forward slashes) in diagram_info, plus
    "width"/"height" (pixels from png_size) for PNG exports.

    Args:
        repo: EA Repository object
        diagram_info: Dictionary with diagram metadata
        output_dir: Output directory path
        formats: List of export formats
    """
    # Get diagram reference from repository
    diagram_id = diagram_info["diagram_id"]
    diagram = repo.GetDiagramByID(diagram_id)
    if not diagram:
        print(f"  WARNING: Could not get diagram object for ID {diagram_id}")
        return []

    # Sanitize diagram name for filesystem compatibility
    diagram_name = sanitize_filename(diagram_info["diagram_name"])

    # Build nested directory structure from package hierarchy
    package_path = diagram_info.get("package_path", [diagram_info["package_name"]])
    sanitized_path_components = [sanitize_filename(pkg) for pkg in package_path]

    # Create nested package directory structure
    package_dir = Path(output_dir)
    for component in sanitized_path_components:
        package_dir = package_dir / component
    package_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for fmt in formats:
        # Determine file extension
        # PutDiagramImageToFile supports:
        #   Type 0 = EMF/WMF (Windows Metafile)
        #   Type 1 = follows extension for raster formats: .bmp, .jpg, .gif, .png, .tga
        # Note: SVG is NOT supported by PutDiagramImageToFile
        fmt_lower = fmt.lower()
        if fmt_lower == "png":
            ext = "png"
            file_type_code = 1  # Follow extension
            max_wait = 2
        elif fmt_lower == "bmp":
            ext = "bmp"
            file_type_code = 1  # Follow extension
            max_wait = 2
        elif fmt_lower in ["jpg", "jpeg"]:
            ext = "jpg"
            file_type_code = 1  # Follow extension
            max_wait = 2
        elif fmt_lower == "gif":
            ext = "gif"
            file_type_code = 1  # Follow extension
            max_wait = 2
        elif fmt_lower == "emf":
            ext = "emf"
            file_type_code = 0  # Windows Metafile
            max_wait = 2
        else:
            print(f"WARNING: Unsupported format {fmt}, skipping")
            continue

        # Build output path
        output_path = package_dir / f"{diagram_name}__{diagram_id}.{ext}"

        # Convert to Windows path (Wine Z: drive on Linux, native on Windows)
        abs_path = str(output_path.absolute())
        windows_output_path = convert_to_windows_path(abs_path)

        try:
            # Open diagram programmatically
            repo.OpenDiagram(diagram.DiagramID)
            time.sleep(0.1)

            # Try to refresh the diagram
            try:
                diagram.RepositionDiagramObject(0, True)
            except Exception as e:
                print(f"  {type(e).__name__}: {e}")

            time.sleep(0.05)

            # Get the Project interface for export
            project = repo.GetProjectInterface()

            # Use PutDiagramImageToFile method
            # Signature: PutDiagramImageToFile(DiagramGUID, FileName, FileType)
            # FileType: 0=EMF/WMF, 1=follows extension for raster formats only (.bmp, .jpg, .gif, .png, .tga)
            # Note: SVG is NOT supported by this method
            project.PutDiagramImageToFile(diagram.DiagramGUID, windows_output_path, file_type_code)

            # Wait for file to be written
            wait_interval = 0.2
            waited = 0

            while waited < max_wait:
                if Path(output_path).exists():
                    break
                time.sleep(wait_interval)
                waited += wait_interval

            # Check if file was created
            if Path(output_path).exists():
                file_size = Path(output_path).stat().st_size
                print(f"  Exported: {output_path} ({file_size} bytes)")
                if ext == "png":
                    diagram_info["file"] = diagram_relpath(diagram_info, "png")
                    dims = png_size(output_path)
                    if dims is not None:
                        diagram_info["width"], diagram_info["height"] = dims
                else:
                    if "file" not in diagram_info:
                        diagram_info["file"] = diagram_relpath(diagram_info, ext)
                results.append(str(output_path))
            else:
                print(f"  FAILED: {output_path} (waited {waited:.1f}s)")
        except Exception as e:
            print(f"  ERROR exporting {diagram_name} as {fmt}:")
            print(f"    {type(e).__name__}: {e}")

    return results


def main():
    parser = argparse.ArgumentParser(
        description="Export EA diagrams to image formats via COM API (supports Windows and Linux/Wine)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Windows - Export all diagrams from a model
  python export_diagrams_wine.py --model C:\\path\\to\\model.qea --output .\\diagrams

  # Linux/Wine - Export all diagrams from a model
  wine python.exe export_diagrams_wine.py --model /path/to/model.qea --output ./diagrams

  # Export as EMF (vector format)
  python export_diagrams_wine.py --model /path/to/model.qea --output ./diagrams --formats emf

  # Filter by package name
  python export_diagrams_wine.py --model /path/to/model.qea --output ./diagrams --package-filter "Core"
        """,
    )

    parser.add_argument(
        "--model",
        required=True,
        help="Path to EA model file (.qea or .eap). On Linux, Unix paths are auto-converted to Wine Z: drive.",
    )

    parser.add_argument("--output", help="Output directory for exported diagrams (required unless --list-only)")

    parser.add_argument(
        "--formats",
        nargs="+",
        default=["png"],
        choices=["png", "bmp", "jpg", "gif", "emf"],
        help="Export formats (default: png). EMF is vector format (Windows Metafile).",
    )

    parser.add_argument(
        "--package-filter", help="Only export diagrams from packages containing this string (case-insensitive)"
    )

    parser.add_argument(
        "--diagram-filter", help="Only export diagrams with names containing this string (case-insensitive)"
    )

    parser.add_argument("--diagram-guid", help="Only export diagram(s) with this exact GUID (case-insensitive)")

    parser.add_argument("--list-only", action="store_true", help="List diagrams without exporting")

    args = parser.parse_args()

    # Validate arguments
    if not args.list_only and not args.output:
        parser.error("--output is required unless --list-only is specified")

    if not args.model:
        parser.error("--model is required")

    # Open repository
    repo = open_repository(args.model)

    # Get all diagrams
    print("\nDiscovering diagrams...")
    all_diagrams = get_all_diagrams(repo)
    print(f"Found {len(all_diagrams)} diagrams")

    # Apply filters
    filtered_diagrams = all_diagrams

    if args.package_filter:
        # Filter by any package in the hierarchy path
        filtered_diagrams = [
            d
            for d in filtered_diagrams
            if any(args.package_filter.lower() in pkg.lower() for pkg in d.get("package_path", [d["package_name"]]))
        ]
        print(f"After package filter: {len(filtered_diagrams)} diagrams")

    if args.diagram_filter:
        filtered_diagrams = [d for d in filtered_diagrams if args.diagram_filter.lower() in d["diagram_name"].lower()]
        print(f"After diagram filter: {len(filtered_diagrams)} diagrams")

    if args.diagram_guid:
        filtered_diagrams = [d for d in filtered_diagrams if args.diagram_guid.lower() in d["diagram_guid"].lower()]
        print(f"After GUID filter: {len(filtered_diagrams)} diagrams")

    # List or export
    if args.list_only:
        print("\nDiagrams:")
        for d in filtered_diagrams:
            # Show full package hierarchy path
            package_path = d.get("package_path", [d["package_name"]])
            full_path = " > ".join(package_path)
            source = d.get("source", "Package.Diagrams")
            print(f"  [{full_path}] {d['diagram_name']}")
            print(f"    GUID: {d['diagram_guid']}")
            print(f"    ID: {d['diagram_id']}, Type: {d['type']}, Source: {source}")
    else:
        print(f"\nExporting {len(filtered_diagrams)} diagrams to {args.output}...")

        # Create output directory
        Path(args.output).mkdir(parents=True, exist_ok=True)

        exported_count = 0
        for i, diagram_info in enumerate(filtered_diagrams, 1):
            # Show full package hierarchy path
            package_path = diagram_info.get("package_path", [diagram_info["package_name"]])
            full_path = "/".join(package_path)
            print(f"\n[{i}/{len(filtered_diagrams)}] {full_path}/{diagram_info['diagram_name']}")
            results = export_diagram(repo, diagram_info, args.output, args.formats)
            if results:
                exported_count += 1

        # Fill in "file" for every diagram the export loop did not record one
        # for (filtered-out or failed entries get the deterministic path, no
        # size fields).
        primary_ext = (
            "png" if "png" in args.formats else {"jpeg": "jpg"}.get(args.formats[0].lower(), args.formats[0].lower())
        )
        for item in all_diagrams:
            if "file" not in item:
                item["file"] = diagram_relpath(item, primary_ext)

        # Write the manifest after the export so each entry carries its "file"
        # (and "width"/"height" for PNGs).
        meta = []
        for item in all_diagrams:
            diagram = copy.copy(item)
            del diagram["diagram"]  # win32 com object....
            meta.append(diagram)
        with open(Path(args.output) / "diagrams.yaml", "w") as file:
            yaml.dump(meta, file, sort_keys=False)

        print(f"\n{'='*60}")
        print(f"Export complete: {exported_count}/{len(filtered_diagrams)} diagrams exported successfully")

    # Close repository
    repo.CloseFile()
    print("\nRepository closed")


if __name__ == "__main__":
    main()
