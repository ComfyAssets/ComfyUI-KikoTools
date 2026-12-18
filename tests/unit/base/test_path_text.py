"""Path checks that use the text only, with the rules of both systems."""

import pytest

from kikotools.base.path_text import (
    clean_local_path,
    is_device_name,
    is_device_path,
    is_inside_text,
    is_network_path,
    join_inside,
)

NETWORK = [
    r"\\host\share\a.png",
    "//host/share/a.png",
    r"\/host\share",
    r"/\host\share",
    r"\\host",
    r"\\?\UNC\host\share\a.png",
    "//?/unc/host/share",
    r"\\.\UNC\host\share",
]
DEVICE = [
    r"\\?\C:\data",
    r"\\.\PhysicalDrive0",
    "//./pipe/x",
    "//?/C:/x",
    r"\??\C:\x",
]


@pytest.mark.parametrize("path", NETWORK)
def test_network_spellings(path):
    assert is_network_path(path)
    assert clean_local_path(path, windows=True) is None
    assert clean_local_path(path, windows=False) is None
    assert join_inside("C:\\in", path, windows=True) is None
    assert join_inside("/in", path, windows=False) is None


@pytest.mark.parametrize("path", DEVICE)
def test_device_spellings(path):
    assert is_device_path(path) and not is_network_path(path)
    assert clean_local_path(path, windows=True) is None
    assert clean_local_path(path, windows=False) is None
    assert join_inside("C:\\in", path, windows=True) is None


@pytest.mark.parametrize("path", ["C:\\a", "/a", "a\\b", "", "/a//b", "C:/a"])
def test_ordinary_spellings_are_neither(path):
    assert not is_network_path(path) and not is_device_path(path)


@pytest.mark.parametrize(
    "path",
    [None, 5, b"C:\\a", "", "C:\\a\0", "a", "C:a", "\\a", "/a", "C:"]
    + ["C:\\a\\con", "C:\\a\\NUL.png", "C:\\a\\x.png:y.png", "C:\\a\\b. \\c"]
    + ["C:\\a\\b.", "C:\\a\\b "],
)
def test_not_a_plain_windows_path(path):
    assert clean_local_path(path, windows=True) is None


@pytest.mark.parametrize("path", [None, "", "a/b", "~/a", "/a\0b", "C:\\a", "C:/a"])
def test_not_a_plain_posix_path(path):
    assert clean_local_path(path, windows=False) is None


def test_clean_paths_are_normalized():
    assert clean_local_path("C:/a/./b/../c/", windows=True) == "C:\\a\\c"
    assert clean_local_path("/a/./b/../c/", windows=False) == "/a/c"
    # These names are only special on Windows.
    assert clean_local_path("/data/aux/x. ", windows=False) == "/data/aux/x. "


@pytest.mark.parametrize(
    "path,root,windows,inside",
    [
        ("C:\\Data\\set", "c:\\data", True, True),
        ("C:\\data", "C:\\data\\", True, True),
        ("C:\\data2", "C:\\data", True, False),
        ("C:\\data\\..\\x", "C:\\data", True, False),
        ("D:\\data", "C:\\data", True, False),
        ("/data/set", "/data", False, True),
        ("/Data", "/data", False, False),
        ("/data2", "/data", False, False),
        ("/data/../x", "/data", False, False),
        ("data", "/data", False, False),
    ],
)
def test_inside(path, root, windows, inside):
    assert is_inside_text(path, root, windows) is inside


@pytest.mark.parametrize(
    "name,windows,joined",
    [
        ("a/b.txt", False, "/in/a/b.txt"),
        (".", False, "/in"),
        ("a/../b", False, "/in/b"),
        ("../x", False, None),
        ("a/../../x", False, None),
        ("/etc/x", False, None),
        ("", False, None),
        (None, False, None),
        ("a\0", False, None),
        ("a\\b.txt", True, "C:\\in\\a\\b.txt"),
        (".", True, "C:\\in"),
        ("..\\x", True, None),
        ("C:x", True, None),
        ("D:x", True, None),
        ("D:\\x", True, None),
        ("\\x", True, None),
        ("/x", True, None),
        ("a\\nul.txt", True, None),
        ("a.txt:b", True, None),
    ],
)
def test_join_inside(name, windows, joined):
    root = "C:\\in" if windows else "/in"
    assert join_inside(root, name, windows) == joined


def test_join_inside_a_network_root_the_operator_chose():
    share, folder = r"\\nas\models", r"\\nas\models\ai"
    assert join_inside(share, "loras", windows=True) == r"\\nas\models\loras"
    assert join_inside(folder, "loras", windows=True) == r"\\nas\models\ai\loras"
    assert join_inside(folder, r"..\other", windows=True) is None
    assert join_inside(folder, r"\\other\share", windows=True) is None


@pytest.mark.parametrize(
    "name", ["con", "AUX.txt", "com1", "lpt9.x", "nul .x", "CONIN$"]
)
def test_device_names(name):
    assert is_device_name(name)


@pytest.mark.parametrize("name", ["console", "com", "com10", "auxiliary.txt", "a.con"])
def test_not_device_names(name):
    assert not is_device_name(name)
