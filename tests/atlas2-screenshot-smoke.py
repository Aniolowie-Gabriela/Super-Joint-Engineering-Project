"""Use the configured Atlas interpreter and a freshly published Windows package."""

import argparse
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check_package(package: Path) -> None:
    advisor = package / "sources/eu4/advisor"
    if not (package / "Atlas-Polska.exe").is_file() or not (advisor / "server.py").is_file():
        raise RuntimeError("Podaj folder pełnej publikacji Atlasu.")
    if (advisor / "capture/bin/Release/net8.0-windows/Eu4Capture.exe").exists():
        raise RuntimeError("Próba wymaga paczki bez osobnego helpera Eu4Capture.")

    with TemporaryDirectory(prefix="atlas-screenshot-") as temporary:
        game = Path(temporary)
        (game / "launcher-settings.json").write_text('{"gameId": "eu4", "rawVersion": "1.37.5.0"}', encoding="utf-8")
        server = StdioServerParameters(
            command=sys.executable,
            args=["-I", "-X", "utf8", "-B", "-c",
                  "import pathlib, runpy, sys; script = pathlib.Path(sys.argv.pop(1)); "
                  "sys.path.insert(0, str(script.parent)); runpy.run_path(str(script), run_name='__main__')",
                  str(advisor / "server.py"), "--game-dir", str(game), "--save-dir", str(game)],
            env={"DOTNET_BUNDLE_EXTRACT_BASE_DIR": str(game / "bundle")},
        )
        async with asyncio.timeout(30):
            async with stdio_client(server) as (read, write), ClientSession(read, write) as client:
                await client.initialize()
                result = await client.call_tool("eu4_ui_screenshot")
                expected = "Brakuje pliku eu4.exe. Wskaż katalog instalacji EU4."
                if not result.is_error or not any(expected in getattr(item, "text", "") for item in result.content):
                    raise RuntimeError("eu4_ui_screenshot nie zwrócił błędu pomocnika o braku pliku gry.")

    print("OK: eu4_ui_screenshot uruchamia tryb obrazu z paczki i rozpoznaje brak gry.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    asyncio.run(check_package(parser.parse_args().package.resolve()))
