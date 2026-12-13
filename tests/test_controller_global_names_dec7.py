"""Dec 7 live failover test: `_try_auto_fallback` called `shutil.which` but controller.py never imported shutil at
module level, so the first real quota failure raised NameError inside a Qt slot and the chat hung on
"Yanıt bekleniyor" forever. Guard: every global name a function in these modules loads must exist."""
from __future__ import annotations

import builtins
import dis
import importlib
import inspect
import types
import unittest

MODULES = ("yaver_linux.controller", "yaver_linux.automation_bridge", "yaver_linux.agent.guardian",
           "yaver_linux.agent.guardian_access_client", "yaver_linux.providers.fallback")


def _functions(obj, seen):
    for value in vars(obj).values():
        if isinstance(value, (staticmethod, classmethod)):
            value = value.__func__
        if isinstance(value, property):
            for f in (value.fget, value.fset):
                if f:
                    yield f
            continue
        if isinstance(value, types.FunctionType) and id(value) not in seen:
            seen.add(id(value))
            yield value
        elif inspect.isclass(value) and value.__module__ == getattr(obj, "__name__", value.__module__) and id(value) not in seen:
            seen.add(id(value))
            yield from _functions(value, seen)


def _code_objects(code):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _code_objects(const)


class GlobalNameTests(unittest.TestCase):
    def test_every_loaded_global_name_is_defined(self):
        for modname in MODULES:
            mod = importlib.import_module(modname)
            missing = set()
            for fn in _functions(mod, set()):
                fn = inspect.unwrap(fn)
                if getattr(fn, "__module__", modname) != modname:
                    continue
                for code in _code_objects(fn.__code__):
                    for ins in dis.get_instructions(code):
                        if ins.opname == "LOAD_GLOBAL":
                            name = ins.argval
                            if name not in mod.__dict__ and not hasattr(builtins, name):
                                missing.add(f"{fn.__qualname__}: {name}")
            with self.subTest(module=modname):
                self.assertEqual(sorted(missing), [])


if __name__ == "__main__":
    unittest.main()


class SelfMethodCallTests(unittest.TestCase):
    """Dec 7: the fallback path then called `self.setModel(...)`, which Controller never defined (AttributeError in a
    Qt slot -> chat stuck). Every `self.name(...)` call in Controller must name a class attribute or an attribute
    the class assigns on self."""

    def test_controller_self_calls_resolve(self):
        import ast
        from pathlib import Path
        from yaver_linux import controller
        tree = ast.parse(Path(controller.__file__).read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Controller")
        assigned, called = set(), {}
        for node in ast.walk(cls):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
                if isinstance(node.ctx, ast.Store):
                    assigned.add(node.attr)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "self"):
                called.setdefault(node.func.attr, node.lineno)
        for node in ast.walk(cls):  # setattr(self, "name", ...)
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "setattr" and node.args
                    and isinstance(node.args[0], ast.Name) and node.args[0].id == "self"
                    and isinstance(node.args[1], ast.Constant)):
                assigned.add(node.args[1].value)
        missing = sorted(f"{name} (satır {line})" for name, line in called.items()
                         if not hasattr(controller.Controller, name) and name not in assigned)
        self.assertEqual(missing, [])
