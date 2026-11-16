"""The read index lives in ``eaedit.index`` (the text views use it too); re-exported for the UI's modules."""

from eaedit.index import ReadIndex, by_name, index_for, int_column

__all__ = ["ReadIndex", "by_name", "index_for", "int_column"]
