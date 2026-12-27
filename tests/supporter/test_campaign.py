"""Rozpoznanie kampanii z zapisu gry: ziarna REB, PIR i NAT, nigdy ``campaign_id`` ani sam kraj."""

from __future__ import annotations

import zipfile

import pytest

from eu4_supporter.campaign import campaign_key, date_key, read_save, save_folders, saves


def gamestate(seeds=(11, 22, 33), start="1444.11.11", filler=0) -> str:
    countries = "".join(f"\n\t{tag}={{\n\t\thuman=no\n\t\tdecision_seed={seed}\n\t\tflags={{\n\t\t}}\n\t}}"
                        for tag, seed in zip(("REB", "PIR", "NAT"), seeds))
    return f"\nstart_date={start}\n{'x' * filler}\ncountries={{{countries}\n\tSWE={{\n\t\tdecision_seed=99\n\t}}\n}}\n"


def write_save(path, *, date="1450.1.1", player="POL", packed=False, head="EU4txt", campaign_id="a", **state):
    meta = f'date={date}\nsave_game="x.eu4"\nplayer="{player}"\ncampaign_id="{campaign_id}"'
    if packed:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("meta", f"{head}\n{meta}")
            archive.writestr("gamestate", f"{head}{gamestate(**state)}")
    else:
        path.write_text(f"{head}\n{meta}{gamestate(**state)}", encoding="cp1252")
    return path


@pytest.mark.parametrize("packed", [False, True])
def test_the_key_is_the_start_and_three_seeds(tmp_path, packed):
    path = write_save(tmp_path / "a.eu4", packed=packed)
    assert campaign_key(path) == "1444.11.11:11:22:33"
    save = read_save(path)
    assert (save.date, save.player) == ("1450.1.1", "POL")


def test_another_campaign_id_is_still_the_same_campaign(tmp_path):
    one = write_save(tmp_path / "a.eu4", campaign_id="a")
    two = write_save(tmp_path / "b.eu4", campaign_id="b", date="1460.1.1", player="PLC")
    other = write_save(tmp_path / "c.eu4", seeds=(11, 22, 34))
    assert campaign_key(one) == campaign_key(two) != campaign_key(other)


def test_seeds_far_into_a_big_save_are_found(tmp_path):
    assert campaign_key(write_save(tmp_path / "a.eu4", filler=21 * 1024 * 1024)) == "1444.11.11:11:22:33"


def test_ironman_and_broken_saves_give_no_key_and_no_error(tmp_path):
    assert campaign_key(write_save(tmp_path / "iron.eu4", head="EU4bin")) is None
    assert campaign_key(write_save(tmp_path / "ironzip.eu4", head="EU4bin", packed=True)) is None
    whole = write_save(tmp_path / "a.eu4").read_bytes()
    (tmp_path / "cut.eu4").write_bytes(whole[: whole.index(b"NAT") + 20])
    (tmp_path / "zip.eu4").write_bytes(b"PK\x03\x04 nie zip")
    (tmp_path / "empty.eu4").write_bytes(b"")
    for name in ("cut", "zip", "empty", "nie-ma"):
        assert campaign_key(tmp_path / f"{name}.eu4") is None
    assert read_save(tmp_path / "zip.eu4") is None and read_save(tmp_path / "empty.eu4") is None


def test_the_nested_folder_of_multiplayer_saves_counts_and_a_missing_one_does_not_hurt(tmp_path):
    nested = tmp_path / "save games"
    nested.mkdir()
    write_save(tmp_path / "a.eu4")
    write_save(nested / "mp_autosave.eu4")
    (tmp_path / "a.eu4.checkpoint.json").write_text("{}")
    assert {path.name for path, _, _ in saves([tmp_path, tmp_path / "brak"])} == {"a.eu4", "mp_autosave.eu4"}


def test_reading_leaves_the_file_free_for_the_game(tmp_path):
    path = write_save(tmp_path / "autosave.eu4", packed=True)
    campaign_key(path)
    read_save(path)
    path.rename(tmp_path / "old_autosave.eu4")


def test_dates_compare_as_numbers():
    assert date_key("1444.11.11") > date_key("1444.2.28") and date_key(None) == ()


def test_save_folders_do_not_fail_here():
    assert isinstance(save_folders(), list)
