"""Core notes collection and import logic shared between formats."""

import hashlib
from typing import Dict, List, Optional

from sqlalchemy import func

from eaidl.config import Configuration
from eaidl.html_utils import strip_html
from eaidl.load import ModelParser, base
from eaidl.model import _normalise_ea_guid, ModelAttribute, ModelClass, ModelPackage
from eaidl.tree_utils import traverse_packages
from eaidl.notes_markup import ea_to_markdown, markdown_checksum, merge_markdown, normalise_markdown
from eaidl.notes_model import (
    ImportStatus,
    ImportSummary,
    NoteImportResult,
    NoteMetadata,
    NotesExport,
    NotesExportMetadata,
    NoteType,
)


#: Note types whose row keeps the note in ``Notes`` (t_attribute, t_connector), not ``Note`` (t_object)
_NOTES_COLUMN = (NoteType.ATTRIBUTE_MAIN, NoteType.CONNECTOR_MAIN)


class NotesCollector:
    """Collects all notes from model into Pydantic-based exportable format."""

    def __init__(self, config: Configuration, model: List[ModelPackage]):
        self.config = config
        self.model = model
        self.notes: List[NoteMetadata] = []
        #: object id -> class, for every class in the exported packages
        self.classes_in_scope: Dict[int, ModelClass] = {}

    def collect_all_notes(self) -> NotesExport:
        """Walk entire model tree and collect all notes."""
        # Connector notes are exported for connectors between classes in scope
        scope = [package for package in self.model if package.name != "ext"]
        traverse_packages(scope, class_visitor=lambda cls, _pkg: self.classes_in_scope.setdefault(cls.object_id, cls))
        for package in self.model:
            if package.name == "ext":  # Skip generated ext package
                continue
            self._collect_package_notes(package)

        metadata = NotesExportMetadata(
            root_packages=self.config.root_packages,
            database_url=self.config.database_url,
            note_count=len(self.notes),
        )

        return NotesExport(metadata=metadata, notes=self.notes)

    def _collect_package_notes(self, package: ModelPackage, parent_path: str = ""):
        """Recursively collect notes from package tree."""
        path = f"{parent_path}/{package.name}" if parent_path else package.name

        # Package main note (always export, even if empty)
        self._add_note(
            note_type=NoteType.PACKAGE_MAIN,
            object_id=package.object_id,
            namespace=package.namespace,
            object_name=package.name,
            content_html=package.raw_notes,
            path=path,
            object_guid=package.guid,
        )

        # Package unlinked notes (free-floating notes in package)
        for idx, unlinked_note in enumerate(package.unlinked_notes):
            self._add_note(
                note_type=NoteType.PACKAGE_UNLINKED,
                object_id=package.package_id,
                note_id=unlinked_note.note_id,
                namespace=package.namespace,
                object_name=f"unlinked_{idx + 1}",
                content_html=unlinked_note.content_html,
                path=f"{path}/unlinked_{idx + 1}",
                object_guid=package.guid,
                note_guid=unlinked_note.guid,
            )

        # Class notes
        for cls in package.classes:
            self._collect_class_notes(cls, path)

        # Recurse to child packages
        for child in package.packages:
            self._collect_package_notes(child, path)

    def _collect_class_notes(self, cls: ModelClass, package_path: str):
        """Collect notes from a class and its attributes."""
        path = f"{package_path}/{cls.name}"

        # Class main note (always export, even if empty)
        self._add_note(
            note_type=NoteType.CLASS_MAIN,
            object_id=cls.object_id,
            namespace=cls.namespace,
            object_name=cls.name,
            content_html=cls.raw_notes,
            path=path,
            object_guid=cls.guid,
        )

        # Class linked notes
        for idx, linked_note in enumerate(cls.linked_notes):
            self._add_note(
                note_type=NoteType.CLASS_LINKED,
                object_id=cls.object_id,
                note_id=linked_note.note_id,
                namespace=cls.namespace,
                object_name=cls.name,
                content_html=linked_note.content_html,
                path=f"{path}/linked_{idx + 1}",
                object_guid=cls.guid,
                note_guid=linked_note.guid,
            )

        # Attribute notes
        for attr in cls.attributes:
            self._collect_attribute_notes(attr, path, cls.namespace)

        # Connector notes (each connector once, under its source class)
        self._collect_connector_notes(cls, path)

    def _collect_connector_notes(self, cls: ModelClass, class_path: str):
        """Collect the notes of the connectors from ``cls`` to a class in scope."""
        notes = []
        for connection in cls.connections:
            destination = self.classes_in_scope.get(connection.end_object_id)
            if destination is None:
                continue
            label = connection.name or f"{connection.connector_type} to {destination.name}"
            if not connection.name and connection.destination.role:
                label += f" as {connection.destination.role}"
            notes.append((label, connection.guid or "", connection))
        # ordered by label, then GUID: integer ids differ between a .qea and its XMI export
        for label, _guid, connection in sorted(notes, key=lambda n: (n[0], n[1])):
            self._add_note(
                note_type=NoteType.CONNECTOR_MAIN,
                object_id=connection.connector_id,
                namespace=cls.namespace,
                object_name=label,
                content_html=connection.raw_notes,
                path=f"{class_path}/connector:{label}",
                object_guid=connection.guid,
            )

    def _collect_attribute_notes(self, attr: ModelAttribute, class_path: str, parent_namespace: List[str]):
        """Collect notes from an attribute."""
        path = f"{class_path}/{attr.name}"

        # Attribute main note (always export, even if empty)
        self._add_note(
            note_type=NoteType.ATTRIBUTE_MAIN,
            object_id=attr.attribute_id,
            namespace=parent_namespace,
            object_name=attr.name,
            content_html=attr.raw_notes,
            path=path,
            object_guid=attr.guid,
        )

        # Attribute linked notes
        for idx, linked_note in enumerate(attr.linked_notes):
            self._add_note(
                note_type=NoteType.ATTRIBUTE_LINKED,
                object_id=attr.attribute_id,
                note_id=linked_note.note_id,
                namespace=parent_namespace,
                object_name=attr.name,
                content_html=linked_note.content_html,
                path=f"{path}/linked_{idx + 1}",
                object_guid=attr.guid,
                note_guid=linked_note.guid,
            )

    def _add_note(
        self,
        note_type: NoteType,
        object_id: int,
        namespace: List[str],
        object_name: str,
        content_html: Optional[str],
        path: str,
        note_id: Optional[int] = None,
        object_guid: Optional[str] = None,
        note_guid: Optional[str] = None,
    ):
        """Add a note to the collection with metadata.

        ``content_html`` is the note exactly as EA stores it: the checksum is taken of it, and the
        markdown is converted from it with :func:`ea_to_markdown`, which import can write back.
        """
        if content_html is None:
            content_html = ""
        content_md = ea_to_markdown(content_html)

        note = NoteMetadata(
            note_type=note_type,
            object_id=object_id,
            note_id=note_id,
            namespace=namespace,
            object_name=object_name,
            content_md=content_md,
            content_html=content_html,
            checksum=hashlib.md5(content_html.encode("utf-8")).hexdigest(),
            content_checksum=markdown_checksum(content_md),
            path=path,
            object_guid=object_guid,
            note_guid=note_guid,
        )
        self.notes.append(note)


class NotesImporter:
    """Validates and imports notes from Pydantic models to database."""

    def __init__(self, config: Configuration, parser: ModelParser):
        self.config = config
        self.parser = parser
        self.results: List[NoteImportResult] = []

    def validate_and_import(
        self, notes: List[NoteMetadata], dry_run: bool = True, strict: bool = False
    ) -> ImportSummary:
        """Validate each note and prepare imports.

        Args:
            notes: Notes parsed from document
            dry_run: If True, don't commit changes
            strict: If True, fail entire import on any checksum mismatch
        """
        self.results = []

        for note in notes:
            result = self._validate_note(note)
            self.results.append(result)

            if strict and result.status == ImportStatus.CHECKSUM_MISMATCH:
                raise ValueError(
                    f"Strict mode: Checksum mismatch for {note.path}\n" f"EA model changed since export. Cannot import."
                )

        # Generate summary
        summary = self._generate_summary()

        # Perform imports if not dry run
        if not dry_run:
            self._commit_imports()

        return summary

    def _result(self, note: NoteMetadata, status: ImportStatus, message: str, **extra) -> NoteImportResult:
        return NoteImportResult(
            note_type=note.note_type,
            object_id=note.object_id,
            note_id=note.note_id,
            path=note.path,
            status=status,
            message=message,
            object_guid=note.object_guid,
            note_guid=note.note_guid,
            **extra,
        )

    def _validate_note(self, note: NoteMetadata) -> NoteImportResult:
        """Validate a single note against current EA database.

        Returns ImportStatus indicating what to do with this note.
        """
        current_html = self._get_current_note_html(note)
        if current_html is None:
            return self._result(note, ImportStatus.NOT_FOUND, f"Object not found in database: {note.path}")

        new_md = normalise_markdown(note.content_md)
        current_md = ea_to_markdown(current_html)

        # A note the reviewer did not edit is never a conflict, whatever EA holds now
        if note.content_checksum is not None:
            edited = markdown_checksum(note.content_md) != note.content_checksum
        else:
            # A file from before content checksums: its markdown was made the old, lossy way
            edited = new_md not in (
                normalise_markdown(current_md),
                normalise_markdown(_legacy_markdown(note, current_html)),
            )
        if not edited or new_md == normalise_markdown(current_md):
            return self._result(note, ImportStatus.CONTENT_UNCHANGED, "Content unchanged")

        if note.content_checksum is None:
            # writing its lossy markdown back would lose EA formatting and could carry "_" for quotes
            return self._result(
                note,
                ImportStatus.CHECKSUM_MISMATCH,
                "Notes file from an older eaidl: export the notes again and redo this edit",
                old_content=current_md,
            )

        # Edited in the file: EA must still hold what was exported
        if hashlib.md5(current_html.encode("utf-8")).hexdigest() != note.checksum:
            return self._result(
                note,
                ImportStatus.CHECKSUM_MISMATCH,
                "Checksum mismatch: EA model changed since export",
                old_content=current_md,
            )

        return self._result(
            note,
            ImportStatus.SUCCESS,
            "Ready to import",
            old_content=current_md,
            new_content=note.content_md,
        )

    @staticmethod
    def _guid_matches(column, guid: str):
        """SQL filter comparing a stored ``{GUID}`` column with ``guid`` in EaGuid-normalised form."""
        normalised = _normalise_ea_guid(guid)
        return func.lower(func.replace(func.replace(column, "{", ""), "}", "")) == normalised

    def _find_row(self, note_type: NoteType, object_id, note_id, object_guid, note_guid):
        """Find the t_object / t_attribute / t_connector row a note targets.

        Uses the GUID when the notes file has one (``note_guid`` for Note-object types,
        otherwise ``object_guid``); falls back to ids only when the GUID is absent.
        """
        TObject = base.classes.t_object
        TAttribute = base.classes.t_attribute
        session = self.parser.session

        if note_type in (NoteType.PACKAGE_UNLINKED, NoteType.CLASS_LINKED, NoteType.ATTRIBUTE_LINKED):
            if note_guid:
                return session.query(TObject).filter(self._guid_matches(TObject.attr_ea_guid, note_guid)).first()
            return session.query(TObject).filter(TObject.attr_object_id == note_id).first()

        if note_type == NoteType.CONNECTOR_MAIN:
            TConnector = base.classes.t_connector
            if object_guid:
                return (
                    session.query(TConnector).filter(self._guid_matches(TConnector.attr_ea_guid, object_guid)).first()
                )
            return session.query(TConnector).filter(TConnector.attr_connector_id == object_id).first()

        if note_type == NoteType.ATTRIBUTE_MAIN:
            # attr_object_id is not unique (it is the parent class id), so a GUID is required
            if not object_guid:
                return None
            return session.query(TAttribute).filter(self._guid_matches(TAttribute.attr_ea_guid, object_guid)).first()

        if note_type in (NoteType.PACKAGE_MAIN, NoteType.CLASS_MAIN):
            if object_guid:
                return session.query(TObject).filter(self._guid_matches(TObject.attr_ea_guid, object_guid)).first()
            return session.query(TObject).filter(TObject.attr_object_id == object_id).first()

        return None

    def _get_current_note_html(self, note: NoteMetadata) -> Optional[str]:
        """Query current note content from EA database.

        Returns:
            str: The note content (may be empty string if no note)
            None: If the object was not found in database
        """
        row = self._find_row(note.note_type, note.object_id, note.note_id, note.object_guid, note.note_guid)
        if row is None:
            return None
        if note.note_type in _NOTES_COLUMN:
            return row.attr_notes or ""
        return row.attr_note or ""

    def _commit_imports(self):
        """Commit successful imports to database."""
        for result in self.results:
            if result.status != ImportStatus.SUCCESS:
                continue

            self._update_note_in_database(result)

        # Commit all changes
        self.parser.session.commit()

    def _update_note_in_database(self, result: NoteImportResult):
        """Write one edited note: only the edited parts change, the rest stays as EA stored it."""
        row = self._find_row(result.note_type, result.object_id, result.note_id, result.object_guid, result.note_guid)
        if row is None:
            return
        column = "attr_notes" if result.note_type in _NOTES_COLUMN else "attr_note"
        stored = getattr(row, column)
        updated = merge_markdown(stored or "", result.new_content)
        if updated != (stored or ""):
            setattr(row, column, updated)

    def _generate_summary(self) -> ImportSummary:
        """Generate import summary from results."""
        status_counts = {
            ImportStatus.SUCCESS: 0,
            ImportStatus.CHECKSUM_MISMATCH: 0,
            ImportStatus.CONTENT_UNCHANGED: 0,
            ImportStatus.NOT_FOUND: 0,
            ImportStatus.ERROR: 0,
        }

        for result in self.results:
            status_counts[result.status] += 1

        return ImportSummary(
            total_notes=len(self.results),
            imported=status_counts[ImportStatus.SUCCESS],
            skipped_checksum=status_counts[ImportStatus.CHECKSUM_MISMATCH],
            skipped_unchanged=status_counts[ImportStatus.CONTENT_UNCHANGED],
            not_found=status_counts[ImportStatus.NOT_FOUND],
            errors=status_counts[ImportStatus.ERROR],
            results=self.results,
        )


def _legacy_markdown(note: NoteMetadata, stored: str) -> str:
    """The markdown an eaidl before content checksums exported for ``stored``."""
    if note.note_type in (NoteType.PACKAGE_MAIN, NoteType.CLASS_MAIN, *_NOTES_COLUMN):
        return strip_html(strip_html(stored, special=True)) or ""
    return strip_html(stored) or ""
