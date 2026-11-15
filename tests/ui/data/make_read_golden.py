import json
import sys
from pathlib import Path

from eaedit import Session
from eaedit.resolve import guid_of
from eaedit.ui import read

s = Session.open(Path("tests/data/nafv4.qea"), focus=[], policy="off")
out = {"children": {}, "diagrams": {}, "details": {}}
out["children"][""] = [n.model_dump() for n in read.children(s, None)]
for p in s.working.records("t_package"):
    out["children"][guid_of(p)] = [n.model_dump() for n in read.children(s, guid_of(p))]
for o in s.working.records("t_object"):
    if o.values.get("attr_object_type") in ("Class", "Enumeration", "Interface", "DataType"):
        g = guid_of(o)
        out["children"][g] = [n.model_dump() for n in read.children(s, g)]
        out["details"][g] = read.details(s, g).model_dump()
for d in s.working.records("t_diagram"):
    out["diagrams"][guid_of(d)] = read.diagram(s, guid_of(d)).model_dump()
Path(sys.argv[1]).write_text(json.dumps(out, sort_keys=True, default=str, separators=(",", ":")))
print({k: len(v) for k, v in out.items()})
