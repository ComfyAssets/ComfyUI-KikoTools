# CRT and LogicUtils Replacement Nodes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add four KikoTools nodes (Boolean Invert, String To Combo, Save Latent To Folder, Load Latest Latent) so crt-nodes and comfyui-logicutils can be disabled.

**Architecture:** Three new tools under `kikotools/tools/`: `boolean_invert/`, `string_to_combo/`, and `latent_files/` (both latent nodes share one `logic.py` for the folder rule and the file format). Pure logic in `logic.py`, thin ComfyUI classes in `node.py`. No frontend code.

**Tech Stack:** Python 3.12, ComfyUI node API, torch, safetensors, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-crt-logicutils-port-design.md`

## Global Constraints

- Work in worktree `../ComfyUI-KikoTools-crtport`, branch `feat/crt-logicutils-port` from `origin/main`. Do not edit the main checkout. The spec is untracked in the main checkout: copy it into the worktree and commit it with Task 1.
- Base class `ComfyAssetsBaseNode`; relative imports only inside `kikotools` (a guard test bans absolute ones).
- Node ids and display names (spec headings): `KikoBooleanInvert` "Kiko Boolean Invert", `KikoStringToCombo` "Kiko String To Combo", `KikoSaveLatentToFolder` "Kiko Save Latent To Folder", `KikoLoadLatestLatent` "Kiko Load Latest Latent". Register each in `kikotools/__init__.py` (`NODE_CLASS_MAPPINGS` and `NODE_DISPLAY_NAME_MAPPINGS`).
- Categories: Boolean Invert and String To Combo `🫶 ComfyAssets/🛠️ Utils`; both latent nodes `🫶 ComfyAssets/📦 Latents`.
- No `print` calls, no frontend JS, no change to `KikoWorkflowTimer`.
- Test env: build per memory note (uv, Python 3.12, CPU torch) at `$V`, plus `uv pip install safetensors`; add `safetensors` to `requirements-dev.txt` (ComfyUI already ships it at run time, so not to `pyproject.toml` dependencies). Run `$V/bin/python -m pytest <path> -p no:cacheprovider -q`; full suite adds `--cov=kikotools` (floor 85%); `$V/bin/black --check kikotools tests`; `$V/bin/flake8 <changed dirs>`.
- Commits: `type(scope): imperative subject` with a bullet body. Push with an explicit refspec (`git push origin feat/crt-logicutils-port`).

## Review Focus

- `h3-scenes` keeps `BooleanInvert` bypassed (mode 4) by default and relies on bypass passing the input BOOLEAN through to the output. The Kiko node must have exactly one BOOLEAN input and one BOOLEAN output so bypass still passes `False` through. (Task 1 test.)
- A negative `index` beyond the list start (`-5` on 3 parts) raises `IndexError` in logicutils. Parity means ours raises too, not a clamp. (Task 2 parity table.)
- ComfyUI's output directory may itself be a symlink, and the h3 workflow passes an absolute path under `<ComfyUI>/output`. Compare resolved real paths, so an absolute path inside a symlinked output dir passes and a symlink inside it pointing outside fails. (Task 3 tests.)
- A latent folder holding non-latent files (a `.json`, a partially written temp file) must not be picked by the loader. Only `*.safetensors` files directly in the folder count, and the saver writes to a temp name and renames, so a half-written file never matches. (Task 3 tests.)
- `batch_index` is a Python list of ints and the latent tensor can be non-contiguous; safetensors accepts only contiguous tensors. Save `batch_index` as an int64 tensor and restore it as a `list[int]`; save `.contiguous()` tensors. (Task 3 round trip with a transposed tensor.)

---

### Task 1: Kiko Boolean Invert

**Files:**
- Create: `kikotools/tools/boolean_invert/__init__.py`, `node.py`
- Modify: `kikotools/__init__.py`
- Test: `tests/unit/tools/test_boolean_invert.py`

**Interfaces:**
- Produces: `KikoBooleanInvertNode` with `INPUT_TYPES()["required"] == {"value": ("BOOLEAN", {"default": True})}`, `RETURN_TYPES = ("BOOLEAN",)`, `RETURN_NAMES = ("value",)`, `FUNCTION = "invert"`, `invert(self, value: bool) -> Tuple[bool]` returning `(not value,)`. No `IS_CHANGED`, no `VALIDATE_INPUTS`. The logic is one expression, so no `logic.py`.

- [ ] **Step 1: Write failing tests:** `invert(True) == (False,)`, `invert(False) == (True,)`; required inputs are exactly one BOOLEAN named `value` with default `True` and `RETURN_TYPES == ("BOOLEAN",)` (the bypass rule in Review Focus); class has no `IS_CHANGED` or `VALIDATE_INPUTS` attribute; `CATEGORY == "🫶 ComfyAssets/🛠️ Utils"`; `kikotools.NODE_CLASS_MAPPINGS["KikoBooleanInvert"]` and display name "Kiko Boolean Invert".
- [ ] **Step 2: Run** — FAIL on import.
- [ ] **Step 3: Implement** and register.
- [ ] **Step 4: Run** the test file, full suite with coverage, black, flake8 — pass.
- [ ] **Step 5: Commit** `feat(boolean_invert): add Kiko Boolean Invert` (also adds the spec and this plan under `docs/superpowers/`).

### Task 2: Kiko String To Combo

**Files:**
- Create: `kikotools/tools/string_to_combo/__init__.py`, `logic.py`, `node.py`
- Modify: `kikotools/__init__.py`
- Test: `tests/unit/tools/test_string_to_combo.py`

**Interfaces:**
- Produces: `logic.pick(string: Any, separator: Optional[str], index: int = 0) -> Any`; `KikoStringToComboNode` with required `string` (`STRING`, default `""`), `separator` (`STRING`, default `"$"`), optional `index` (`INT`, default 0, no min or max so negatives work), `RETURN_TYPES = (AnyType("*"),)` from `...base.any_type`, `RETURN_NAMES = ("value",)`, `FUNCTION = "convert"`, `convert(self, string, separator, index=0)` returning `(pick(...),)`.

- [ ] **Step 1: Write failing tests.** Copy the logicutils body verbatim into the test as `oracle(string, separator, index=0)`:
  ```python
  def oracle(string, separator, index=0):
      if isinstance(string, (float, int, bool)):
          return string
      if separator == "" or separator == None or separator not in string:  # noqa: E711
          return string
      splitted = string.split(separator)
      if index >= len(splitted):
          return splitted[-1]
      return splitted[index]
  ```
  Parametrised parity test over: `("euler", "$", 0)`, `("a$b$c", "$", 0)`, `("a$b$c", "$", 2)`, `("a$b$c", "$", 7)`, `("a$b$c", "$", -1)`, `("a$b$c", "$", -3)`, `("a$$c", "$", 1)` (empty part), `("$", "$", 0)`, `("a,b", "", 1)`, `("a,b", None, 1)`, `("a,b", "$", 1)`, `(1.5, "$", 0)`, `(3, "$", 0)`, `(True, "$", 0)`, `("", "$", 0)`, `("a::b", "::", 1)`. Each asserts `pick(*args) == oracle(*args)` and the same type. Separate test: `("a$b$c", "$", -5)` raises `IndexError` in both. Node test: `convert` returns a 1-tuple; `index` input has no `min`; registration and display name.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `pick` with the same branch order as the oracle (no clamping of negatives) and the node.
- [ ] **Step 4: Run** file, full suite with coverage, black, flake8 — pass.
- [ ] **Step 5: Commit** `feat(string_to_combo): add Kiko String To Combo`.

### Task 3: Latent save and load nodes

**Files:**
- Create: `kikotools/tools/latent_files/__init__.py`, `logic.py`, `node.py`
- Modify: `kikotools/__init__.py`, `requirements-dev.txt`
- Test: `tests/unit/tools/latent_files/__init__.py`, `test_logic.py`, `test_node.py`

**Interfaces:**
- Produces in `logic.py` (pure, no `folder_paths` import):
  - `resolve_folder(folder: str, output_dir: str) -> str`: strip `folder`; empty raises `ValueError("Latent folder is empty")`. Relative paths join onto `output_dir`. Resolve both with `os.path.realpath`; the result must equal the real output dir or lie under it (`os.path.commonpath`), else `ValueError` whose message names the folder and says it must be inside ComfyUI's output folder. Returns the real path.
  - `latent_filename(filename: str, suffix: str) -> str`: `f"{filename.strip()}{suffix.strip()}.safetensors"`; empty `filename` uses `f"latent_{secrets.token_hex(8)}"` (16 hex chars).
  - `save_latent(latent: Dict[str, Any], folder: str, name: str) -> str`: `os.makedirs(exist_ok=True)`; tensors: `latent` = `samples.contiguous()`, plus `noise_mask` (contiguous) and `batch_index` (`torch.tensor(..., dtype=torch.int64)`) when present in the dict. Write with `safetensors.torch.save_file` to `<name>.tmp` in the same folder, then `os.replace` onto the final name. Returns the final path. A latent without `samples` raises `ValueError`.
  - `latent_files(folder: str, sort_by: str, oldest_first: bool) -> List[str]`: paths of `*.safetensors` regular files directly in `folder`. `date`: newest mtime first; `name`: natural order A to Z via `kikotools.base.model_folders.natural_sort`; `oldest_first` reverses. Missing folder raises `FileNotFoundError`, no files raises `FileNotFoundError` naming the folder; unknown `sort_by` raises `ValueError`.
  - `load_latent(path: str) -> Dict[str, Any]`: `safetensors.torch.load_file`; a file without a `latent` key raises `ValueError` (not `KeyError`) naming the file. Returns `{"samples": ...}` plus `noise_mask` and `batch_index` (as `list[int]`) when stored.
  - `SORT_CHOICES = ("date", "name")`.
- Produces in `node.py`: `KikoSaveLatentToFolderNode` (required `latent` LATENT, `folder` STRING default `""`, `filename` STRING default `"latent"`, `suffix` STRING default `""`; `RETURN_TYPES = ("LATENT",)`, `RETURN_NAMES = ("latent",)`, `OUTPUT_NODE = True`, `FUNCTION = "save"`, returns the input dict unchanged) and `KikoLoadLatestLatentNode` (required `folder` STRING default `""`, `sort_by` combo `["date", "name"]` default `date`, `oldest_first` BOOLEAN default False; `RETURN_TYPES = ("LATENT",)`, `RETURN_NAMES = ("latent",)`, `FUNCTION = "load"`; classmethod `IS_CHANGED(cls, folder, sort_by, oldest_first)` returns `f"{path}:{mtime_ns}"` of the first file, or `f"error: {exc}"` on any error, never raising). Both get the output dir from `folder_paths.get_output_directory()`, imported inside the method.

- [ ] **Step 1: Write failing tests** (use `tmp_path` as the output dir):
  - `resolve_folder`: `"latents/x"` → `<out>/latents/x`; absolute path inside `<out>` passes; absolute `/tmp/elsewhere` raises with the folder in the message; `"../x"` and `"a/../../x"` raise; `""` and `"  "` raise; `<out>` given as a symlink to a real dir accepts an absolute path written through the symlink and through the real path; a symlink inside `<out>` pointing outside raises.
  - `latent_filename("shot", "_a") == "shot_a.safetensors"`; `latent_filename("", "")` matches `^latent_[0-9a-f]{16}\.safetensors$`.
  - Round trip: save `{"samples": torch.randn(2, 4, 8, 8).transpose(2, 3), "noise_mask": torch.ones(2, 1, 8, 8), "batch_index": [3, 5]}`, load: `torch.equal` on samples and mask, `batch_index == [3, 5]` and is a list. Save without extras loads with only `samples`. No `.tmp` file left after save. Saving twice with the same name overwrites.
  - CRT format: a file written by `save_file({"latent": t}, p)` loads as `{"samples": t}`.
  - `latent_files`: three files with mtimes set by `os.utime` and names `f2`, `f10`, `f1`: `date` newest first and reversed with `oldest_first`; `name` gives `f1, f2, f10` and reversed. A `notes.json`, a `x.safetensors.tmp` and a subfolder `sub.safetensors/` are ignored. Missing folder and empty folder raise `FileNotFoundError`; `sort_by="alphabetical"` raises `ValueError`.
  - `load_latent` on a safetensors file without `latent` raises `ValueError` naming the file.
  - Node tests (patch `sys.modules["folder_paths"].get_output_directory` to return `tmp_path`): save returns the same dict object and writes `<out>/<folder>/<filename><suffix>.safetensors`; save with folder outside raises; load returns the newest; `IS_CHANGED` changes after a new save and returns an `"error: "` string for a missing folder; both registered with display names; `OUTPUT_NODE` is True on save.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `logic.py`, `node.py`, `__init__.py` (export both), register both, add `safetensors` to `requirements-dev.txt`.
- [ ] **Step 4: Run** files, full suite with coverage, `tests/unit/test_package_contents.py`, black, flake8 — pass.
- [ ] **Step 5: Commit** `feat(latent_files): add Kiko latent save and load nodes`.

### Task 4: Docs

**Files:**
- Create: `examples/documentation/latent_files.md`, `examples/documentation/string_to_combo.md`
- Modify: `README.md` (node list and a short section per new node, matching how other nodes appear), `CHANGELOG.md` (`## Unreleased` → `### Added`, one bullet per node naming the node it replaces)

- [ ] **Step 1: Write** the docs: what each node does, the inputs, the folder rule (relative to the output folder, absolute only inside it), that CRT latent files load unchanged, that the loader raises on a missing or empty folder, and the String To Combo split rule with an example. Plain short sentences.
- [ ] **Step 2: Run** `pytest tests -k "readme or docs or changelog" -p no:cacheprovider -q` and black — pass.
- [ ] **Step 3: Commit** `docs: document the Kiko latent, invert and string-to-combo nodes`.

## Out of scope (after the release, in `comfy-tools`, needs the product owner's OK)

Workflow migration script, `make_h3_story.py` update (CRT `folder_path` + `subfolder_name` join into the Kiko `folder`; `input_boolean` becomes `value`; `invert_order` becomes `oldest_first`; `alphabetical` becomes `name`), disabling both packs, and re-measuring page load. Checked against the builder on 2026-12-05: the loader only feeds the `on_true` side of a lazy `ComfySwitchNode` driven by `redecode_only`, so a raising loader does not affect normal runs.
