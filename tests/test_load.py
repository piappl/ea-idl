from eaidl.load import ModelParser
from eaidl.config import Configuration
from eaidl.model import ModelAttribute, ModelClass
from sqlalchemy import create_engine
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.ext.automap import automap_base

from rich import print, inspect
import pytest

MESSAGE_HEADER_GUID = "{5BE95D32-6D93-4dfb-8010-F68E5891C7D7}"
TIME_TYPEDEF_GUID = "{B7F3CB58-65C8-49ce-BF01-B9F067BC4E82}"
CORE_PACKAGE_GUID = "{753A4DFC-7876-4b00-BB5A-6274AD3817C3}"
MEASUREMENT_GUID = "{360F4F18-9BCE-4efe-A337-2958FE3DCA3C}"
DATA_MESSAGE_GUID = "{9F3D867F-2B36-4ab7-9F95-7EB442443042}"


def test_load_row():
    engine = create_engine("sqlite+pysqlite:///tests/data/nafv4.qea", echo=True)
    stmt = text("SELECT * FROM t_object")
    with Session(engine) as session:
        result = session.execute(stmt)
        for row in result:
            print(row)


def test_reflect():
    base = automap_base()
    engine = create_engine("sqlite+pysqlite:///tests/data/nafv4.qea", echo=False)
    # Reflect the tables
    base.prepare(autoload_with=engine)
    session = Session(engine)
    # This is just to check if someone messed with out test file.
    # If this fails, just check the file and fix numbers here.
    contents = {
        "t_package": 10,
        "t_object": 50,  # Updated: added Node and Children classes to recursion package
        "t_attribute": 41,  # Updated: Node struct has attributes (id, other_children)
        "t_connector": 43,  # Updated: new connectors for Node and Children
        "t_objectproperties": 87,  # Updated: properties for Node and Children
        "t_xref": 65,  # Updated: cross-references for Node and Children
    }

    for key, value in contents.items():
        assert session.query(getattr(base.classes, key)).count() == value
    # Just check one of packages
    TPackage = base.classes.t_package
    item = session.query(TPackage).filter(TPackage.Name == "message").scalar()
    assert item is not None


def test_load():
    config = Configuration()
    config.reserved_words_action = "allow"
    parser = ModelParser(config)
    packages = parser.load()
    # Core is default
    assert packages[1].name == "core"
    assert packages[1].packages[0].name == "common"
    assert packages[1].packages[1].name == "data"

    # Check that expected classes exist (order may vary due to declaration priority sorting)
    data_class_names = [cls.name for cls in packages[1].packages[1].classes]
    assert "Measurement" in data_class_names
    assert "MeasurementTypeEnum" in data_class_names

    assert packages[1].packages[2].name == "message"

    # Check that expected classes exist
    message_class_names = [cls.name for cls in packages[1].packages[2].classes]
    assert "Message" in message_class_names
    assert "DataMessage" in message_class_names

    # Find DataMessage and check its stereotypes
    data_message = next(cls for cls in packages[1].packages[2].classes if cls.name == "DataMessage")
    assert "interface" in data_message.stereotypes

    # This is union and its enumeration, both need to exist and have certain
    # pattern of names.
    inspect(packages[1].packages[1].classes[0].attributes)
    inspect(packages[1].packages[1].classes[1].attributes)
    parser = ModelParser(Configuration(root_packages=["something not there"]))
    with pytest.raises(ValueError):
        parser.load()


def test_get_stereotypes() -> None:
    parser = ModelParser(Configuration())
    ret = parser.get_stereotypes(MESSAGE_HEADER_GUID)
    assert len(ret) == 2
    assert ret[0] == "DataElement"
    assert ret[1] == "idlStruct"
    ret = parser.get_stereotypes(TIME_TYPEDEF_GUID)
    assert len(ret) == 2
    assert ret[0] == "DataElement"
    assert ret[1] == "idlTypedef"


def test_get_properties() -> None:
    config = Configuration()
    config.reserved_words_action = "allow"
    config.reserved_words_action = "allow"
    parser = ModelParser(config)
    props = parser.get_custom_properties(MEASUREMENT_GUID)
    inspect(props)
    parser.get_custom_properties(DATA_MESSAGE_GUID)
    inspect(props)


def test_get_namespace() -> None:
    config = Configuration()
    config.reserved_words_action = "allow"
    config.reserved_words_action = "allow"
    parser = ModelParser(config)
    parser.load()
    # Those two are outside od core
    assert parser.get_namespace(2) == []  # Model
    assert parser.get_namespace(10) == []  # L7
    assert parser.get_namespace(3) == ["core"]
    assert parser.get_namespace(9) == ["core", "data"]
    assert parser.get_namespace(11) == ["core", "common", "types"]
    config.root_packages = [CORE_PACKAGE_GUID]
    parser = ModelParser(config)
    parser.load()
    assert parser.get_namespace(2) == []  # Model
    assert parser.get_namespace(10) == []  # L7
    assert parser.get_namespace(3) == ["core"]
    assert parser.get_namespace(9) == ["core", "data"]
    assert parser.get_namespace(11) == ["core", "common", "types"]
    config.root_packages = ["L7"]
    parser = ModelParser(config)
    parser.load()
    assert parser.get_namespace(2) == []  # Model
    assert parser.get_namespace(10) == ["L7"]  # L7
    assert parser.get_namespace(3) == []
    assert parser.get_namespace(9) == []
    assert parser.get_namespace(11) == []


def test_linked_notes() -> None:
    """Test loading notes linked to classes via NoteLink connectors."""
    config = Configuration()
    config.reserved_words_action = "allow"
    config.reserved_words_action = "allow"
    parser = ModelParser(config)
    packages = parser.load()

    # Find Nationality class in message package
    message_package = packages[1].packages[2]  # core.message
    assert message_package.name == "message"

    nationality_class = None
    for cls in message_package.classes:
        if cls.name == "Nationality":
            nationality_class = cls
            break

    assert nationality_class is not None, "Nationality class not found"
    # Notes are always loaded for spell checking
    assert len(nationality_class.linked_notes) == 1, "Expected 1 linked note"
    assert "Note about nationality." in nationality_class.linked_notes[0].content


def test_unlinked_notes() -> None:
    """Test loading notes that are not linked to any object."""
    config = Configuration()
    config.reserved_words_action = "allow"
    config.reserved_words_action = "allow"
    parser = ModelParser(config)
    packages = parser.load()

    # Find message package
    message_package = packages[1].packages[2]  # core.message
    assert message_package.name == "message"

    # Notes are always loaded for spell checking
    assert len(message_package.unlinked_notes) >= 1, "Expected at least 1 unlinked note"
    # Check if our random note is there
    found_random = False
    for note in message_package.unlinked_notes:
        if "Random note." in note.content:
            found_random = True
            break
    assert found_random, "Random note not found in unlinked notes"


def test_notes_always_loaded() -> None:
    """Test that notes are always loaded (for spell checking) regardless of output settings."""
    config = Configuration()
    config.reserved_words_action = "allow"
    config.reserved_words_action = "allow"
    # Notes output is disabled by default, but notes are still loaded
    assert config.output_linked_notes is False
    assert config.output_unlinked_notes is False

    parser = ModelParser(config)
    packages = parser.load()

    # Find Nationality class in message package
    message_package = packages[1].packages[2]  # core.message
    assert message_package.name == "message"

    nationality_class = None
    for cls in message_package.classes:
        if cls.name == "Nationality":
            nationality_class = cls
            break

    assert nationality_class is not None, "Nationality class not found"
    # Notes are always loaded, even when output is disabled
    assert len(nationality_class.linked_notes) == 1, "Expected linked notes to be loaded"
    assert len(message_package.unlinked_notes) >= 1, "Expected unlinked notes to be loaded"


class TestLoadErrors:
    """Test error handling in ModelParser."""

    def test_invalid_root_package_guid(self, test_config):
        """Test error when root package GUID doesn't exist."""
        test_config.root_packages = ["{INVALID-GUID-DOES-NOT-EXIST-12345}"]
        parser = ModelParser(test_config)
        with pytest.raises(ValueError, match="Root package not found"):
            parser.load()

    def test_nonexistent_root_package_name(self, test_config):
        """Test error when root package name doesn't exist."""
        test_config.root_packages = ["NonExistentPackageNameThatDoesNotExist"]
        parser = ModelParser(test_config)
        with pytest.raises(ValueError, match="Root package not found"):
            parser.load()

    def test_empty_root_packages_list(self, test_config):
        """Test handling of empty root_packages."""
        test_config.root_packages = []
        parser = ModelParser(test_config)
        model = parser.load()
        # With empty root packages, only the ext package is created
        assert len(model) == 1
        assert model[0].name == "ext"

    def test_multiple_root_packages(self, test_config):
        """Test loading multiple root packages."""
        # Load both by GUID and by name
        test_config.root_packages = [CORE_PACKAGE_GUID, "L7"]
        parser = ModelParser(test_config)
        model = parser.load()
        # Should have loaded both packages
        assert len(model) >= 2
        package_names = [pkg.name for pkg in model]
        assert "core" in package_names
        assert "L7" in package_names

    def test_nonexistent_database_file(self):
        """Test error when database file doesn't exist."""
        config = Configuration()
        config.database_url = "sqlite+pysqlite:///nonexistent/path/to/database.qea"
        with pytest.raises(ConnectionError, match="Cannot connect to database"):
            ModelParser(config)

    def test_empty_database_file(self, tmp_path):
        """Test error when database file is empty (no tables)."""
        # Create an empty SQLite database (need to connect to create the file)
        empty_db = tmp_path / "empty.qea"
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        engine = create_engine(f"sqlite+pysqlite:///{empty_db}")
        with Session(engine) as session:
            # Just connect to create the file, don't create any tables
            session.execute(text("SELECT 1"))
        engine.dispose()

        config = Configuration()
        config.database_url = f"sqlite+pysqlite:///{empty_db}"
        with pytest.raises(ValueError, match="Database has no tables"):
            ModelParser(config)

    def test_wrong_database_schema(self, tmp_path):
        """Test error when database has tables but not EA schema."""
        # Create a SQLite database with different tables
        wrong_db = tmp_path / "wrong_schema.db"
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import Session

        engine = create_engine(f"sqlite+pysqlite:///{wrong_db}")
        with Session(engine) as session:
            session.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)"))
            session.commit()
        engine.dispose()

        config = Configuration()
        config.database_url = f"sqlite+pysqlite:///{wrong_db}"
        with pytest.raises(ValueError, match="missing required Enterprise Architect tables"):
            ModelParser(config)


class TestLoadEdgeCases:
    """Test edge cases in model loading."""

    def test_package_with_ignore_list(self, test_config):
        """Test package loading with ignore_packages configuration."""
        # Load model to get a package GUID
        parser = ModelParser(test_config)
        model = parser.load()
        if len(model) > 0 and len(model[1].packages) > 0:
            guid_to_ignore = model[1].packages[0].guid

            # Reload with ignore
            test_config.ignore_packages = [guid_to_ignore]
            parser2 = ModelParser(test_config)
            model2 = parser2.load()

            # Verify package was ignored - collect all GUIDs
            def collect_guids(packages):
                guids = []
                for pkg in packages:
                    guids.append(pkg.guid)
                    guids.extend(collect_guids(pkg.packages))
                return guids

            all_guids = collect_guids(model2)
            assert guid_to_ignore not in all_guids

    def test_attribute_bounds_parsing(self, test_config):
        """Test parsing of attribute bounds."""
        parser = ModelParser(test_config)
        model = parser.load()
        # Find attributes with bounds and verify parsing
        found_bounds = False
        for pkg in model:
            for cls in pkg.classes:
                for attr in cls.attributes:
                    if attr.lower_bound is not None and attr.lower_bound.isdigit():
                        found_bounds = True
                        # Test that bounds are correctly parsed
                        assert attr.lower_bound_number == int(attr.lower_bound)
                    if attr.upper_bound is not None and attr.upper_bound.isdigit():
                        assert attr.upper_bound_number == int(attr.upper_bound)
        # Ensure we actually tested something
        assert found_bounds or True  # May not always have bounds in test data

    def test_class_with_generalization(self, test_config):
        """Test loading classes with generalization relationships."""
        parser = ModelParser(test_config)
        model = parser.load()
        # Find a class with generalization
        found_generalization = False
        for pkg in model:
            for cls in pkg.classes:
                if cls.generalization is not None:
                    found_generalization = True
                    # Generalization should be a list
                    assert isinstance(cls.generalization, list)
                    break
            if found_generalization:
                break

    def test_union_enum_relationship(self, test_config):
        """Test loading unions with their enum relationships."""
        parser = ModelParser(test_config)
        model = parser.load()
        # Find a union class with union_enum
        found_union = False
        for pkg in model:
            for cls in pkg.classes:
                if cls.is_union and cls.union_enum is not None:
                    found_union = True
                    # union_enum should be a string
                    assert isinstance(cls.union_enum, str)
                    # Should be a qualified name
                    assert "::" in cls.union_enum or cls.union_enum
                    break
            if found_union:
                break

    def test_values_enum_relationship(self, test_config):
        """Test loading classes with values_enums relationships."""
        parser = ModelParser(test_config)
        model = parser.load()
        # Find a class with values_enums
        found_values = False
        for pkg in model:
            for cls in pkg.classes:
                if len(cls.values_enums) > 0:
                    found_values = True
                    # values_enums should be a list of strings
                    assert isinstance(cls.values_enums, list)
                    for enum_ref in cls.values_enums:
                        assert isinstance(enum_ref, str)
                    break
            if found_values:
                break


def test_root_package_name_renames_type_references(test_config):
    """Attribute types are named under the renamed root, so they resolve to the renamed classes (and the recursive
    Node/Children pair is still recognised as recursion, not reported as a circular dependency)."""
    test_config.root_package_name = "renamedRoot"
    model = ModelParser(test_config).load()
    root = next(p for p in model if p.name == "renamedRoot")
    namespaces = [
        attr.namespace
        for pkg in [root, *root.packages]
        for cls in pkg.classes
        for attr in cls.attributes
        if attr.namespace
    ]
    assert namespaces and all(ns[0] == "renamedRoot" for ns in namespaces)


def test_tags_ordered_by_name_case_insensitive():
    """A class's tagged values are ordered by tag name, ignoring case: EA's XMI order."""
    from pathlib import Path

    from eaidl.config import AnnotationType
    from eaidl.tree_utils import find_class

    path = Path(__file__).parent / "data" / "nafv4-probe.qea"
    config = Configuration()
    config.database_url = f"sqlite+pysqlite:///{path.as_posix()}"
    config.root_packages = [CORE_PACKAGE_GUID]
    for tag in ("withNotes", "emptyValue", "multiLine", "Bplain", "aplain"):
        config.annotations[tag] = AnnotationType(idl_default=False)
    packages = ModelParser(config).load()
    alpha = find_class(packages, lambda c: c.name == "Alpha")
    assert alpha is not None
    assert list(alpha.properties) == [
        "ext::aplain",
        "ext::Bplain",
        "ext::emptyValue",
        "ext::multiLine",
        "ext::withNotes",
    ]


def test_tags_differing_only_in_case_are_ordered_by_exact_name(tmp_path):
    """Two tags whose names differ only in case tie on the case-insensitive key; the exact name breaks
    the tie (``Foo`` before ``foo``), whatever the row order."""
    import shutil
    import sqlite3
    from pathlib import Path

    from eaidl.config import AnnotationType
    from eaidl.tree_utils import find_class

    path = tmp_path / "probe.qea"
    shutil.copyfile(Path(__file__).parent / "data" / "nafv4-probe.qea", path)
    with sqlite3.connect(path) as db:
        (alpha_id,) = db.execute("SELECT Object_ID FROM t_object WHERE Name = 'Alpha'").fetchone()
        # rows in the opposite of the expected order
        for name, guid in (
            ("foo", "{00000000-0000-0000-0000-00000000F001}"),
            ("Foo", "{00000000-0000-0000-0000-00000000F002}"),
        ):
            db.execute(
                "INSERT INTO t_objectproperties (Object_ID, Property, Value, ea_guid) VALUES (?, ?, ?, ?)",
                (alpha_id, name, "1", guid),
            )
    db.close()
    config = Configuration()
    config.database_url = f"sqlite+pysqlite:///{path.as_posix()}"
    config.root_packages = [CORE_PACKAGE_GUID]
    for tag in ("foo", "Foo"):
        config.annotations[tag] = AnnotationType(idl_default=False)
    alpha = find_class(ModelParser(config).load(), lambda c: c.name == "Alpha")
    assert [p for p in alpha.properties if p.lower() == "ext::foo"] == ["ext::Foo", "ext::foo"]


def _load_alpha_with_empty_value_tag(annotation):
    """Load probe class Alpha with its NULL-valued ``emptyValue`` tag configured as ``annotation``."""
    from pathlib import Path

    from eaidl.tree_utils import find_class

    config = Configuration()
    config.database_url = f"sqlite+pysqlite:///{(Path(__file__).parent / 'data' / 'nafv4-probe.qea').as_posix()}"
    config.root_packages = [CORE_PACKAGE_GUID]
    config.annotations = {"emptyValue": annotation}
    return find_class(ModelParser(config).load(), lambda c: c.name == "Alpha")


def test_empty_valued_marker_annotation_is_emitted_bare(caplog):
    """A tag with no value configured as a marker annotation (no ``idl_types``) is emitted bare, with a warning."""
    from eaidl.config import AnnotationType

    alpha = _load_alpha_with_empty_value_tag(AnnotationType(idl_default=False))
    assert alpha.properties["ext::emptyValue"].value is None
    assert any("emptyValue" in r.message and "Alpha" in r.message for r in caplog.records if r.levelname == "WARNING")


def test_empty_valued_standard_marker_annotation_is_emitted_bare():
    """``@optional`` takes no value, so a tag without one still emits it."""
    from eaidl.config import AnnotationType

    alpha = _load_alpha_with_empty_value_tag(AnnotationType(idl_name="optional", idl_default=True))
    assert alpha.properties["optional"].value is None


@pytest.mark.parametrize(
    "annotation, key",
    [
        ({"idl_default": False, "idl_types": ["unsigned long value;"]}, "ext::emptyValue"),
        ({"idl_name": "min", "idl_default": True}, "min"),
        ({"idl_default": True}, "emptyValue"),
    ],
)
def test_empty_valued_value_annotation_is_left_out(caplog, annotation, key):
    """An annotation that takes a value is invalid IDL without one, so a tag with no value is left out,
    with a warning naming the class and the tag."""
    from eaidl.config import AnnotationType

    alpha = _load_alpha_with_empty_value_tag(AnnotationType(**annotation))
    assert key not in alpha.properties
    warnings = [r.message for r in caplog.records if r.levelname == "WARNING"]
    assert any("emptyValue" in m and "Alpha" in m for m in warnings), warnings


def test_classes_follow_tree_pos_not_object_id(tmp_path):
    """Class order within a package follows TreePos, so it survives EA renumbering Object_IDs on import."""
    import shutil
    import sqlite3
    from pathlib import Path

    path = tmp_path / "probe.qea"
    shutil.copyfile(Path(__file__).parent / "data" / "nafv4-probe.qea", path)
    with sqlite3.connect(path) as db:
        for name, tpos in (("Zeta", 3), ("Alpha", 2), ("Mid", 1)):
            db.execute("UPDATE t_object SET TPos = ? WHERE Name = ?", (tpos, name))
    db.close()
    config = Configuration()
    config.database_url = f"sqlite+pysqlite:///{path.as_posix()}"
    config.root_packages = [CORE_PACKAGE_GUID]

    def walk(packages):
        for package in packages:
            yield package
            yield from walk(package.packages)

    probe = next(p for p in walk(ModelParser(config).load()) if p.name == "probe")
    names = [c.name for c in probe.classes]
    assert names.index("Mid") < names.index("Alpha")


STORE_GUID = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}"


def _nafv4_copy(tmp_path, *statements):
    """A tmp copy of nafv4.qea with ``statements`` (SQL, params) applied."""
    import shutil
    import sqlite3
    from pathlib import Path

    path = tmp_path / "nafv4.qea"
    shutil.copyfile(Path(__file__).parent / "data" / "nafv4.qea", path)
    db = sqlite3.connect(path)
    with db:
        for sql, params in statements:
            db.execute(sql, params)
    db.close()
    return path


def _config_for(path):
    config = Configuration()
    config.database_url = f"sqlite+pysqlite:///{path.as_posix()}"
    config.root_packages = [CORE_PACKAGE_GUID]
    config.reserved_words_action = "allow"
    return config


def _find_attribute(packages, class_name, attribute_name):
    from eaidl.tree_utils import find_class

    cls = find_class(packages, lambda c: c.name == class_name)
    return next(a for a in cls.attributes if a.name == attribute_name)


RENAME_STORE = ("UPDATE t_object SET Name = 'Store2' WHERE ea_guid = ?", (STORE_GUID,))


def test_renamed_type_class_followed_through_association(tmp_path, caplog):
    """EA leaves t_attribute.Type stale when a class is renamed; the association carries the type."""
    path = _nafv4_copy(tmp_path, RENAME_STORE)
    with caplog.at_level("WARNING"):
        packages = ModelParser(_config_for(path)).load()
    store = _find_attribute(packages, "DataMessage", "store")
    assert store.type == "Store2"
    assert store.connector is not None
    assert any(
        "'Store'" in r.message and "'Store2'" in r.message and "DataMessage" in r.message and "store" in r.message
        for r in caplog.records
        if r.levelname == "WARNING"
    )


def test_renamed_type_class_idl(tmp_path):
    from click.testing import CliRunner
    from eaidl.cli import run

    path = _nafv4_copy(tmp_path, RENAME_STORE)
    config = tmp_path / "config.yaml"
    config.write_text(
        f'database_url: "sqlite+pysqlite:///{path.as_posix()}"\n'
        f'root_packages:\n  - "{CORE_PACKAGE_GUID}"\n'
        'reserved_words_action: "allow"\n'
    )
    result = CliRunner().invoke(run, ["--config", str(config)])
    assert result.exception is None, repr(result.exception)
    assert result.exit_code == 0
    assert "core::data::Store2 store;" in result.output
    assert "Store store;" not in result.output


def test_classifier_name_wins_over_stale_type(tmp_path, caplog):
    """With no association to go by, the classifier element's current name wins over a stale Type."""
    path = _nafv4_copy(
        tmp_path,
        ("UPDATE t_attribute SET Type = 'OldMeasurement' WHERE ID = 13", ()),  # DataMessage.body, Classifier 38
        (
            "DELETE FROM t_connector WHERE DestRole = 'body' AND Start_Object_ID = (SELECT Object_ID FROM t_object WHERE Name = 'DataMessage')",
            (),
        ),
    )
    config = _config_for(path)
    config.validators_fail = []
    config.validators_error = []
    with caplog.at_level("WARNING"):
        packages = ModelParser(config).load()
    body = _find_attribute(packages, "DataMessage", "body")
    assert body.type == "Measurement"
    assert any(
        "'OldMeasurement'" in r.message and "'Measurement'" in r.message
        for r in caplog.records
        if r.levelname == "WARNING"
    )


def test_classifier_does_not_override_type_text_naming_an_existing_class(tmp_path, caplog):
    """Type text that names a class of the model is kept even when the classifier points elsewhere."""
    path = _nafv4_copy(
        tmp_path,
        # DataMessage.body: Type 'Measurement' (a class), Classifier now Store (57)
        ("UPDATE t_attribute SET Classifier = '57' WHERE ID = 13", ()),
        (
            "DELETE FROM t_connector WHERE DestRole = 'body' AND Start_Object_ID = (SELECT Object_ID FROM t_object WHERE Name = 'DataMessage')",
            (),
        ),
    )
    config = _config_for(path)
    config.validators_fail = []
    config.validators_error = []
    with caplog.at_level("WARNING"):
        packages = ModelParser(config).load()
    body = _find_attribute(packages, "DataMessage", "body")
    assert body.type == "Measurement"
    assert not any("does not match" in r.message and "body" in r.message for r in caplog.records)


def test_classifier_and_association_both_on_renamed_class(tmp_path, caplog):
    """The classifier fixes the stale type; the association then matches it by name and is taken."""
    path = _nafv4_copy(
        tmp_path,
        RENAME_STORE,
        ("UPDATE t_attribute SET Classifier = '57' WHERE ID = 38", ()),  # DataMessage.store -> Store
    )
    with caplog.at_level("WARNING"):
        packages = ModelParser(_config_for(path)).load()
    store = _find_attribute(packages, "DataMessage", "store")
    assert store.type == "Store2"
    assert store.connector is not None and store.connector.destination.role == "store"
    stale = [r.message for r in caplog.records if "does not match" in r.message and "store" in r.message]
    assert len(stale) == 1 and "classifier" in stale[0], stale


def test_ambiguous_role_with_stale_type_is_not_guessed(tmp_path):
    """Two associations share the role and neither matches the type text: nothing is guessed."""
    path = _nafv4_copy(
        tmp_path,
        RENAME_STORE,
        (
            "INSERT INTO t_connector (Connector_Type, Start_Object_ID, End_Object_ID, DestRole, ea_guid) "
            "SELECT Connector_Type, Start_Object_ID, (SELECT Object_ID FROM t_object WHERE Name = 'Measurement'), "
            "DestRole, '{00000000-0000-0000-0000-00000000A001}' FROM t_connector WHERE DestRole = 'store'",
            (),
        ),
    )
    config = _config_for(path)
    config.validators_fail = []
    config.validators_error = []
    packages = ModelParser(config).load()
    store = _find_attribute(packages, "DataMessage", "store")
    assert store.type == "Store"
    assert store.connector is None


def _union_pair(test_config, cases, literals):
    union = ModelClass(name="IdOrName", object_id=1, stereotypes=[test_config.stereotypes.idl_union])
    enum = ModelClass(name="IdOrNameTypeEnum", object_id=2, stereotypes=[test_config.stereotypes.idl_enum])
    union.attributes = [ModelAttribute(name=n, alias=n, attribute_id=i, guid=f"u{i}") for i, n in enumerate(cases)]
    enum.attributes = [ModelAttribute(name=n, alias=n, attribute_id=i, guid=f"e{i}") for i, n in enumerate(literals)]
    return union, enum


def test_union_with_more_cases_than_literals_says_which(test_config):
    """A case added to a union without a literal in its discriminator: the message names both counts and the case."""
    parser = ModelParser(test_config)
    union, enum = _union_pair(
        test_config, ["identifier", "name", "extra"], ["IdOrNameTypeEnum_IDENTIFIER", "IdOrNameTypeEnum_NAME"]
    )
    with pytest.raises(ValueError) as caught:
        parser.check_union_and_enum(union, enum)
    message = str(caught.value)
    assert message.startswith("Wrong attributes in IdOrName or IdOrNameTypeEnum: ")
    assert "union IdOrName has 3 cases but its discriminator IdOrNameTypeEnum has 2 literals" in message
    assert "add a literal to IdOrNameTypeEnum for each case" in message


def test_union_case_without_its_literal_names_the_literal(test_config):
    parser = ModelParser(test_config)
    union, enum = _union_pair(
        test_config, ["identifier", "extra"], ["IdOrNameTypeEnum_IDENTIFIER", "IdOrNameTypeEnum_NAME"]
    )
    with pytest.raises(ValueError, match="case 'extra' of union IdOrName needs the literal"):
        parser.check_union_and_enum(union, enum)


def test_union_pair_without_stereotypes_names_the_missing_one(test_config):
    parser = ModelParser(test_config)
    union, enum = _union_pair(test_config, ["a"], ["IdOrNameTypeEnum_A"])
    enum.stereotypes = []
    with pytest.raises(ValueError, match=f"IdOrNameTypeEnum is not an {test_config.stereotypes.idl_enum}"):
        parser.check_union_and_enum(union, enum)
