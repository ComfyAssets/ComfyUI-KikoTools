# Kiko Save Latent To Folder and Kiko Load Latest Latent

Two nodes that save a latent to disk and load the newest one back. They replace the CRT nodes `SaveLatentWithPath` and `LoadLastLatent`.

**Category:** 🫶 ComfyAssets/📦 Latents

## Kiko Save Latent To Folder

Writes the latent to a `.safetensors` file and passes the latent on unchanged. It is not an output node: it runs only when something downstream uses its output, like the CRT node. Connect its `latent` output to a node that runs (a lazy switch branch is enough), or the save is skipped. This keeps a run that only loads the saved latent from re-running everything upstream of the save.

| Input | Type | Default | Notes |
|-------|------|---------|-------|
| `latent` | LATENT | | The latent to save |
| `folder` | STRING | empty | Folder to save into. Must not be empty |
| `filename` | STRING | `latent` | Plain name, no path parts. Surrounding spaces are trimmed. If empty, a random name is used |
| `suffix` | STRING | empty | Plain name, no path parts. Surrounding spaces are trimmed. Added after the filename |

The file is `<filename><suffix>.safetensors`. The folder is created if it does not exist. The file is written straight to disk inside a new, private temporary folder (`.kiko-…`) in the target folder, then moved into place, so a half-written file is never picked up by the loader and a link planted beforehand is never written through. The saved file gets the usual permissions for new files (your umask), also when it replaces an older one.

The latent is stored in the file under the key `latent`. This is the key CRT files use too. A `noise_mask` and a `batch_index` are also saved when the latent has them.

## Kiko Load Latest Latent

Loads one latent file from a folder and outputs it.

| Input | Type | Default | Notes |
|-------|------|---------|-------|
| `folder` | STRING | empty | Folder to read from. Must not be empty |
| `sort_by` | `date` or `name` | `date` | `date` uses the file's modified time. `name` uses natural order, so `scene2` comes before `scene10` |
| `oldest_first` | BOOLEAN | off | Off picks the newest file (`date`) or the first name (`name`). On picks the oldest file or the last name. For `name`, on reverses the order |

Only regular `*.safetensors` files directly in the folder count. Sub folders, `.json` files, temporary files and links to files (even inside the folder) are ignored.

The node raises an error when the folder does not exist, or when it holds no `.safetensors` files. It also raises when the file cannot be read (the error names the file) or has no `latent` tensor. Plan for this on the first run of a workflow that loads before it saves.

The node runs again when the chosen file changes.

## The folder rule

Both nodes use the same rule for `folder`:

- A relative path is read from ComfyUI's output folder. `latents/run1` means `output/latents/run1`.
- An absolute path works only if it is inside the output folder.
- A path outside the output folder raises an error. So does a link inside the output folder that points outside it.
- If the output folder is itself a link, paths inside it still work.

`filename` and `suffix` must be plain names. A `/`, a `\`, `..` or an absolute path in either one raises an error.

## Files from CRT nodes

Files saved by the CRT `SaveLatentWithPath` node load unchanged. The latent is stored under the same key, `latent`, so the file layout is the same.

## Moving from the CRT nodes

| CRT input | Kiko input |
|-----------|------------|
| `folder_path` and `subfolder_name` (Save, Load) | One `folder`. Join the two with `/` |
| `invert_order` (Load) | `oldest_first` |
| `alphabetical` (Load) | `sort_by` set to `name` |

## Example

1. Connect a sampler's latent to Kiko Save Latent To Folder. Set `folder` to `latents/story`, `filename` to `scene` and `suffix` to `_01`.
2. Connect the save node's `latent` output to something that runs, such as a VAE Decode that feeds Save Image. This writes `output/latents/story/scene_01.safetensors`. Without that connection nothing is saved. If the output goes into a lazy switch, the save runs only when the switch selects that branch.
3. In a later run, set Kiko Load Latest Latent `folder` to `latents/story`. It outputs the newest file in that folder.
