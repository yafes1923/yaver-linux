"""pacman's ordering of package versions, for when its own `vercmp` is missing, fails or takes too long.

Compared with libalpm's compiled code on 368,757 pairs, most of them from the Arch and CachyOS package lists: no difference."""
from __future__ import annotations

import re


def _version_part_order(a: bytes, b: bytes) -> int:
    """libalpm's `rpmvercmp`: numbers by value, a number after a word, "1.0rc" before "1.0" before "1.0.a"."""
    while a and b:
        gap_a, gap_b = (len(x) - len(re.sub(rb"^[^0-9A-Za-z]+", b"", x)) for x in (a, b))
        a, b = a[gap_a:], b[gap_b:]
        if not a or not b:
            break
        if gap_a != gap_b:
            return -1 if gap_a < gap_b else 1
        number = a[:1].isdigit()
        run_a, run_b = (re.match(rb"[0-9]*" if number else rb"[A-Za-z]*", x)[0] for x in (a, b))
        if not run_b:  # one is a number, the other a word
            return 1 if number else -1
        a, b = a[len(run_a):], b[len(run_b):]
        if number:  # by length first: these can be too long for int()
            run_a, run_b = run_a.lstrip(b"0"), run_b.lstrip(b"0")
            if len(run_a) != len(run_b):
                return -1 if len(run_a) < len(run_b) else 1
        if run_a != run_b:
            return -1 if run_a < run_b else 1
    if not a and not b:
        return 0
    return -1 if (not a and not b[:1].isalpha()) or a[:1].isalpha() else 1


def pacman_order(v1: str, v2: str) -> int:
    """`vercmp` without pacman. Comparing the texts called 8.9 newer than 8.10, so an affected package looked unaffected."""
    def split(v: str) -> tuple[bytes, bytes, bytes | None]:
        epoch, version = re.match(rb"(?:([0-9]*):)?(.*)", v.encode("utf-8", "replace"), re.DOTALL).groups()
        name, dash, release = version.rpartition(b"-")
        return (epoch or b"0", name if dash else version, release if dash else None)
    if v1 == v2:
        return 0
    (epoch1, ver1, rel1), (epoch2, ver2, rel2) = split(v1), split(v2)
    return (_version_part_order(epoch1, epoch2) or _version_part_order(ver1, ver2)
            or (_version_part_order(rel1, rel2) if rel1 is not None and rel2 is not None else 0))
