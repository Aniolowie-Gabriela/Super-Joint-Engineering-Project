"""Składa folder programu dla instalatora EU4 Supportera (Windows x64): Python, biblioteki, kod i ikona.

Uruchom Pythonem z .venv projektu (``pip install -r requirements.txt``):

    .venv\\Scripts\\python.exe tools\\build-installer.py

Wynik: ``outputs/EU4-Supporter``. Na końcu skrypt sprawdza, czy złożony program działa sam, bez Pythona
i bibliotek tego komputera. Z ``--iscc <ISCC.exe>`` od razu buduje ``outputs/EU4-Supporter-Setup-x64.exe``.
"""

from __future__ import annotations

import argparse
import compileall
import os
import py_compile
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
from importlib.metadata import Distribution, distribution
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"
TARGET = OUTPUTS / "EU4-Supporter"
SKIPPED_PACKAGES = {"pytest", "pytest-asyncio", "pyside6-pdf", "pyside6-webengine"}
UNUSED_STDLIB = {"ensurepip", "idlelib", "site-packages", "test", "tkinter", "turtledemo", "venv", "__pycache__"}
UNUSED_DLLS = {"_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "tcl90.dll", "tcl9tk90.dll", "libtommath.dll"}
ZIPPED = "anthropic"   # 3500 plików; w jednym archiwum instalacja trwa kilka razy krócej
UNUSED_PYWIN32 = {"pythonwin", "win32com", "win32comext", "isapi", "adodbapi", "test", "tests", "demos"}
HASHED = py_compile.PycInvalidationMode.UNCHECKED_HASH   # instalator zmienia daty plików

# PySide6 waży 650 MB, głównie przez wbudowaną przeglądarkę. Supporter bez niej działa: podpowiedzi Google
# pokazuje wtedy zwykłym tekstem z linkami (ui/suggestions.py).
QT_MODULES = ("Core", "Gui", "Widgets", "Network", "WebSockets", "Multimedia")
QT_LIBRARIES = ("Svg",)
QT_OTHER = ("pyside6*.dll", "msvcp140*.dll", "vcruntime140*.dll", "concrt140.dll", "av*.dll", "sw*.dll", "*.py")
QT_PLUGINS = ("platforms/qwindows.dll", "platforms/qoffscreen.dll", "styles/*.dll", "iconengines/*.dll",
              "imageformats/qico.dll", "imageformats/qsvg.dll", "imageformats/qjpeg.dll", "multimedia/*.dll",
              "tls/*.dll", "networkinformation/*.dll")


def packages() -> dict[str, Distribution]:
    """Biblioteki z requirements.txt (bez testowych) i wszystko, czego one potrzebują."""
    pending = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            requirement = Requirement(line)
            pending.append(requirement)
    found: dict[str, Distribution] = {}
    seen: set[tuple[str, frozenset[str]]] = set()
    while pending:
        requirement = pending.pop()
        if canonicalize_name(requirement.name) in SKIPPED_PACKAGES:
            continue
        name = canonicalize_name(requirement.name)
        package = distribution(name)
        if not requirement.specifier.contains(package.version, prereleases=True):
            raise SystemExit(f"W .venv jest {name} {package.version}, a potrzeba: {requirement}")
        found[name] = package
        extras = frozenset(requirement.extras)   # np. pyjwt[crypto]
        if (name, extras) not in seen:
            seen.add((name, extras))
            pending += [needed for needed in map(Requirement, package.requires or ()) if needed.marker is None
                        or any(needed.marker.evaluate({"extra": extra}) for extra in ("", *extras))]
    return found


def copy_python(target: Path) -> None:
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        raise SystemExit("Buduj na Windows, w Pythonie x64.")
    base = Path(sys.base_prefix)
    name = f"python{sys.version_info.major}{sys.version_info.minor}"
    target.mkdir(parents=True)
    for file in ("python.exe", "pythonw.exe", "python3.dll", f"{name}.dll", "LICENSE.txt"):
        shutil.copy2(base / file, target / file)
    for runtime in base.glob("vcruntime*.dll"):
        shutil.copy2(runtime, target / runtime.name)
    for dll in (base / "DLLs").iterdir():
        if dll.suffix in (".dll", ".pyd") and dll.name not in UNUSED_DLLS:
            shutil.copy2(dll, target / dll.name)
    stdlib = Path(sysconfig.get_path("stdlib"))
    zip_modules(target / f"{name}.zip", stdlib, [f for f in stdlib.rglob("*.py") if f.relative_to(stdlib).parts[0]
                                                 not in UNUSED_STDLIB])
    # „import site” czyta pliki .pth bibliotek (pywin32); folderu gracza z bibliotekami Python tu nie dołącza
    (target / f"{name}._pth").write_text(f"{name}.zip\n{ZIPPED}.zip\n.\nLib\\site-packages\n..\\app\nimport site\n",
                                         encoding="ascii")


def zip_modules(path: Path, root: Path, sources: list[Path]) -> None:
    """Archiwum ze skompilowanymi modułami, jak w oficjalnym Pythonie do osadzania."""
    with tempfile.TemporaryDirectory() as tmp, ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for number, source in enumerate(sorted(sources)):
            relative = source.relative_to(root)
            if "__pycache__" in relative.parts:
                continue
            compiled = Path(tmp) / f"{number}.pyc"
            py_compile.compile(str(source), str(compiled), dfile=relative.as_posix(), doraise=True, invalidation_mode=HASHED)
            archive.write(compiled, relative.with_suffix(".pyc").as_posix())


def copy_packages(target: Path) -> str:
    listing = []
    for name, package in sorted(packages().items()):
        listing.append(f"{name} {package.version}: {package.metadata.get('License-Expression') or license_name(package)}")
        for file in package.files or ():
            if ".." in file.parts or "__pycache__" in file.parts or file.suffix in (".pyc", ".pyi", ".chm"):
                continue
            if file.parts[0] == "PySide6" or file.name == "direct_url.json":
                continue   # Qt wybieramy niżej
            if file.parts[0] == ZIPPED or name == "pywin32" and UNUSED_PYWIN32 & {part.lower() for part in file.parts}:
                continue
            source = Path(package.locate_file(file))
            if source.is_file():
                destination = target / Path(*file.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
    site = Path(distribution(ZIPPED).locate_file(""))
    zip_modules(target.parents[1] / f"{ZIPPED}.zip", site, list((site / ZIPPED).rglob("*.py")))
    copy_qt(target / "PySide6")
    return "\n".join(listing)


def license_name(package: Distribution) -> str:
    classifiers = [c.rsplit("::", 1)[-1].strip() for c in package.metadata.get_all("Classifier") or ()
                   if c.startswith("License ::")]
    text = (package.metadata.get("License") or "").strip().splitlines()
    return ", ".join(classifiers) or (text[0] if text else "zobacz jej pliki w python/Lib/site-packages")


def copy_qt(target: Path) -> None:
    import PySide6
    source = Path(PySide6.__file__).parent
    patterns = [f"Qt{m}.pyd" for m in QT_MODULES] + [f"Qt6{m}.dll" for m in (*QT_MODULES, *QT_LIBRARIES)]
    patterns += [*QT_OTHER, "support/**/*.py", *(f"plugins/{p}" for p in QT_PLUGINS)]
    for pattern in patterns:
        files = [f for f in source.glob(pattern) if f.is_file()]
        if not files and pattern not in ("concrt140.dll",):
            raise SystemExit(f"W PySide6 nie ma {pattern}")
        for file in files:
            destination = target / file.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, destination)


def copy_app(target: Path) -> None:
    """Tylko pliki z gita albo nowe, nieignorowane: nic prywatnego z folderu projektu nie trafi do paczki."""
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "eu4_supporter"],
                            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout.splitlines()
    for name in listed:
        source = ROOT / name
        if source.is_file():
            destination = target / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)


def write_icon(path: Path) -> None:
    """Pieczęć Supportera jako .ico (kilka rozmiarów PNG w jednym pliku)."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ["WINDIR"], "Fonts"))
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from eu4_supporter.ui.main_window import seal_icon
    images = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        seal_icon(size).pixmap(size, size).save(buffer, "PNG")
        images.append((size, bytes(buffer.data())))
    offset, head, body = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images)), b""
    for size, data in images:
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    path.write_bytes(head + body)
    del app


def build(target: Path, tester: bool = False) -> None:
    if target.exists():
        if not (target / "app" / "eu4_supporter").is_dir():
            raise SystemExit(f"{target} istnieje i nie wygląda na poprzednią paczkę. Usuń go samodzielnie.")
        shutil.rmtree(target)
    copy_python(target / "python")
    listing = copy_packages(target / "python" / "Lib" / "site-packages")
    copy_app(target / "app")
    if tester:
        (target / "app" / "eu4_supporter" / "tester.txt").write_text("Wersja dla testera.\n", encoding="utf-8")
    write_icon(target / "Supporter.ico")
    (target / "LICENCJE.txt").write_text(
        "EU4 Supporter korzysta z tych bibliotek. Pełne teksty licencji: python/LICENSE.txt i foldery *.dist-info\n"
        "w python/Lib/site-packages. Qt i PySide6 są na licencji LGPL-3.0: ich pliki leżą osobno w folderze\n"
        "PySide6 i można je podmienić na własną wersję. Kod źródłowy: https://code.qt.io\n\n" + listing + "\n",
        encoding="utf-8")
    for folder in (target / "app", target / "python" / "Lib"):
        compileall.compile_dir(folder, quiet=2, workers=0, stripdir=str(folder), invalidation_mode=HASHED)


CHECK = r"""
import ctypes, importlib, os, pkgutil, sys
from ctypes import wintypes
from pathlib import Path
root = Path(sys.executable).resolve().parents[1]
import eu4_supporter
modules = [m.name for m in pkgutil.walk_packages(eu4_supporter.__path__, "eu4_supporter.") if not m.name.endswith("__main__")]
for name in modules:
    importlib.import_module(name)
import keyring, tongs_mcp.server, win32api
from PySide6 import QtMultimedia, QtWebSockets
from PySide6.QtCore import QCoreApplication, QPluginLoader, qVersion
from PySide6.QtNetwork import QSslSocket
from PySide6.QtWidgets import QApplication
app = QApplication([])
plugins = Path(sys.modules["PySide6"].__file__).parent / "plugins"
for plugin in plugins.rglob("*.dll"):
    loader = QPluginLoader(str(plugin))
    assert loader.load(), (plugin.name, loader.errorString())
assert QSslSocket.supportsSsl()
assert type(keyring.get_keyring()).__module__.startswith("keyring.backends"), keyring.get_keyring()
print("mikrofony:", len(QtMultimedia.QMediaDevices.audioInputs()), "glosniki:", len(QtMultimedia.QMediaDevices.audioOutputs()))
k, p = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
k.GetCurrentProcess.restype = wintypes.HANDLE
handles, needed = (wintypes.HMODULE * 2048)(), wintypes.DWORD()
p.EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
p.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
assert p.EnumProcessModules(k.GetCurrentProcess(), handles, ctypes.sizeof(handles), ctypes.byref(needed))
outside = []
for handle in handles[:needed.value // ctypes.sizeof(wintypes.HMODULE)]:
    name = ctypes.create_unicode_buffer(1024)
    p.GetModuleFileNameExW(k.GetCurrentProcess(), handle, name, 1024)
    path = Path(name.value).resolve()
    if not path.is_relative_to(root) and not path.is_relative_to(os.environ["SystemRoot"]):
        outside.append(str(path))
outside += [m.__file__ for m in list(sys.modules.values()) if getattr(m, "__file__", None)
            and Path(m.__file__).is_absolute() and not Path(m.__file__).resolve().is_relative_to(root)]
allowed = [x for x in outside if "\\DriverStore\\" in x]
assert not set(outside) - set(allowed), sorted(set(outside))
import anthropic
client = anthropic.AsyncAnthropic(api_key="x")
assert client.beta.messages and client.messages   # moduły SDK wczytują się dopiero przy użyciu
print("moduly programu:", len(modules), "Qt", qVersion(), "Python", sys.version.split()[0], "wersja", eu4_supporter.__version__)
"""


def check(target: Path) -> None:
    """Uruchamia złożony program bez zmiennych i folderów tego komputera. Nic nie pokazuje na ekranie."""
    system = os.environ["SystemRoot"]
    with tempfile.TemporaryDirectory() as tmp:
        env = {"SystemRoot": system, "WINDIR": system, "PATH": rf"{system}\System32;{system}", "TEMP": tmp, "TMP": tmp,
               "LOCALAPPDATA": tmp, "APPDATA": tmp, "USERPROFILE": tmp, "SUPPORTER_DATA_DIR": tmp,
               "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}
        done = subprocess.run([target / "python" / "python.exe", "-B", "-c", CHECK], cwd=tmp, env=env, timeout=120,
                              capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"Złożony program nie działa sam:\n{done.stdout}\n{done.stderr[-3000:]}")
    print(done.stdout.strip())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--iscc", type=Path, help="ISCC.exe z Inno Setup 6: zbuduj od razu instalator")
    parser.add_argument("--only-installer", action="store_true", help="użyj folderu złożonego wcześniej")
    parser.add_argument("--tester", action="store_true", help="wersja dla testera: oceny, notatki i pełny zapis")
    args = parser.parse_args()
    target = OUTPUTS / "EU4-Supporter-Test" if args.tester else TARGET
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    if not args.only_installer:
        build(target, args.tester)
    if (target / "app" / "eu4_supporter" / "tester.txt").is_file() != args.tester:
        raise SystemExit(f"{target}: znacznik wersji dla testera nie zgadza się z opcją --tester.")
    check(target)
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"{target}: {size / 1e6:.0f} MB, {sum(1 for f in target.rglob('*') if f.is_file())} plików")
    if args.iscc:
        sys.path.insert(0, str(ROOT))
        from eu4_supporter import __version__
        subprocess.run([args.iscc, "/Qp", f"/DAppVersion={__version__}", f"/DPayloadDir={target}", f"/O{OUTPUTS}",
                        *(["/DTester"] if args.tester else []),
                        ROOT / "tools" / "EU4-Supporter.iss"], check=True)


if __name__ == "__main__":
    main()
