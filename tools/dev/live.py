"""live.py 'tool {json}' ... : bridge tools on the live game, with timing."""
import asyncio, json, os, sys, time
sys.path.insert(0, r"D:\Studia\2026-2027_Zimowy\AI-Python\Projekty\EU4\atlas-eu4")
from eu4_supporter.game.bridge import TongsGameBridge
LIMIT = int(os.environ.get("LIVE_LIMIT", "1800"))
async def main(specs):
    b = TongsGameBridge(read_only=False)  # also the procedures the model does not get
    await b.call("tongs_state", {})
    for spec in specs:
        name, _, raw = spec.partition(" ")
        t = time.perf_counter()
        out = await b.call(name, json.loads(raw) if raw.strip() else {})
        dt = time.perf_counter() - t
        text = "\n".join(x.get("text", "<obraz>") for x in out.content)
        print(f"===== {name} {raw} | {dt:.2f} s | błąd={out.is_error} | {len(text)} znaków\n  DZIENNIK: {out.summary!r}")
        print(text[:LIMIT])
asyncio.run(main(sys.argv[1:]))
