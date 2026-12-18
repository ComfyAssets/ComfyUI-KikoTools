# Kiko Model Folder Sampler: design

Status: approved 2026-12-18, with the changes under "Decisions".

## Problem

To test a finished LoRA across every finetune of its base model, we sweep a folder of diffusion models. Today that takes
Checkpoint Folder Iterator plus Model Compare Sheet: one model per queued run, with the Run button's batch count set to
the number of models. One click per sweep is the goal.

ComfyUI's list outputs can't do this. The loader runs once per list item and every MODEL stays cached at the same time,
so 13 Krea 2 finetunes at 10 to 13 GB each won't fit. The loop has to live inside one node that loads, samples and
releases one model at a time, the way KikoLoraFolderSampler does for LoRAs.

Because every tile exists in one run, the sheet gets KikoLikenessScore's gold outline across models, which the
one-model-per-queue sweep can't have.

## Node

`KikoModelFolderSampler`, display name "Kiko Model Folder Sampler", category next to KikoLoraFolderSampler.

### Inputs

Required:

| Input | Type | Notes |
|---|---|---|
| vae | VAE | |
| positive | CONDITIONING | one prompt per node; see "Several prompts" |
| negative | CONDITIONING | |
| latent | LATENT | batch 1, an error above 1 (as in KikoLoraFolderSampler) |
| seed | INT | |
| folder | STRING | relative to models/diffusion_models, or an allowed folder; same checks as Checkpoint Folder Iterator (base/model_folders.py), subfolders included, .safetensors only |
| weight_dtype | COMBO | as UNETLoader |
| lora_name | COMBO (loras, plus "None") | applied model-only to every model |
| lora_strength | FLOAT 1.0 | |
| steps, cfg, sampler_name, scheduler | as KSampler | fallbacks when a model has no recommended settings |
| use_model_settings | BOOLEAN true | per-model steps, CFG, sampler and scheduler from the same lookup as KikoModelSettings (LoRA Manager sidecars and user/kikotools/model_settings.json); off gives every model the fallbacks |

Optional:

| Input | Type | Notes |
|---|---|---|
| include_pattern, exclude_pattern | STRING | regex, as the iterator |
| skip_layer_guidance | STRING "" | for example `single:22@0-0.5`; applies SkipLayerGuidanceDiTSimple's patch to each loaded model. Empty means off. MOSS compares use layer 22 for the first half |
| label_prefix | STRING "" | |

### Outputs

`images` (IMAGE batch, one per model in folder order), `labels` (STRING, one line per image: the file name, plus the
settings used, for example `Moss_Finetune_B (12 steps, cfg 1, er_sde/bong_tangent)`), `count` (INT), `settings`
(STRING report: what each model got and where each value came from, like KikoModelSettings' info).

### Behavior

- For each model: load it with ComfyUI's own UNET loading, patch the LoRA through the model patcher, add the
  skip-layer patch if set, resolve the settings, sample with common_ksampler, VAE-decode, then drop every reference to
  the model and let model_management unload it before the next one. Peak memory must stay at one model.
- Check for cancel before each model.
- A model that fails to load or sample stops the run with an error naming the file; don't skip it silently.
- Cache on the folder listing (names, sizes, mtimes) plus the other inputs, as KikoLoraFolderSampler does with a typed
  folder.

### Several prompts

The compares use four prompts. Four nodes would load every model four times, which is far too slow for 13 models. Pick
one of these and say which in the plan:

1. `positive` takes up to N conditionings through io.Autogrow (positive_1..N); the outputs gain one images and one labels
   output per prompt, or one batch ordered model-major with labels saying which prompt. A model is loaded once and
   renders all of them.
2. Keep one prompt per node, and cache each loaded model on disk-free terms between nodes in the same run. This is
   probably against ComfyUI's rule on persistent caches; listed only to rule it out.

We prefer option 1 with a separate images and labels output per prompt, so each prompt's sheet wires like today's.

## Example workflows

Two examples, like the LoRA sampler's: a Krea 2 one (folder Krea2, Turbo fallbacks: 8 steps, CFG 1, euler/simple) and a
MOSS one (folder Moss, fallbacks 25 steps, CFG 2.5, er_sde/simple, skip layer 22 for the first half). Each prompt feeds
KikoLikenessScore with show_labels on and best_from 0, then a grid and a save. No personal paths or run names in the
public repo.

## Consumer

The two model sweeps built on Checkpoint Folder Iterator will be rebuilt on this node, and each model's tile compared with
the iterator version's for the same model and settings.

## Reference data

What the settings lookup returns today for the two folders (checked through KikoModelSettings, no rendering): Krea 2,
13 models, 5 with recommended settings (4 to 12 steps), the rest falling back; MOSS, 11 models, all with settings (7 to 50
steps, CFG 1 to 4, er_sde, euler, dpmpp_2s_ancestral; schedulers simple, beta, bong_tangent). GGUF models are skipped.

## Decisions

Changes to the proposal above; where they differ, these apply.

- **Several prompts: option 1, fixed at four.** `positive_1` is required, `positive_2` to `positive_4` are optional,
  and all share one `negative`. Outputs: `images_1`..`images_4`, `labels_1`..`labels_4`, `count`, `settings`. The repo
  uses the classic node API and io.Autogrow can't add outputs, so a fixed maximum gives the same wiring. An unconnected
  prompt's `images_N` and `labels_N` are ComfyUI's ExecutionBlocker, so a node that uses one fails with
  "positive_N is not connected; connect it to use images_N".
- **Skip-layer guidance as widgets**, not a `single:22@0-0.5` string: `slg_single_layers` (empty with
  `slg_double_layers` empty means off), `slg_double_layers`, `slg_start`, `slg_end`. The patch is core
  SkipLayerGuidanceDiTSimple's own code, called, not copied.
- **One settings lookup.** KikoModelSettings' lookup (override file, sidecar, resolve) moves into a shared function
  that both nodes call.
- **Loading** uses `comfy.sd.load_diffusion_model` with UNETLoader's weight_dtype options, so allowed folders outside
  diffusion_models work. Only `.safetensors` files; the settings report lists skipped files.
- **Caching** stamps the folder listing with sizes and `st_mtime_ns`, the LoRA file and the override file. Edits to a
  sidecar alone are not noticed until another input changes.
