"""Removes the graphics drivers from what skia-python needs to load: ``python relink_skia.py
<site-packages>``.

The wheel asks for ``libGL``, ``libEGL`` and ``libexpat``. The drawing program (app/media_sandbox/scene) draws
in memory and loads its fonts from memory, so it never calls them, and installing them would bring Mesa and
LLVM into the sandbox that reads untrusted data. This script takes the three libraries off the list of needed
libraries and marks their functions as optional ("weak"). A call to one of them would end the process, which
the sandbox reports as a failed drawing.

The image build runs it after pip has checked the hash of the wheel. It changes ELF 64-bit little-endian files
only (x86-64 and arm64) and uses only the standard library."""

from __future__ import annotations

import struct
import sys
from collections.abc import Iterator
from pathlib import Path

UNUSED_LIBRARIES = frozenset({"libGL.so.1", "libEGL.so.1", "libexpat.so.1"})
UNUSED_PREFIXES = ("gl", "egl", "XML_")

_DYNSYM, _DYNAMIC = 11, 6  # section types
_NULL, _NEEDED = 0, 1  # tags of the dynamic section
_WEAK = 2


class _Library:
    def __init__(self, data: bytearray) -> None:
        if data[:6] != b"\x7fELF\x02\x01":
            raise ValueError("not a 64-bit little-endian ELF library")
        self.data = data
        table = struct.unpack_from("<Q", data, 40)[0]
        size, count = struct.unpack_from("<HH", data, 58)
        # name, type, flags, address, offset, size, link, info, alignment, entry size
        self.sections = [struct.unpack_from("<IIQQQQIIQQ", data, table + size * i) for i in range(count)]
        self.symbols = next(section for section in self.sections if section[1] == _DYNSYM)
        self.dynamic = next(section for section in self.sections if section[1] == _DYNAMIC)
        self.names = self.sections[self.symbols[6]][4]

    def name(self, offset: int) -> str:
        start = self.names + offset
        return self.data[start : self.data.index(0, start)].decode()

    def entries(self) -> Iterator[tuple[int, int]]:
        """The entries of the dynamic section, its closing entry not included."""
        for offset in range(self.dynamic[4], self.dynamic[4] + self.dynamic[5], 16):
            tag, value = struct.unpack_from("<qQ", self.data, offset)
            if tag == _NULL:
                return
            yield tag, value

    def forget_libraries(self) -> int:
        entries = list(self.entries())
        kept = [
            entry for entry in entries if entry[0] != _NEEDED or self.name(entry[1]) not in UNUSED_LIBRARIES
        ]
        padded = kept + [(_NULL, 0)] * (len(entries) - len(kept))
        for index, entry in enumerate(padded):
            struct.pack_into("<qQ", self.data, self.dynamic[4] + 16 * index, *entry)
        return len(entries) - len(kept)

    def weaken_functions(self) -> int:
        changed = 0
        for offset in range(self.symbols[4], self.symbols[4] + self.symbols[5], 24):
            name, info, _, section = struct.unpack_from("<IBBH", self.data, offset)
            undefined = section == 0
            if undefined and info >> 4 != _WEAK and self.name(name).startswith(UNUSED_PREFIXES):
                self.data[offset + 4] = (_WEAK << 4) | (info & 15)
                changed += 1
        return changed


def needed(path: Path) -> set[str]:
    """The libraries the file asks the system to load with it."""
    library = _Library(bytearray(path.read_bytes()))
    return {library.name(value) for tag, value in library.entries() if tag == _NEEDED}


def relink(path: Path) -> int:
    """Change one library in place. Returns how many entries changed; a second run changes nothing."""
    library = _Library(bytearray(path.read_bytes()))
    changed = library.forget_libraries() + library.weaken_functions()
    if changed:
        path.write_bytes(library.data)
    return changed


def relink_folder(folder: Path) -> None:
    """Relink the drawing library installed in ``folder`` and the font library it brings along."""
    for pattern in ("skia.*.so", "skia_python.libs/libfontconfig*"):
        found = list(folder.glob(pattern))
        if len(found) != 1:
            raise FileNotFoundError(f"expected one {pattern} in {folder}, found {len(found)}")
        relink(found[0])
        left = needed(found[0]) & UNUSED_LIBRARIES
        if left:
            raise RuntimeError(f"{found[0].name} still needs {sorted(left)}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python relink_skia.py <site-packages>")
    relink_folder(Path(sys.argv[1]))
