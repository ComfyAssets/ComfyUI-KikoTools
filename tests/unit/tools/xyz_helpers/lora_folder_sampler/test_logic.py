"""Which LoRAs the LoRA Folder Sampler renders, in which order, with which labels."""

import pytest

from kikotools.tools.xyz_helpers.lora_folder_sampler.logic import (
    BASE_LABEL,
    LoraFile,
    Tile,
    drop_duplicates,
    every_nth,
    label_for,
    list_loras,
    plan_tiles,
)


def lora_root(comfy):
    root = comfy.models / "loras"
    root.mkdir(exist_ok=True)
    return root


def write(folder, name, data=b"x"):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return path


def files(*names):
    return [LoraFile(name, f"/x/{name}") for name in names]


class TestLabels:
    def test_trailing_number_with_the_prefix(self):
        assert label_for("my-character-000012.safetensors", "epoch") == "epoch 12"

    def test_another_prefix(self):
        assert label_for("my-character-step-1500.safetensors", "step") == "step 1500"

    def test_empty_prefix_gives_the_number(self):
        assert label_for("run/my-character_000300.safetensors", "") == "300"

    def test_no_trailing_number_gives_the_stem(self):
        assert label_for("sub/my-character.safetensors", "epoch") == "my-character"

    def test_a_label_is_one_line(self):
        assert label_for("odd\nname.safetensors", "epoch") == "odd name"

    def test_zero(self):
        assert label_for("my-character-000000.safetensors", "epoch") == "epoch 0"


class TestEveryNth:
    def test_one_keeps_all(self):
        listed = files("a1", "a2", "a3")
        assert every_nth(listed, 1) == listed

    def test_nth_and_the_last(self):
        listed = files(*[f"e{i}" for i in range(1, 11)])
        picked = [f.name for f in every_nth(listed, 4)]
        assert picked == ["e4", "e8", "e10"]

    def test_last_is_not_repeated(self):
        listed = files(*[f"e{i}" for i in range(1, 9)])
        assert [f.name for f in every_nth(listed, 4)] == ["e4", "e8"]

    def test_more_than_there_are_keeps_the_last(self):
        assert [f.name for f in every_nth(files("e1", "e2"), 5)] == ["e2"]

    def test_empty(self):
        assert every_nth([], 3) == []

    def test_below_one_is_refused(self):
        with pytest.raises(ValueError, match="every"):
            every_nth(files("e1"), 0)


class TestDuplicates:
    def test_the_final_copy_of_the_last_epoch_is_skipped(self, tmp_path):
        a = write(tmp_path, "c-000001.safetensors", b"one")
        b = write(tmp_path, "c-000002.safetensors", b"two")
        final = write(tmp_path, "c.safetensors", b"two")
        listed = [LoraFile(p.name, str(p)) for p in (a, b, final)]
        assert drop_duplicates(listed) == listed[:2]

    def test_the_numbered_copy_is_kept_when_it_comes_later(self, tmp_path):
        final = write(tmp_path, "a.safetensors", b"two")
        epoch = write(tmp_path, "b-000002.safetensors", b"two")
        listed = [LoraFile(p.name, str(p)) for p in (final, epoch)]
        assert drop_duplicates(listed) == listed[1:]

    def test_same_size_but_different_bytes_are_kept(self, tmp_path):
        a = write(tmp_path, "c-1.safetensors", b"aaaa")
        b = write(tmp_path, "c-2.safetensors", b"aaab")
        listed = [LoraFile(p.name, str(p)) for p in (a, b)]
        assert drop_duplicates(listed) == listed

    def test_same_head_different_tail_are_kept(self, tmp_path, monkeypatch):
        from kikotools.tools.xyz_helpers.lora_folder_sampler import logic

        monkeypatch.setattr(logic, "HEAD_BYTES", 2)
        a = write(tmp_path, "c-1.safetensors", b"head-one")
        b = write(tmp_path, "c-2.safetensors", b"head-two")
        listed = [LoraFile(p.name, str(p)) for p in (a, b)]
        assert drop_duplicates(listed) == listed

    def test_different_sizes_are_not_read(self, tmp_path, monkeypatch):
        from kikotools.tools.xyz_helpers.lora_folder_sampler import logic

        def no_reading(path, limit=None):
            raise AssertionError(f"read {path}")

        monkeypatch.setattr(logic, "_digest", no_reading)
        a = write(tmp_path, "c-1.safetensors", b"a")
        b = write(tmp_path, "c-2.safetensors", b"bb")
        listed = [LoraFile(p.name, str(p)) for p in (a, b)]
        assert drop_duplicates(listed) == listed

    def test_without_a_number_the_first_is_kept(self, tmp_path):
        a = write(tmp_path, "a.safetensors", b"same")
        b = write(tmp_path, "b.safetensors", b"same")
        listed = [LoraFile(p.name, str(p)) for p in (a, b)]
        assert drop_duplicates(listed) == listed[:1]


class TestListLoras:
    def test_natural_order_inside_a_loras_folder(self, comfy):
        run = lora_root(comfy) / "my-character"
        for n in (10, 2, 1):
            write(run, f"my-character-{n}.safetensors", bytes([n]))
        write(run, "notes.txt")
        names = [f.name for f in list_loras("my-character", 1, "", "")]
        # Unpadded on purpose: sorted as text, "10" would come before "2".
        assert names == [
            "my-character/my-character-1.safetensors",
            "my-character/my-character-2.safetensors",
            "my-character/my-character-10.safetensors",
        ]

    def test_filters_then_duplicates_then_every_nth(self, comfy):
        run = lora_root(comfy) / "run"
        for n in range(1, 7):
            write(run, f"c-{n:06d}.safetensors", bytes([n]))
        write(run, "c.safetensors", bytes([6]))
        write(run, "c-000003-bad.safetensors", b"zz")
        names = [f.name for f in list_loras("run", 2, "", "bad")]
        assert names == [
            "run/c-000002.safetensors",
            "run/c-000004.safetensors",
            "run/c-000006.safetensors",
        ]

    def test_include_pattern(self, comfy):
        run = lora_root(comfy) / "run"
        write(run, "keep-1.safetensors", b"1")
        write(run, "drop-1.safetensors", b"2")
        assert [f.name for f in list_loras("run", 1, "keep", "")] == [
            "run/keep-1.safetensors"
        ]

    def test_missing_folder_is_empty(self, comfy):
        lora_root(comfy)
        assert list_loras("nothing-here", 1, "", "") == []


class TestPlanTiles:
    def test_base_first(self):
        tiles = plan_tiles(files("c-000012.safetensors"), True, "epoch")
        assert tiles == [
            Tile(BASE_LABEL, None),
            Tile("epoch 12", "/x/c-000012.safetensors"),
        ]

    def test_without_base(self):
        tiles = plan_tiles(files("c-1.safetensors", "c-2.safetensors"), False, "step")
        assert [t.label for t in tiles] == ["step 1", "step 2"]
