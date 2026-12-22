# Kiko Model Folder Sampler

## Overview
The **Kiko Model Folder Sampler** renders every diffusion model of a folder in one run. It loads one model, samples up
to four prompts with it, decodes them, and unloads it before loading the next, so memory holds one model at a time.
Each prompt gets its own images and labels, ready for Kiko Likeness Score and a grid:

```
prompts → Kiko Model Folder Sampler → Kiko Likeness Score → Make Image Grid → Save Image   (once per prompt)
```

Built from Checkpoint Folder Iterator and Model Compare Sheet, the same sweep needs one queued run per model. Here one
click renders the whole folder, and because every tile exists in the same run, Kiko Likeness Score can outline the best
model of the sheet.

## Node Properties
- **Category**: `ComfyAssets/🧰 xyz-helpers`
- **Node Name**: `KikoModelFolderSampler`
- **Function**: `sample`

## Inputs

### Required
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `vae` | VAE | | Decodes every image |
| `positive_1` | CONDITIONING | | The first prompt: gives `images_1` and `labels_1` |
| `negative` | CONDITIONING | | The negative prompt, shared by all four prompts |
| `latent` | LATENT | | The starting latent, batch size 1 |
| `seed` | INT | 0 | The same for every image |
| `folder` | STRING | "" | A folder below `models/diffusion_models`, or the full path of a folder in `ComfyUI/user/kikotools/allowed_folders.txt`. Subfolders are included |
| `weight_dtype` | COMBO | default | As in Load Diffusion Model, for every model |
| `lora_name` | COMBO | None | A LoRA put on every model, model strength only, as LoraLoaderModelOnly does it |
| `lora_strength` | FLOAT | 1.0 | Its strength; 0 leaves it off |
| `steps`, `cfg`, `sampler_name`, `scheduler` | as KSampler | 20, 8.0 | The fallbacks: used for a model without recommended settings, and for every model with `use_model_settings` off |
| `denoise` | FLOAT | 1.0 | As in KSampler |
| `use_model_settings` | BOOLEAN | true | Each model's recommended steps, CFG, sampler and scheduler, found as Model Recommended Settings finds them |

### Optional
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `positive_2`, `positive_3`, `positive_4` | CONDITIONING | | More prompts. Each model is loaded once for all of them |
| `include_pattern` | STRING | "" | Regex the file name must match (empty: all) |
| `exclude_pattern` | STRING | "" | Regex of file names to skip, e.g. `test\|old` |
| `slg_single_layers` | STRING | "" | Single-block layers for skip-layer guidance, e.g. `22` |
| `slg_double_layers` | STRING | "" | Double-block layers for skip-layer guidance, e.g. `7, 8, 9` |
| `slg_start`, `slg_end` | FLOAT | 0.0, 1.0 | Where skip-layer guidance starts and ends, 0 to 1 |
| `label_prefix` | STRING | "" | Text in front of every label |

The patterns see the file name with its subfolder, relative to the diffusion_models folder, as in Checkpoint Folder
Iterator. Unlike there, a pattern that is not a valid regex is an error that names the field, raised before any model
is loaded, so a typo cannot start a sweep of the whole folder.

## Outputs
| Name | Type | Description |
|------|------|-------------|
| `images_1` … `images_4` | IMAGE | One image per model for that prompt, in natural file order (2 before 10) |
| `labels_1` … `labels_4` | STRING | One label per line for those images. Connect it to Kiko Likeness Score's `labels` |
| `count` | INT | The number of models |
| `settings` | STRING | For each model the settings it got and where each came from, then the files that were skipped |

**An unconnected prompt.** When `positive_2` is not connected, `images_2` and `labels_2` have nothing to give. A node
that uses one of them does not run: ComfyUI shows "positive_2 is not connected; connect it to use images_2" for it, and
the nodes after it do not run either. Branches that use only connected prompts still finish, so a Save Image on
`images_1` saves its sheet. Connect the prompt or remove the nodes behind it.

## Which models are rendered
1. Every `.safetensors` file in the folder and its subfolders, in natural order.
2. The include and exclude patterns.
3. Other model files (`.gguf`, `.ckpt`, `.pt`, `.pth`, `.sft`) are not loaded. Those that pass the patterns are listed
   at the end of the `settings` report.

An empty result is an error that says so.

## Settings per model
With `use_model_settings` on, each model gets the steps, CFG, sampler and scheduler that Model Recommended Settings
would give it: the overrides in `ComfyUI/user/kikotools/model_settings.json` first, then the Civitai info that LoRA
Manager or Civitai Helper saved next to the model, then what [Kiko Model Hint](model_hint.md) has looked up. Whatever is not found, or names a sampler or scheduler that is not
installed, comes from the widgets. With it off, every model gets the widget values.

The `settings` report has one block per model, the same text as Model Recommended Settings' `info`.

## Labels
One line per model, the same for every prompt:

```
<label_prefix><file name without extension> (<steps> steps, cfg <cfg>, <sampler>/<scheduler>)
```

For example `Moss_Finetune_B (12 steps, cfg 1, er_sde/bong_tangent)`. The CFG is written without trailing zeros.

## How each model is rendered
1. A cancel in the queue stops the run here, before the next model.
2. The model is loaded as Load Diffusion Model loads it, with `weight_dtype`.
3. The LoRA goes on it, model strength only, when `lora_name` is not "None" and the strength is not 0.
4. Skip-layer guidance is added when either layer field is set, by the core SkipLayerGuidanceDiTSimple node's own code.
5. Every connected prompt is sampled by the same code as the core KSampler and decoded by the core VAE Decode.
6. ComfyUI releases the sampling state it kept for each image, unloads this model and its LoRA and skip-layer clones
   from every device, and the node drops them before the next model. The node unloads nothing else, so other loaded
   models such as the VAE can stay loaded, though ComfyUI may still evict them itself when memory runs short during
   sampling. Older ComfyUI, without `unload_model_and_clones`, can't unload one model alone, so there the node
   unloads every loaded model after each one.

- A model that fails to load or sample stops the run with an error naming the file. An out-of-memory error stays one,
  with the file name added, so ComfyUI handles it as its own: it reports it and unloads every model.
- Each image must be one image of the same size as the others; a video latent, for example, is refused.
- The node runs again when an input changes, when a model or skipped file in the folder is added, removed or changed,
  when the LoRA file changes (with `lora_name` connected to another node, when any LoRA file changes), or when
  `model_settings.json` or a looked-up answer for one of the models changes. An edit to a sidecar alone is not noticed until something else changes. With `folder`
  connected to another node it runs every time.

## Example workflows
Both examples render four prompts. Each prompt's images and labels go to their own **Kiko Likeness Score**, with the
training photo from **Load Image** (`training_photo.png` in ComfyUI's input folder) as the reference, `best_from` 0 and
`show_labels` on; then **Make Image Grid** and **Save Image**. **Save Text** keeps the settings report.

Set `folder` to your own folder, pick your LoRA in `lora_name` (the examples say `my-character.safetensors`), and pick
your text encoder and VAE in the loaders.

| Example | Models | Fallbacks |
|---------|--------|-----------|
| [model_folder_sampler_krea2_example.json](../workflows/model_folder_sampler_krea2_example.json) | `Krea2` folder, Qwen3-VL 4B text encoder, Qwen Image VAE | 8 steps, cfg 1, euler/simple |
| [model_folder_sampler_moss_example.json](../workflows/model_folder_sampler_moss_example.json) | `Moss` folder with skip-layer guidance on layer 22 for the first half, Qwen3.5 9B text encoder, small Flux 2 VAE | 25 steps, cfg 2.5, er_sde/simple |

## Not covered
- Model patches other than the LoRA and skip-layer guidance (a model sampling shift, for example).
- More than four prompts: use a second node.
- GGUF and other non-safetensors models.
