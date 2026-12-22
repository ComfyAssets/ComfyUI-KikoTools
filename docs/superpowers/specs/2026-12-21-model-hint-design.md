# Kiko Model Hint: design

Status: approved 2026-12-21. The points under "Decisions" were left to the implementation.

## Problem

Every finetune wants its own steps, CFG, sampler and scheduler, and they are written on its Civitai page or in its
LoRA Manager sidecar. Model Recommended Settings can wire them into a KSampler, but the workflow has to be built around
it. For any other workflow the values are looked up by hand and typed in.

## Node

`KikoModelHint`, display name "Kiko Model Hint", category `🫶 ComfyAssets/🌀 Samplers`. It has no inputs, no outputs and
no widget that is saved. The browser marks it as a virtual node, so it is left out of the queued prompt: a workflow runs
exactly as if it were not there. All its work happens when a button is clicked. Nothing is queued and no GPU is used.

## Behaviour

**Get settings** reads the open workflow and shows an entry per model:

- the suggested steps, CFG, sampler and scheduler, and where each came from. A value that was not found says
  "not found"; it is never filled with a guess or a default. A sampler that is not installed is named as such.
- the KSamplers the model feeds, with their current values.
- **Apply** and **Check Civitai again**.

When a loader of the entry has another model afterwards, or is gone, muted or bypassed, the entry says it is out of date
and both its buttons are off. Nothing is looked up until a click.

**Order:** override file (`user/kikotools/model_settings.json`), sidecar (LoRA Manager or Civitai Helper), cached Civitai
answer, Civitai online. Civitai is asked only when the earlier sources name none of the four values.
**Check Civitai again** always asks Civitai. Its answer then comes before the sidecar's; the override file stays first,
since it is the user's own word, and the sidecar still fills what Civitai does not name.

## Server

### Settings lookup (`tools/model_settings`)

`resolve()` is split: `find_values()` returns for every field the value, or None, and its origin; `resolve()` puts the
widget values on top as before. Model Recommended Settings and Model Folder Sampler keep their results and texts.

### Stores (`tools/model_settings/civitai_cache.py`, `model_hashes.py`)

Both live in the user folder and are written atomically (temporary file in the same folder, then `os.replace`).
Nothing is written next to a model or into LoRA Manager's files.

- `user/kikotools/civitai_cache/<sha256>.json`: the reduced answer, `{"version", "found": true, "civitai": {...}}`, or
  `{"version", "found": false, "checked": <time>}`, which counts for 24 hours. The answer keeps the description as plain
  text and, per example image, steps, cfgScale, sampler and scheduler, each checked for type, range and length. The same
  answer written twice leaves the file as it was.
- `user/kikotools/model_hashes.json`: real path -> size, `st_mtime_ns`, sha256, and whether we computed it. An entry
  counts only while size and time match exactly.

### Hash

1. An entry in `model_hashes.json` that matches the file.
2. The `sha256` of a LoRA Manager sidecar, if it is 64 hex digits and the sidecar still describes this file.
3. Computed from the file.

A sidecar's hash can be stale: the model was replaced and the sidecar was not updated, or a sidecar in the central
store belongs to another file of the same name. So it is only used when all of this holds: the sidecar is next to the
model or names its path, its `size` is the file's size (within 1 KiB, because Civitai gives sizes in KB), and the model
was not modified after the sidecar was written. Otherwise the hash is computed. One case stays: a file of the same size
and an older date, moved over the model. **Check Civitai again** covers it, since it never uses a sidecar's hash.

Hashes are computed in chunks by one background thread, one file at a time. The file is checked again at the end; if it
changed meanwhile, the result is dropped. The SHA-256 of an empty file is never looked up.

### Civitai client (`tools/model_hint/civitai_client.py`)

`GET https://civitai.com/api/v1/model-versions/by-hash/<sha256>`. The request carries the hash and nothing else about the
file. The server's Civitai token is added when there is one. It goes through `model_downloader/public_network`, used where
it is: public addresses only, and no token to another host on a redirect. 15 s per network step and 30 s in all, 4 MiB at
most, and the answer has to be a JSON object with the JSON content type.

Outcomes with their own message: not on Civitai (404), rate limited (429), unreachable or timed out (also 5xx), refused
(401, 403), bad answer. Only answers and 404 are cached.

### Route

`POST /kikotools/model_hint/lookup` with `{"model": "<name>", "recheck": false}`, checked by
`request_guard.read_json_post`. The name goes through `model_paths()`, and only model file extensions are accepted, so
no other file can be hashed. Anything else gets one 404 answer without a look at the disk. Work runs in a thread.

- `{"status": "hashing", "done": bytes, "total": bytes}`: the browser asks again shortly, with the same body.
- `{"status": "done", "settings": {field: {"value", "origin"}}, "message": "..."}`. When Civitai cannot be asked, the
  local values are still there next to the message.

Errors name the model as the request did, or by file name if it was a full path. No URL is taken from the request.

### Other nodes

Model Recommended Settings and Model Folder Sampler read the cached answer after the sidecar, through
`model_hashes.json`. They never go online and never compute a hash, so they only see models that Kiko Model Hint has
looked up. Their IS_CHANGED adds a digest of the cached answers that can be reached: all of them for Model Recommended
Settings, whose model name is linked, and those of the listed models for the sampler. "Not found" records and a new hash
without an answer do not change it.

## Browser

- `ui/model-hint-graph.js`: reads the graph. No DOM, no requests.
- `ui/model-hint.js`: entries, what Apply would write, texts. No DOM.
- `views/model-hint.js`: the panel. Text from the server is only set with `textContent`.
- `model_hint.js`: the extension: requests, session state, refresh.

### Finding models

The search starts at each active KSampler and KSamplerAdvanced and follows its MODEL input upstream, because an input has
one source: through every node with MODEL in and out, `*` pass-through nodes, reroutes, KJNodes Set/Get (own graph
first, then its parents) and subgraphs in both directions. A bypassed node passes the model on as ComfyUI does it; a
muted one ends the path. Loaders with no KSampler are listed too. Loaders: UNETLoader, CheckpointLoaderSimple,
CheckpointLoader, UnetLoaderGGUF, UnetLoaderGGUFAdvanced, LoaderGGUF, LoaderGGUFAdvanced, GGUFLoaderKJ. For
CheckpointFolderIterator the entry says that the model is picked on the server when the workflow runs and can't be read
here; the node does not display it today. A KSampler whose model comes from another kind of loader is named in a note.

Loaders of the same model share one entry. Muted and bypassed KSamplers are not targets.

### Apply

For each found value and each KSampler of the entry:

- widget not linked: set the value and run the widget's callback.
- linked, and the source (through reroutes, Set/Get and subgraph inputs) is a widget on a subgraph, or an active node
  without linked inputs that has one output and one value widget: write there.
- otherwise, or if the widget does not offer the value: leave it, and list "set by hand" with the node, field and value.

The entry warns before the click when a KSampler gets its model from two models, or when a widget that would be written
also sets a KSampler of another model. Values that were not found are left alone. All writes of one click are one undo
step. The graph is read again at the click, and an entry that went out of date writes nothing.

Results are kept in memory per workflow and node, so undo and switching workflows do not lose them; they are not saved
in the workflow.

## Decisions

- Polling the route instead of a push message for the hash progress: no state per client, and it works through proxies.
- A hash that was started is finished even if the page is closed, so the work is not lost.
- When one relative name exists in both `diffusion_models` and `checkpoints`, the first is used, as Model Recommended
  Settings does.
- Not done: writing overrides, samplers other than the two core ones, LoRA settings, looking up on load.

## Tests

Python: lookup, stores, hash, client, route, both other nodes; the network is faked at the opener or the socket. JS unit
tests for the graph and the entries; a browser fixture spec for the panel, and a real ComfyUI spec for both renderers,
subgraphs, undo and the queued prompt. Civitai is always faked.
