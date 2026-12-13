"""Zapisuje klucz Anthropic ze schowka do Menedżera poświadczeń (keyring "EU4 Supporter"/"anthropic").
Nigdy nie wypisuje klucza: tylko długość, prefiks i wynik sprawdzenia w API."""
import re
import tkinter

import httpx2 as httpx
import keyring

root = tkinter.Tk()
root.withdraw()
raw = root.clipboard_get()
root.destroy()
key = re.sub(r"\s+", "", raw).strip("\"'")
if not key.startswith("sk-ant-"):
    raise SystemExit(f"W schowku nie ma klucza Anthropic (prefiks {key[:6]!r}..., długość {len(key)}).")
r = httpx.get("https://api.anthropic.com/v1/models", headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=20)
if r.status_code != 200:
    raise SystemExit(f"API odrzuciło klucz: HTTP {r.status_code}. Nic nie zapisałem.")
keyring.set_password("EU4 Supporter", "anthropic", key)
print(f"Zapisany: długość {len(key)}, sk-ant-…, HTTP 200. Konto anthropic w keyring: {keyring.get_password('EU4 Supporter', 'anthropic') is not None}")
