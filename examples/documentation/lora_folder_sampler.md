# Kiko LoRA Folder Sampler

## Overview
The **Kiko LoRA Folder Sampler** renders every LoRA of a folder in one node. Each tile gets the same prompt, seed and
sampler settings; only the LoRA changes. The node returns all images as one batch with a label for each, so a whole
epoch compare fits in a few nodes:

```
prompt → Kiko LoRA Folder Sampler → Batch Images (training photo first) → Kiko Likeness Score → Make Image Grid → Save Image
```

Built from core nodes, the same compare needs a LoRA loader, a KSampler, a VAE Decode and a label node for every epoch.

## Node Properties
- **Category**: `ComfyAssets/🧰 xyz-helpers`
- **Node Name**: `KikoLoraFolderSampler`
- **Function**: `sample`

## Inputs

### Required
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `model` | MODEL | | The base model. Each LoRA goes on a copy; the model you connect is never changed |
| `vae` | VAE | | Decodes every tile |
| `positive`, `negative` | CONDITIONING | | The prompt, the same for every tile |
| `latent` | LATENT | | The starting latent, batch size 1 |
| `seed`, `steps`, `cfg`, `sampler_name`, `scheduler`, `denoise` | as KSampler | | The same for every tile |
| `folder` | STRING | "" | A folder below `models/loras`, or the full path of a folder in `ComfyUI/user/kikotools/allowed_folders.txt` |
| `strength` | FLOAT | 1.0 | Model strength of every LoRA. The text encoder is not changed, as with LoraLoaderModelOnly |
| `every` | INT | 1 | Render the Nth, 2Nth, ... LoRA. The last one is always rendered |
| `include_base` | BOOLEAN | true | Start with a tile of the model without a LoRA, labelled "no LoRA" |
| `label_prefix` | STRING | "epoch" | The word in front of the number in each label |

### Optional
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `include_pattern` | STRING | "" | Regex the file name must match (empty: all) |
| `exclude_pattern` | STRING | "" | Regex of file names to skip, e.g. `test\|backup` |

The patterns see the file name with its subfolder, relative to the loras folder, as in LoRA Folder Batch.

## Outputs
| Name | Type | Description |
|------|------|-------------|
| `images` | IMAGE | One image per tile: "no LoRA" first when `include_base` is on, then the LoRAs in natural order (2 before 10) |
| `labels` | STRING | One label per line, in the same order. Connect it to Kiko Likeness Score's `labels` |
| `count` | INT | The number of tiles |

## Which LoRAs are rendered
1. Every `.safetensors` file in the folder and its subfolders, in natural order.
2. The include and exclude patterns.
3. Copies: a file that is byte-for-byte the same as another one is rendered once. Trainers often save the final LoRA as
   a copy of the last epoch. Of the copies, the first one with a number at the end of its name is kept. Files of
   different sizes are never read for this; files of the same size are compared by their first MiB first.
4. `every`: with 10 files and `every` 4, the 4th, the 8th and the 10th are rendered.

An empty result is an error that says so.

## Labels
The label is `label_prefix`, a space and the number at the end of the file name, without leading zeros:

| File | `label_prefix` | Label |
|------|----------------|-------|
| `my-character-000012.safetensors` | epoch | epoch 12 |
| `my-character_step1500.safetensors` | step | step 1500 |
| `my-character-000012.safetensors` | (empty) | 12 |
| `my-character.safetensors` | epoch | my-character |

## How each tile is made
Each LoRA is loaded as LoraLoaderModelOnly loads it and put on a copy of the model. The tile is sampled by the same code
as the core KSampler and decoded by the core VAE Decode, so it matches a KSampler workflow with the same settings. The
copy and the LoRA weights are dropped before the next tile.

- The progress bar shows the steps of the current tile; the console names each tile as it starts.
- Cancelling the queue stops the run before the next tile.
- The node runs again when an input changes or when the files in the folder change (a new epoch, for example).
- A latent with a batch size above 1 is refused: the node makes one image per LoRA.

## A compare sheet with a training photo
Both example workflows put a real training photo in front of the tiles:

1. **Load Image** loads `training_photo.png` from ComfyUI's input folder. Put your own photo there under that name, or
   pick another one.
2. **Upscale Image** brings the photo to the tile size (1024 x 1024, center crop). **Batch Images** resizes every image
   to the size of its first one, so without this step the tiles would be resized to the photo instead.
3. **Concatenate Text** puts "training photo" in front of the labels, with a new line between.
4. **Kiko Likeness Score** scores every tile against the photo, with `best_from` 2 so that neither the photo itself nor
   the model without a LoRA can be the best, and `show_labels` on so each tile shows its label between the image and its scores.
5. **Make Image Grid** lays the scored tiles out four to a row. Its cells are 512 x 573, half the size of a scored
   1024 x 1024 tile with its label band and score strip, so nothing is stretched.
6. **Save Image** saves the sheet and **Save Text** the likeness report.

Set `folder` to your own run (the examples say `my-character`) and pick your model files in the loaders.

| Example | Model | Sampling |
|---------|-------|----------|
| [lora_folder_sampler_krea2_example.json](../workflows/lora_folder_sampler_krea2_example.json) | Krea 2 turbo, Qwen3-VL 4B text encoder, Qwen Image VAE | 8 steps, euler, simple, cfg 1 |
| [lora_folder_sampler_moss_example.json](../workflows/lora_folder_sampler_moss_example.json) | MOSS Image base with Skip Layer Guidance, Qwen3.5 9B text encoder, small Flux 2 VAE | 25 steps, er_sde, simple, cfg 2.5 |

## Not covered
- CLIP strength and LoRAs for the text encoder.
- Several prompts in one node: use one node per prompt.
- Saving the tiles: use a save node.
