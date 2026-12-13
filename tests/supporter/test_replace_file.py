"""Zapis plików przy wirtualizacji AppData: os.replace z błędem „inny dysk” → kopia."""
import os

import pytest

from eu4_supporter import config


def test_replace_file_falls_back_to_copy_on_cross_device(tmp_path, monkeypatch):
    target = tmp_path / "a.json"
    target.write_text("old", encoding="utf-8")
    tmp = tmp_path / "a.json.tmp"
    tmp.write_text("new", encoding="utf-8")

    def boom(src, dst):
        err = OSError(18, "Invalid cross-device link")
        raise err

    monkeypatch.setattr(config.os, "replace", boom)
    config.replace_file(tmp, target)
    assert target.read_text(encoding="utf-8") == "new"
    assert not tmp.exists()


def test_replace_file_other_errors_still_raise(tmp_path, monkeypatch):
    tmp = tmp_path / "x.tmp"
    tmp.write_text("x", encoding="utf-8")
    monkeypatch.setattr(config.os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError(13, "busy")))
    with pytest.raises(PermissionError):
        config.replace_file(tmp, tmp_path / "x")


def test_replace_file_normal_path(tmp_path):
    tmp = tmp_path / "b.tmp"
    tmp.write_text("v", encoding="utf-8")
    config.replace_file(tmp, tmp_path / "b")
    assert (tmp_path / "b").read_text(encoding="utf-8") == "v" and not os.path.exists(tmp)
