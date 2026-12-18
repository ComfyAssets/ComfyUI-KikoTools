"""Route handler tests for the Local Image Loader."""

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp.test_utils import make_mocked_request
from PIL import Image

from kikotools.base.allowed_folders import NOT_ALLOWED, FolderNotAllowedError
from kikotools.tools.local_image_loader import node as node_mod
from tests.conftest import JsonPost


def run(coro):
    return asyncio.run(coro)


def req(query=None, body=None):
    request = JsonPost(body)
    request.query = query or {}
    return request


@pytest.fixture
def env(tmp_path, monkeypatch, comfy):
    root = comfy.input
    Image.new("RGB", (400, 300), "red").save(root / "a.png")
    Image.new("RGBA", (40, 30), (1, 2, 3, 4)).save(root / "alpha.png")
    (root / "notes.txt").write_text("secret")
    (root / "sub").mkdir()
    for i in range(3):
        Image.new("RGB", (4, 4)).save(root / "sub" / f"i{i}.png")
    outside = tmp_path / "outside"
    outside.mkdir()
    Image.new("RGB", (4, 4)).save(outside / "o.png")
    cfg = tmp_path / "config.json"
    sel = tmp_path / "selections.json"
    monkeypatch.setattr(node_mod, "CONFIG_FILE", str(cfg))
    monkeypatch.setattr(node_mod, "SELECTIONS_FILE", str(sel))
    return SimpleNamespace(
        root=root, outside=outside, cfg=cfg, sel=sel, tmp=tmp_path, comfy=comfy
    )


def body(resp):
    return json.loads(resp.text)


class TestView:
    def test_serves_allowed_image(self, env):
        r = run(node_mod.view_image(req({"filepath": str(env.root / "a.png")})))
        assert r.status == 200

    def test_works_with_make_mocked_request(self, env):
        q = str(env.root / "a.png").replace("/", "%2F")
        r = run(node_mod.view_image(make_mocked_request("GET", f"/view?filepath={q}")))
        assert r.status == 200

    def test_missing_param_400(self, env):
        assert run(node_mod.view_image(req())).status == 400

    def test_null_byte_400(self, env):
        assert run(node_mod.view_image(req({"filepath": "a\0.png"}))).status == 400

    def test_non_image_in_root_403(self, env):
        r = run(node_mod.view_image(req({"filepath": str(env.root / "notes.txt")})))
        assert r.status == 403

    def test_outside_root_403(self, env):
        r = run(node_mod.view_image(req({"filepath": str(env.outside / "o.png")})))
        assert r.status == 403

    def test_ssh_key_style_403(self, env):
        assert run(node_mod.view_image(req({"filepath": "/etc/passwd"}))).status == 403

    def test_dotdot_traversal_403(self, env):
        p = str(env.root / ".." / "outside" / "o.png")
        assert run(node_mod.view_image(req({"filepath": p}))).status == 403

    def test_missing_file_404(self, env):
        r = run(node_mod.view_image(req({"filepath": str(env.root / "no.png")})))
        assert r.status == 404

    def test_dotdot_inside_root_is_fine(self, env):
        p = str(env.root / "sub" / ".." / "a.png")
        assert run(node_mod.view_image(req({"filepath": p}))).status == 200


class TestViewMedia:
    def test_video_and_audio_served(self, env):
        for name in ("clip.mp4", "song.mp3"):
            (env.root / name).write_bytes(b"x")
            r = run(node_mod.view_image(req({"filepath": str(env.root / name)})))
            assert r.status == 200

    def test_video_outside_root_403(self, env):
        (env.outside / "clip.mp4").write_bytes(b"x")
        r = run(node_mod.view_image(req({"filepath": str(env.outside / "clip.mp4")})))
        assert r.status == 403

    def test_key_files_rejected(self, env):
        for name in ("id_rsa", "id_rsa.pem", "notes.txt"):
            (env.root / name).write_text("secret")
            r = run(node_mod.view_image(req({"filepath": str(env.root / name)})))
            assert r.status == 403

    def test_thumbnail_stays_image_only(self, env):
        (env.root / "clip.mp4").write_bytes(b"x")
        r = run(node_mod.get_thumbnail(req({"filepath": str(env.root / "clip.mp4")})))
        assert r.status == 403

    def test_folder_selection_ok(self, env):
        p = str(env.root / "sub")
        r = run(
            node_mod.set_node_selection(
                req(body={"node_id": 2, "path": p, "type": "folder"})
            )
        )
        assert r.status == 200
        assert json.loads(env.sel.read_text())["2"]["folder"] == {"path": p}

    def test_folder_selection_disallowed_403(self, env):
        for p in (str(env.outside), str(env.root / "a.png"), "/etc"):
            r = run(
                node_mod.set_node_selection(
                    req(body={"node_id": 2, "path": p, "type": "folder"})
                )
            )
            assert r.status == 403, p

    def test_video_selection_allowed_but_not_loaded(self, env):
        (env.root / "clip.mp4").write_bytes(b"x")
        p = str(env.root / "clip.mp4")
        r = run(
            node_mod.set_node_selection(
                req(body={"node_id": 1, "path": p, "type": "video"})
            )
        )
        assert r.status == 200


class TestThumbnail:
    def test_jpeg_for_opaque(self, env):
        r = run(node_mod.get_thumbnail(req({"filepath": str(env.root / "a.png")})))
        assert r.status == 200 and r.content_type == "image/jpeg"

    def test_png_for_alpha(self, env):
        r = run(node_mod.get_thumbnail(req({"filepath": str(env.root / "alpha.png")})))
        assert r.status == 200 and r.content_type == "image/png"

    def test_errors(self, env):
        t = node_mod.get_thumbnail
        assert run(t(req())).status == 400
        assert run(t(req({"filepath": "a\0"}))).status == 400
        assert run(t(req({"filepath": str(env.root / "notes.txt")}))).status == 403
        assert run(t(req({"filepath": str(env.outside / "o.png")}))).status == 403
        assert run(t(req({"filepath": str(env.root / "no.png")}))).status == 404

    def test_corrupt_image_500(self, env):
        (env.root / "bad.png").write_bytes(b"not an image")
        r = run(node_mod.get_thumbnail(req({"filepath": str(env.root / "bad.png")})))
        assert r.status == 500


class TestImages:
    def test_lists_and_paginates(self, env):
        r = run(
            node_mod.get_local_images(
                req({"directory": str(env.root / "sub"), "per_page": "2"})
            )
        )
        data = body(r)
        assert r.status == 200
        assert len(data["items"]) == 2
        assert data["total_pages"] == 2
        assert data["parent_directory"] == str(env.root)
        assert json.loads(env.cfg.read_text())["last_path"] == str(env.root / "sub")

    def test_root_has_no_parent(self, env):
        r = run(node_mod.get_local_images(req({"directory": str(env.root)})))
        assert body(r)["parent_directory"] is None

    def test_outside_root_403_and_last_path_not_saved(self, env):
        r = run(node_mod.get_local_images(req({"directory": str(env.outside)})))
        assert r.status == 403
        assert not env.cfg.exists()

    def test_root_slash_403(self, env):
        assert run(node_mod.get_local_images(req({"directory": "/"}))).status == 403

    def test_missing_directory_param_400(self, env):
        assert run(node_mod.get_local_images(req())).status == 400
        assert run(node_mod.get_local_images(req({"directory": "x\0"}))).status == 400

    def test_nonexistent_404(self, env):
        r = run(node_mod.get_local_images(req({"directory": str(env.root / "zz")})))
        assert r.status == 404

    @pytest.mark.parametrize(
        "extra",
        [{"page": "abc"}, {"per_page": "x"}, {"page": "0"}, {"page": "-3"}],
    )
    def test_bad_paging_400(self, env, extra):
        q = {"directory": str(env.root), **extra}
        assert run(node_mod.get_local_images(req(q))).status == 400

    def test_per_page_clamped(self, env):
        for raw, expected in [("0", 1), ("-5", 1), ("100000", 200)]:
            r = run(
                node_mod.get_local_images(
                    req({"directory": str(env.root / "sub"), "per_page": raw})
                )
            )
            assert r.status == 200
            if expected == 1:
                assert len(body(r)["items"]) == 1
            else:
                assert len(body(r)["items"]) == 3

    def test_scan_error_500(self, env):
        with patch.object(node_mod, "scan_directory", side_effect=OSError("boom")):
            r = run(node_mod.get_local_images(req({"directory": str(env.root)})))
        assert r.status == 500
        assert "boom" not in r.text

    def test_flags(self, env):
        q = {
            "directory": str(env.root),
            "show_videos": "true",
            "show_audio": "true",
            "hide_dot_folders": "false",
            "sort_by": "date",
            "sort_order": "desc",
        }
        assert run(node_mod.get_local_images(req(q))).status == 200


class TestListDirectories:
    def suggest(self, path):
        return body(run(node_mod.list_directories(req({"path": str(path)}))))

    def test_directories_only_no_files(self, env):
        typed = str(env.root) + os.sep
        assert self.suggest(typed) == {"directories": [os.path.join(typed, "sub")]}

    def test_completes_a_name(self, env):
        (env.root / "Subject").mkdir()
        got = self.suggest(env.root / "sub")["directories"]
        assert got == [str(env.root / "sub"), str(env.root / "Subject")]

    def test_completes_in_a_listed_folder(self, env):
        (env.outside / "set").mkdir()
        assert self.suggest(f"{env.outside}{os.sep}") == {"directories": []}
        env.comfy.allow(env.outside)
        got = self.suggest(f"{env.outside}{os.sep}")["directories"]
        assert got == [os.path.join(f"{env.outside}{os.sep}", "set")]

    def test_every_other_place_gets_the_same_answer(self, env, disk):
        for path in (
            "",
            "a\0b",
            "relative",
            os.path.abspath(os.sep),
            str(env.tmp) + os.sep,
            str(env.outside) + os.sep,
            str(env.tmp / "missing") + os.sep,
            str(env.root),  # its siblings are outside
        ):
            disk.seen.clear()
            assert self.suggest(path) == {"directories": []}, path
            assert disk.about(env.outside) == [], path
            assert disk.about("missing") == [], path

    def test_unreadable_folder_gives_nothing(self, env):
        with patch.object(node_mod, "list_subdirectories", side_effect=PermissionError):
            assert self.suggest(env.root) == {"directories": []}


class TestSelectionAndConfig:
    def test_set_selection_ok(self, env):
        p = str(env.root / "a.png")
        r = run(
            node_mod.set_node_selection(
                req(body={"node_id": 5, "path": p, "type": "image"})
            )
        )
        assert r.status == 200
        assert json.loads(env.sel.read_text())["5"]["image"] == {"path": p}

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"node_id": 1, "path": "", "type": "image"},
            {"node_id": 1, "path": ["x"], "type": "image"},
            {"node_id": 1, "path": "a\0.png", "type": "image"},
            [1, 2],
        ],
    )
    def test_set_selection_bad_input_400(self, env, payload):
        assert run(node_mod.set_node_selection(req(body=payload))).status == 400

    def test_set_selection_bad_json_400(self, env):
        r = run(node_mod.set_node_selection(req(body=ValueError("bad"))))
        assert r.status == 400

    def test_set_selection_disallowed_403(self, env):
        for p in (
            "/etc/passwd",
            str(env.root / "notes.txt"),
            str(env.outside / "o.png"),
        ):
            r = run(
                node_mod.set_node_selection(
                    req(body={"node_id": 1, "path": p, "type": "image"})
                )
            )
            assert r.status == 403
        assert not env.sel.exists()

    def test_set_selection_unknown_type_400(self, env):
        payload = {"node_id": 1, "path": str(env.root / "a.png"), "type": "refs"}
        assert run(node_mod.set_node_selection(req(body=payload))).status == 400

    def test_last_path_only_while_allowed(self, env):
        def last():
            return body(run(node_mod.get_last_path(req())))["last_path"]

        assert last() == ""
        node_mod.save_config({"last_path": str(env.outside)})
        assert last() == ""
        env.comfy.allow(env.outside)
        assert last() == str(env.outside)

    def test_folders_for_the_menu(self, env):
        env.comfy.allow(env.outside)
        assert body(run(node_mod.get_allowed_folders(req()))) == {
            "folders": [str(env.root), str(env.comfy.output), str(env.outside)],
            "settings_file": "ComfyUI/user/kikotools/allowed_folders.txt",
            "waiting": 0,
        }

    @pytest.mark.parametrize("handler", ["set_node_selection", "set_node_refs"])
    def test_posts_come_from_our_own_page(self, env, handler):
        path = str(env.root / "a.png")
        payload = {"node_id": 1, "path": path, "type": "image", "paths": [path]}
        post = getattr(node_mod, handler)
        assert run(post(JsonPost(payload))).status == 200
        env.sel.unlink()
        foreign = {"Origin": "https://example.com"}
        assert run(post(JsonPost(payload, headers=foreign))).status == 403
        assert run(post(JsonPost(payload, content_type="text/plain"))).status == 415
        assert not env.sel.exists()


class TestPicksOfAWorkflow:
    """The panel sends a workflow's saved picks, or none for a new node."""

    def select(self, **payload):
        return run(node_mod.set_node_selection(req(body={"node_id": 7, **payload})))

    def refs(self, *paths, **extra):
        payload = {"node_id": 7, "paths": [str(p) for p in paths], **extra}
        return run(node_mod.set_node_refs(req(body=payload)))

    def load(self):
        return node_mod.LocalImageLoaderNode().load_media("7")

    def stored(self):
        return body(run(node_mod.get_node_selection(req({"node_id": "7"}))))

    def test_a_pick_can_be_cleared(self, env):
        env.sel.write_text(
            json.dumps({"7": {"image": {"path": str(env.outside / "o.png")}}})
        )
        with pytest.raises(FolderNotAllowedError):
            self.load()
        assert self.select(path=None, type="image").status == 200
        image, info, *_ = self.load()
        assert image.shape == (1, 1, 1, 4) and info == ""

    def test_clearing_one_kind_keeps_the_others(self, env):
        self.select(path=str(env.root), type="folder")
        self.select(path=str(env.root / "a.png"), type="image")
        self.select(path=None, type="image")
        assert json.loads(env.sel.read_text())["7"] == {
            "folder": {"path": str(env.root)}
        }
        assert self.select(path=None, type="video").status == 200

    def test_a_saved_image_that_is_not_allowed_stops_the_run(self, env):
        path = str(env.outside / "o.png")
        r = self.select(path=path, type="image", from_workflow=True)
        assert r.status == 403
        with pytest.raises(FolderNotAllowedError, match="allowed_folders.txt"):
            self.load()
        assert str(env.outside) not in env.sel.read_text()

        env.comfy.allow(env.outside)
        assert self.select(path=path, type="image", from_workflow=True).status == 200
        assert self.load()[0].shape == (1, 4, 4, 3)

    def test_saved_refs_that_are_not_allowed_stop_the_run(self, env):
        good, bad = env.root / "a.png", env.outside / "o.png"
        assert self.refs(good).status == 200
        assert self.refs(good, bad, from_workflow=True).status == 403
        with pytest.raises(FolderNotAllowedError, match="allowed_folders.txt"):
            self.load()
        assert str(env.outside) not in env.sel.read_text()

        env.comfy.allow(env.outside)
        assert self.refs(good, bad, from_workflow=True).status == 200
        assert len(self.load()[3]) == 2

    def test_clearing_the_refs_ends_the_stop(self, env):
        self.refs(env.outside / "o.png", from_workflow=True)
        assert self.refs().status == 200
        assert self.load()[3] == []

    def test_a_refused_click_changes_nothing(self, env):
        good, bad = env.root / "a.png", env.outside / "o.png"
        self.refs(good)
        self.select(path=str(good), type="image")
        assert self.refs(good, bad).status == 403
        assert self.select(path=str(bad), type="image").status == 403
        image, _, _, refs, _ = self.load()
        assert image.shape == (1, 300, 400, 3) and len(refs) == 1

    def test_what_is_stored_for_a_workflow_of_an_older_version(self, env):
        assert self.stored() == {"image": "", "error": ""}
        path = str(env.root / "a.png")
        self.select(path=path, type="image")
        assert self.stored() == {"image": path, "error": ""}
        env.sel.write_text(
            json.dumps({"7": {"image": {"path": str(env.outside / "o.png")}}})
        )
        assert self.stored() == {"image": "", "error": NOT_ALLOWED}
        self.select(path=str(env.outside / "o.png"), type="image", from_workflow=True)
        assert self.stored() == {"image": "", "error": NOT_ALLOWED}


class TestLoadMediaGuard:
    @pytest.mark.parametrize("kind", ["image", "folder", "refs"])
    def test_pick_outside_says_what_to_do(self, env, kind):
        path = str(env.outside if kind == "folder" else env.outside / "o.png")
        entry = {"paths": [path]} if kind == "refs" else {"path": path}
        env.sel.write_text(json.dumps({"7": {kind: entry}}))
        with pytest.raises(FolderNotAllowedError) as caught:
            node_mod.LocalImageLoaderNode().load_media("7")
        assert "allowed_folders.txt" in str(caught.value)
        assert str(env.outside) not in str(caught.value)
        # Opening a folder replaces the stored one; an image is picked or cleared.
        says = "Open an allowed folder" if kind == "folder" else "clear the pick"
        assert says in str(caught.value)

        env.comfy.allow(env.outside)
        *_, refs, _ = node_mod.LocalImageLoaderNode().load_media("7")
        assert len(refs) == (1 if kind == "refs" else 0)

    def test_non_image_selection_refused(self, env):
        env.sel.write_text(
            json.dumps({"7": {"image": {"path": str(env.root / "notes.txt")}}})
        )
        _, info, folder, *_ = node_mod.LocalImageLoaderNode().load_media("7")
        assert info == "" and folder == ""

    def test_allowed_selection_loads(self, env):
        env.sel.write_text(
            json.dumps({"7": {"image": {"path": str(env.root / "a.png")}}})
        )
        image, info, folder, *_ = node_mod.LocalImageLoaderNode().load_media("7")
        assert image.shape == (1, 300, 400, 3)
        assert json.loads(info)["width"] == 400
        assert folder == os.path.realpath(env.root)

    def test_load_error_is_swallowed(self, env):
        (env.root / "bad.png").write_bytes(b"junk")
        env.sel.write_text(
            json.dumps({"7": {"image": {"path": str(env.root / "bad.png")}}})
        )
        image, info, folder, *_ = node_mod.LocalImageLoaderNode().load_media("7")
        assert info == "" and folder == ""


class TestPersistence:
    def test_selections_corrupt_file(self, env):
        env.sel.write_text("{nope")
        assert node_mod.load_selections() == {}

    def test_config_corrupt_file(self, env):
        env.cfg.write_text("{nope")
        assert node_mod.load_config() == {}

    def test_save_errors_logged_not_raised(self, env, monkeypatch):
        monkeypatch.setattr(node_mod, "SELECTIONS_FILE", "/nonexistent_dir/x.json")
        monkeypatch.setattr(node_mod, "CONFIG_FILE", "/nonexistent_dir/y.json")
        node_mod.save_selections({"a": 1})
        node_mod.save_config({"a": 1})


class TestSetNodeRefs:
    def _post(self, body_):
        return run(node_mod.set_node_refs(req(body=body_)))

    def test_saves_paths_in_order(self, env):
        paths = [str(env.root / "a.png"), str(env.root / "alpha.png")]
        r = self._post({"node_id": 5, "paths": paths})
        assert r.status == 200
        assert json.loads(env.sel.read_text())["5"]["refs"] == {"paths": paths}

    def test_keeps_other_selections(self, env):
        p = str(env.root / "a.png")
        run(
            node_mod.set_node_selection(
                req(body={"node_id": 5, "path": p, "type": "image"})
            )
        )
        self._post({"node_id": 5, "paths": [p]})
        saved = json.loads(env.sel.read_text())["5"]
        assert saved["image"] == {"path": p}
        assert saved["refs"] == {"paths": [p]}

    def test_empty_list_clears(self, env):
        p = str(env.root / "a.png")
        self._post({"node_id": 5, "paths": [p]})
        r = self._post({"node_id": 5, "paths": []})
        assert r.status == 200
        assert json.loads(env.sel.read_text())["5"]["refs"] == {"paths": []}

    @pytest.mark.parametrize(
        "payload",
        [
            ValueError("bad"),
            [],
            {"paths": []},
            {"node_id": 1},
            {"node_id": 1, "paths": "a.png"},
            {"node_id": 1, "paths": [3]},
            {"node_id": 1, "paths": [""]},
            {"node_id": 1, "paths": ["a\0b.png"]},
        ],
    )
    def test_malformed_400(self, env, payload):
        assert self._post(payload).status == 400
        assert not env.sel.exists()

    def test_too_many_400(self, env):
        p = str(env.root / "a.png")
        assert self._post({"node_id": 1, "paths": [p] * 257}).status == 400
        assert self._post({"node_id": 1, "paths": [p] * 256}).status == 200

    @pytest.mark.parametrize("name", ["notes.txt", "clip.mp4", "song.mp3"])
    def test_non_image_403_saves_nothing(self, env, name):
        (env.root / name).write_bytes(b"x")
        good = str(env.root / "a.png")
        r = self._post({"node_id": 1, "paths": [good, str(env.root / name)]})
        assert r.status == 403
        assert not env.sel.exists()

    def test_outside_root_403(self, env):
        r = self._post({"node_id": 1, "paths": [str(env.outside / "o.png")]})
        assert r.status == 403
        assert not env.sel.exists()
