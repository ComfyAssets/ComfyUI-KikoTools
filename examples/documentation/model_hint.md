# Kiko Model Hint

## Overview
The **Kiko Model Hint** node tells you which steps, CFG, sampler and scheduler the models of a workflow were made for,
and writes them into the KSampler when you click **Apply**. Add it anywhere in any workflow; it needs no wires. It never
runs: ComfyUI queues the workflow as if the node were not there, and it uses no GPU.

![Kiko Model Hint](../../docs/screenshots/model-hint/dark.png)

## Node Properties
- **Category**: `ComfyAssets/🌀 Samplers`
- **Node Name**: `KikoModelHint`
- **Inputs and outputs**: none

## Buttons
| Button | What it does |
|--------|--------------|
| **Get settings** | Finds each model in the open workflow and shows its suggested settings, where each one came from, and what the KSamplers it feeds have now |
| **Apply** | Writes the values that were found into every KSampler this model feeds. One undo step takes it back |
| **Check Civitai again** | Asks Civitai, whatever is known already. For values the local info does not have, or when the model's page has changed |

Nothing is looked up until you click. A value that nobody names says "not found" and is left alone by Apply. When you
pick another model in the loader, the entry says it is out of date, and its buttons are off until you click
**Get settings** again.

## Where the settings come from
The first source that names a value wins:

1. Your overrides in `ComfyUI/user/kikotools/model_settings.json`, as for
   [Model Recommended Settings](../../README.md#-model-recommended-settings).
2. The Civitai info that LoRA Manager or Civitai Helper saved for the model (the "sidecar").
3. What Civitai answered before.
4. Civitai itself, only when 1 to 3 name none of the four values.

After **Check Civitai again**, Civitai's answer comes before the sidecar.

The values are read from the model's description and its example images, so they are a suggestion, not a rule. A sampler
or scheduler that is not installed is named but not written, unless `model_settings.json` has a substitute.

## What is sent to Civitai, and when
- **When:** only after a click on **Get settings** for a model without any local settings, or on **Check Civitai again**.
- **What:** the SHA-256 hash of the model file, which is how Civitai recognises a file. Never its name, its folder, your
  prompt or your workflow. If `CIVITAI_API_KEY` is set on the server, that token is sent as well, to Civitai only. As
  with every request, Civitai sees your internet address.
- The answer is kept in `ComfyUI/user/kikotools/civitai_cache`, so the same model is not asked about again. "Not on
  Civitai" is kept for a day.

To make the hash, the whole file is read once, with the progress in the node; a large model takes from seconds to a few
minutes, depending on the disk. The hash is kept in `ComfyUI/user/kikotools/model_hashes.json` until the file changes.
If LoRA Manager's sidecar already has the hash, it is used instead, as long as the model's size and date fit the
sidecar. **Check Civitai again** never relies on a sidecar's hash. Nothing is written next to your models.

## Which models and samplers are found
- **Loaders:** Load Diffusion Model, Load Checkpoint (both), the GGUF unet loaders of ComfyUI-GGUF, gguf and KJNodes.
- **Samplers:** KSampler and KSampler (Advanced).
- The model is followed through LoRA loaders and other nodes with a model input and output, reroutes, KJNodes Set/Get
  nodes, bypassed nodes and subgraphs. Muted and bypassed loaders and samplers are skipped.
- **Checkpoint Folder Iterator** picks its model on the server when the workflow runs, so the node can't show it. Use
  Model Recommended Settings there.

## When a KSampler input is connected
- To a Primitive or another node with a single value: Apply changes the value there.
- To anything else: Apply leaves it, and lists what to set by hand.

The entry warns you before you click when a KSampler gets its model from two loaders, or when a shared Primitive also
sets a KSampler of another model.

## Other nodes use the answers too
Model Recommended Settings and the Kiko Model Folder Sampler read the answers that this node has fetched, after the
sidecar. They never go online themselves. To prepare a model without a sidecar for a sweep, load it once in a workflow
and click **Get settings**.

## Messages
| Message | Meaning |
|---------|---------|
| Civitai does not know this model file. | The file is not on Civitai, or was changed (merged, converted, quantized) after the download |
| Civitai knows this model, but names no settings for it. | Neither the description nor the example images say any |
| Civitai is limiting requests. | Too many requests; try again in a few minutes |
| Civitai could not be reached. | No connection, a timeout, or Civitai is down |
| Civitai refused the request. | Check the server's `CIVITAI_API_KEY` |

## Good to know
- The results are kept while the page is open and are not saved in the workflow.
- In Nodes 2.0, older ComfyUI frontends (1.55.14, for example) show an empty panel after an undo, as they do for every
  node with a custom panel. The change is undone correctly; newer frontends show the panel again.

## Example workflow
[model_hint_example.json](../workflows/model_hint_example.json): a plain SDXL text-to-image workflow. Pick your
checkpoint, click **Get settings**, then **Apply**.
