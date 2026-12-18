# Kiko LoRA Folder Sampler: design

Status: approved for implementation, 2026-12-17.

## Problem

An epoch compare renders every checkpoint of a LoRA training run on a few prompts with the same seed, then scores the
tiles with KikoLikenessScore and builds one sheet per prompt. Built from core nodes, that takes one LoRA loader per
epoch and one KSampler, VAEDecode and label per tile, joined by Set/Get nodes. For a run of 64 epochs that is several
thousand nodes, most of them wiring, and the workflow is slow to open. Only the LoRA changes between tiles; everything
else is shared.

## Proposal

One node that takes a LoRA folder and the shared sampling inputs, loops over the LoRAs inside the node, and returns the
whole batch of images with their labels. A four-sheet compare then needs four of these nodes plus the existing
scorer, grid and save nodes: about 50 nodes, whatever the number of epochs.

### Node: `KikoLoraFolderSampler` (display name "Kiko LoRA Folder Sampler")

V1 node, category "🫶 ComfyAssets/🧰 xyz-helpers" (as LoRA Folder Batch), function `sample`. Every input has a tooltip.

Required inputs, in this order:

| Name | Type | Notes |
|---|---|---|
| model | MODEL | base model; each LoRA is applied to a clone, the input is never changed |
| vae | VAE | decodes each result |
| positive, negative | CONDITIONING | shared by every tile |
| latent | LATENT | shared; batch size 1 |
| seed, steps, cfg, sampler_name, scheduler, denoise | as KSampler | the same for every tile |
| folder | STRING | relative to the loras roots, or the full path of an allowed folder; resolved with the shared helpers in `kikotools/base/model_folders.py` |
| strength | FLOAT | model strength, default 1.0 |
| every | INT | render the Nth, 2Nth, ... file, default 1; the last file is always included |
| include_base | BOOLEAN | default true: first tile is the model with no LoRA, labelled "no LoRA" |
| label_prefix | STRING | default "epoch"; see labels below |

Optional inputs: `include_pattern`, `exclude_pattern` (STRING), the same regex filter as LoRA Folder Batch, applied to
the file names relative to their loras root.

Outputs:

| Name | Type | Notes |
|---|---|---|
| images | IMAGE | one image per tile, in order: no LoRA (if on), then the LoRAs in natural sort order |
| labels | STRING | one label per line, same order; feeds KikoLikenessScore `labels` |
| count | INT | number of tiles |

Labels: the trailing number of the file stem with the prefix, so "my-character-000012" gives "epoch 12" (or "step 12"
with `label_prefix` "step", for trainers that number files by step). A file without a trailing number is labelled
with its stem.

Behaviour:

- Order of selection: list the folder in natural order, apply the patterns, skip copies, then keep every Nth plus the
  last.
- Skip a file that is byte-identical to another in the list (trainers often save the final LoRA as a copy of the last
  epoch). Compare the size first, then a hash of the first MiB, and hash the whole file only when both match. Of a
  set of copies the first file with a trailing number is kept, else the first.
- A folder outside the loras roots and the allowed folders fails with the same message as LoRA Folder Batch, without
  touching the disk. An empty selection fails with an error that says so.
- Model-only LoRA, like LoraLoaderModelOnly: each file is read with `comfy.utils.load_torch_file` and applied with
  `comfy.sd.load_lora_for_models(model, None, lora, strength, 0)`, which clones the model. Sampling uses the core
  `nodes.common_ksampler`, then the VAE decodes. The clone and the state dict are dropped after each tile.
- The tiles are expected to share one size (one latent); images of different sizes fail with an error that says so.
- Progress per tile; `comfy.model_management.throw_exception_if_processing_interrupted()` between tiles, so a cancel
  stops the run.
- `IS_CHANGED` hashes the folder listing (names and modification times, after the patterns), so new epochs in the
  folder rerun the node. No caching of models or images across runs.

### Tile 0, the training photo

A sheet can start with a real training image. The node does not take it; the workflow puts it in front with the core
image batch node, and a one-line string join puts "training photo" in front of the labels. KikoLikenessScore with
`best_from` 1 (or 2 when `include_base` is on, so neither the photo nor the bare model can win) then marks the best
epoch.

## The compare workflow after this node

Per sheet: prompt text → CLIPTextEncode → Kiko LoRA Folder Sampler → image batch (training photo first) →
KikoLikenessScore → grid → SaveImage, plus a text output for the report. Shared: model, CLIP, VAE, latent, seed and
the folder path as one input, so testing a new run means changing one field.

Two examples ship in `examples/workflows/`: `lora_folder_sampler_krea2_example.json` and
`lora_folder_sampler_moss_example.json`.

## Tests

- Unit: folder resolution, patterns, every-Nth plus last, duplicate final skipped, labels
  ("my-character-000012" → "epoch 12", prefix, no number), include_base order, the folder confinement test.
- Sampling with mocked comfy modules: base tile first, the input model unchanged, batch size equals `count`, labels
  have `count` lines, a cancel between tiles stops the run, different sizes fail clearly.
- Parity, local only: on one prompt and three epochs, the node's images equal a per-tile KSampler workflow's images at
  the same seed.

## Out of scope

- CLIP strength and text-encoder LoRAs.
- Several prompts inside one node.
- Saving tiles to disk; the existing save nodes do that.
