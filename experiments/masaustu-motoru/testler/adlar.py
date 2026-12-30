"""Tanımsız ad denetimi (pyflakes yok): modüllerde ve işlevlerde kullanılıp hiçbir yerde tanımlanmayan adlar."""
import builtins, dis, sys, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); k = 0
import importlib
for f in sorted(Path(__file__).parents[1].glob("yk/*.py")):
    m = importlib.import_module("yk." + f.stem) if f.stem != "__init__" else None
    if m is None: continue
    y = [compile(f.read_text(), str(f), "exec")]
    while y:
        c = y.pop(); y += [x for x in c.co_consts if isinstance(x, types.CodeType)]
        for i in dis.get_instructions(c):
            if i.opname in ("LOAD_GLOBAL", "LOAD_NAME") and not hasattr(m, i.argval) and not hasattr(builtins, i.argval) and not (c.co_name[:1].isupper() or c.co_name == "<module>"): print(f"{f.name}:{c.co_firstlineno} {c.co_name}: {i.argval}"); k += 1
print("tanımsız ad:", k); sys.exit(bool(k))
