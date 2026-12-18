"""What a request or a workflow value can reach, for every route and node with a path.

Each refusal is checked twice: the answer, and that no filesystem function was given
the refused path. The values are typed as they would arrive, so the tests also cover
what each node does with them before the shared check.
"""

import asyncio
import json
import os

import pytest
from PIL import Image

from kikotools.tools.batch_prompts.node import BatchPromptsNode
from kikotools.tools.checkpoint_folder_iterator.logic import list_checkpoint_entries
from kikotools.tools.kiko_save_image.logic import get_save_image_path
from kikotools.tools.local_image_loader import node as loader
from kikotools.tools.model_compare_sheet.logic import resolve_run_dir
from kikotools.tools.model_downloader.custom import CustomDownloader
from kikotools.tools.model_downloader.node import ModelDownloaderNode
from kikotools.tools.model_settings.node import model_paths
from kikotools.tools.xyz_helpers.lora_folder_batch.node import LoRAFolderBatchNode
from kikotools.tools.xyz_helpers.lora_folder_sampler import KikoLoraFolderSamplerNode
from kikotools.tools.xyz_helpers.model_folder_sampler import (
    KikoModelFolderSamplerNode,
)
from tests.conftest import JsonPost

SHARES = ["//unlisted/share/x", r"\\unlisted\share\x", r"\\?\UNC\unlisted\share\x"]


def get(handler, **query):
    request = JsonPost()
    request.query = query
    return asyncio.run(handler(request))


def post(handler, **body):
    return asyncio.run(handler(JsonPost(body)))


@pytest.fixture
def private(comfy, tmp_path, monkeypatch):
    """A folder next to ComfyUI that nobody allowed, and the loader's own files."""
    monkeypatch.setattr(loader, "CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setattr(loader, "SELECTIONS_FILE", str(tmp_path / "selections.json"))
    folder = tmp_path / "unlisted"
    (folder / "sub").mkdir(parents=True)
    Image.new("RGB", (4, 4)).save(folder / "a.png")
    (folder / "p.txt").write_text("one --- two")
    (folder / "m.safetensors").write_bytes(b"x")
    return folder


def spellings(private, name, inside):
    """The refused path in several forms. All of them hold the word "unlisted",
    which no system folder uses: on macOS every temporary folder is below /private."""
    up = os.path.join(str(inside), "..", "..", "unlisted", name)
    return [str(private / name), up, str(private / "missing" / name), *SHARES]


class TestLoaderRoutes:
    def test_nothing_is_served_or_looked_at(self, comfy, private, disk):
        for path in spellings(private, "a.png", comfy.input):
            folder = os.path.dirname(path) or path
            disk.seen.clear()
            answers = [
                get(loader.view_image, filepath=path).status,
                get(loader.get_thumbnail, filepath=path).status,
                get(loader.get_local_images, directory=folder).status,
                post(
                    loader.set_node_selection, node_id=1, path=path, type="image"
                ).status,
                post(
                    loader.set_node_selection, node_id=1, path=folder, type="folder"
                ).status,
                post(loader.set_node_refs, node_id=1, paths=[path]).status,
            ]
            assert answers == [403] * 6, path
            assert disk.about("unlisted") == [], path

    def test_folder_completion_does_not_look_either(self, comfy, private, disk):
        for path in (str(private) + os.sep, str(private), *SHARES):
            disk.seen.clear()
            answer = json.loads(get(loader.list_directories, path=path).text)
            assert answer == {"directories": []}, path
            assert disk.about("unlisted") == [], path

    def test_folders_an_older_version_saved_are_not_trusted(self, comfy, private, disk):
        loader.save_config({"saved_paths": [str(private)], "last_path": str(private)})
        assert get(loader.view_image, filepath=str(private / "a.png")).status == 403
        assert json.loads(get(loader.get_last_path).text) == {"last_path": ""}
        assert disk.about("unlisted") == []

    def test_no_route_adds_a_folder(self):
        assert not hasattr(loader, "save_paths")

    def test_stored_picks_are_checked_again_when_the_node_runs(
        self, comfy, private, disk
    ):
        for pick in (
            {"image": {"path": str(private / "a.png")}},
            {"folder": {"path": str(private)}},
            {"refs": {"paths": [str(private / "a.png")]}},
        ):
            loader.save_selections({"1": pick})
            disk.seen.clear()
            with pytest.raises(ValueError, match="allowed_folders.txt"):
                loader.LocalImageLoaderNode().load_media("1")
            assert disk.about("unlisted") == [], pick


class TestNodesWithAPath:
    def test_batch_prompts(self, comfy, private, disk):
        up = os.path.join("..", "..", "unlisted", "p.txt")
        for path in [up, *spellings(private, "p.txt", comfy.input)]:
            disk.seen.clear()
            with pytest.raises(ValueError, match="allowed_folders.txt"):
                BatchPromptsNode().process_batch_prompts(path, 0, False, True, True)
            assert disk.about("unlisted") == [], path

    def test_batch_prompts_errors_keep_the_server_path(self, comfy):
        with pytest.raises(ValueError) as caught:
            BatchPromptsNode().process_batch_prompts("no.txt", 0, False, True, True)
        assert "no.txt" in str(caught.value)
        assert str(comfy.input) not in str(caught.value)

    def test_lora_folder(self, comfy, private, disk):
        for path in spellings(private, "", comfy.models):
            disk.seen.clear()
            with pytest.raises(ValueError, match="allowed_folders.txt"):
                LoRAFolderBatchNode().batch_loras(path, "1.0", "sequential")
            assert LoRAFolderBatchNode.IS_CHANGED(folder_path=path)
            assert disk.about("unlisted") == [], path

    def test_lora_folder_sampler(self, comfy, private, disk):
        sampler = KikoLoraFolderSamplerNode
        for path in spellings(private, "", comfy.models):
            disk.seen.clear()
            with pytest.raises(ValueError) as caught:
                sampler().sample(
                    None,
                    None,
                    None,
                    None,
                    {},
                    0,
                    1,
                    1.0,
                    "euler",
                    "simple",
                    1.0,
                    path,
                    1.0,
                    1,
                    True,
                    "epoch",
                )
            with pytest.raises(ValueError) as batch:
                LoRAFolderBatchNode().batch_loras(path, "1.0", "sequential")
            assert str(batch.value).endswith(str(caught.value)), path
            assert "allowed_folders.txt" in str(caught.value)
            assert sampler.IS_CHANGED(folder=path)
            assert disk.about("unlisted") == [], path

    def test_checkpoint_folder(self, comfy, private, disk):
        for path in spellings(private, "", comfy.models):
            disk.seen.clear()
            with pytest.raises(ValueError, match="allowed_folders.txt"):
                list_checkpoint_entries(path)
            assert disk.about("unlisted") == [], path

    def test_model_folder_sampler(self, comfy, private, disk):
        sampler = KikoModelFolderSamplerNode
        for path in spellings(private, "", comfy.models):
            disk.seen.clear()
            with pytest.raises(ValueError) as caught:
                sampler().sample(
                    None,
                    None,
                    None,
                    {},
                    0,
                    path,
                    "default",
                    "None",
                    1.0,
                    1,
                    1.0,
                    "euler",
                    "simple",
                    1.0,
                    True,
                )
            with pytest.raises(ValueError) as iterator:
                list_checkpoint_entries(path, folder_key="diffusion_models")
            assert str(caught.value) == str(iterator.value), path
            assert "allowed_folders.txt" in str(caught.value)
            assert sampler.IS_CHANGED(folder=path) != sampler.IS_CHANGED(folder=path)
            assert disk.about("unlisted") == [], path

    def test_a_relative_folder_stays_in_its_model_root(self, comfy, private, disk):
        up = os.path.join("..", "..", "..", "unlisted")
        assert list_checkpoint_entries(up) == []
        assert disk.about("unlisted") == []

    def test_links_in_an_allowed_folder_do_not_reach_out(self, comfy, private):
        shared = private.parent / "shared"
        shared.mkdir()
        (shared / "own.safetensors").write_bytes(b"x")
        (shared / "link.safetensors").symlink_to(private / "m.safetensors")
        comfy.allow(shared)
        names = [name for name, _ in list_checkpoint_entries(str(shared))]
        assert names == ["own.safetensors"]

    def test_model_settings(self, comfy, private, disk):
        for path in spellings(private, "m.safetensors", comfy.models):
            disk.seen.clear()
            assert model_paths(path) == [], path
            assert disk.about("unlisted") == [], path


class TestWhereFilesAreSaved:
    def test_save_image(self, comfy, private, disk):
        up = os.path.join("..", "..", "unlisted", "x")
        for prefix in [up, str(private / "x"), *SHARES, r"\\unlisted\share"]:
            disk.seen.clear()
            with pytest.raises(ValueError):
                get_save_image_path(prefix, 1, ".png", str(comfy.output))
            assert disk.about("unlisted") == [], prefix

    def test_compare_sheet(self, comfy, private, disk):
        for name in ["../../../unlisted/x", str(private), *SHARES, "a/../../unlisted"]:
            disk.seen.clear()
            with pytest.raises(ValueError):
                resolve_run_dir(str(comfy.output), name)
            assert disk.about("unlisted") == [], name

    def test_downloads(self, comfy, private, disk):
        paths = ["../unlisted", "models/../../unlisted", str(private), *SHARES]
        paths += [
            str(private / "missing"),
            str(comfy.models / ".." / ".." / "unlisted"),
        ]
        answers = set()
        for path in paths:
            disk.seen.clear()
            with pytest.raises(ValueError) as caught:
                CustomDownloader().resolve_output_dir(path)
            answers.add(str(caught.value))
            assert disk.about("unlisted") == [], path
        assert len(answers) == 1
        assert str(comfy.base) not in answers.pop()

    def test_the_downloader_does_not_name_folders_of_the_server(self, comfy):
        folder = comfy.models / "checkpoints"
        folder.mkdir()
        (folder / "m.bin").write_bytes(b"x")
        for sha256 in ("", "0" * 64):
            text = ModelDownloaderNode().download_model(
                "https://example.com/m.bin",
                "models/checkpoints",
                filename="m.bin",
                sha256=sha256,
            )["ui"]["text"][0]
            assert "models/checkpoints/m.bin" in text
            assert str(comfy.base) not in text


class TestTheSettingsFileIsOutOfReach:
    """Nothing that a request can start writes to the list of allowed folders."""

    def test_save_nodes(self, comfy):
        to_settings = "../user/kikotools/allowed_folders"
        with pytest.raises(ValueError):
            get_save_image_path(to_settings, 1, ".txt", str(comfy.output))
        with pytest.raises(ValueError):
            resolve_run_dir(str(comfy.output), "../../user/kikotools")

    @pytest.mark.parametrize("registered", [False, True])
    def test_downloader(self, comfy, registered):
        import folder_paths

        if registered:  # another node pack registered a folder that holds ours
            folder_paths.folder_names_and_paths["any"] = ([str(comfy.base)], set())
        for path in ("user/kikotools", str(comfy.user / "kikotools")):
            with pytest.raises(ValueError, match="inside a ComfyUI models"):
                CustomDownloader().resolve_output_dir(path)
        assert not comfy.settings.parent.exists()
