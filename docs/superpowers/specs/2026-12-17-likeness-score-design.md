# Kiko Likeness Score: design

Requested on 2026-12-17.

Amended the same day to fit this repo and to match what Fizgig actually runs, and again after 1.12.0 to add the `face` option, the outline around the best image and `best_from`.

## Problem

The best epoch of a character LoRA is picked from labeled contact sheets that ComfyUI renders. Fizgig, a LoRA trainer, gives every training sample a likeness score: how close the face is to the person's training photos. The sheets have no such number, so the pick is made by eye alone. The same score should be available inside ComfyUI workflows.

## What Fizgig does

Fizgig is Apache-2.0. This describes its `src/fizgig` folder at commit 56dfb585.

- `web/gallery_likeness.py`. The reference set is three photos of the person from the training folder. A sample's score is the mean cosine similarity of its face to those three photos. The training photos are also scored against the same three, which gives the "real photo" level.
- `face_utils.py`.
  - `_AdaFace` (line 882) embeds the largest face. The face comes from InsightFace buffalo_l's detector `det_10g.onnx` and is aligned with `face_align.norm_crop(img, kps, 112)` to the 5-point ArcFace template.
  - `IDENTITY_THRESHOLDS["adaface"]` (line 847) holds the verdict cut-offs: match 0.42, borderline 0.36, floor 0.30.
  - `INSIGHTFACE_FILES` and `ADAFACE_FILE` (line 80) give the pinned repos, revisions and SHA-256 of the model files.
  - `InsightFaceBackend.raw_faces` retries detection on a padded image when no face is found: `cv2.copyMakeBorder` with `BORDER_REPLICATE`, 25% of height and width on each side, then 50%. The landmarks stay in the padded image's space, and the crop is taken from the padded image.
  - The detector is InsightFace 2.1's `RetinaFace` with the `FaceAnalysis` defaults: two input sizes, 128x128 and 640x640, a detection threshold of 0.5 and NMS at 0.4 over the candidates of both sizes together.
- `face_vit.py` (92 lines) is the AdaFace ViT-Base network, rebuilt for inference: the CVLface architecture, which is MIT. Its input is a 112x112 RGB face scaled to (x - 0.5) / 0.5, and its output is a 512-d embedding. `embed` runs the face and its mirror image, sums the two outputs and L2-normalizes the sum.

- `web/gallery_style.py`, the Style score: how close a picture is to the training set's look as a whole (texture, palette, line, medium), not who is in it.
  - A picture's vector is the mean and the standard deviation of DINOv2-base's patch tokens (without the class token), joined and L2-normalized. The input is the picture resized to 256 on its shorter side (PIL bicubic), center-cropped to 224 and normalized with the ImageNet mean and standard deviation.
  - The raw score is the mean cosine similarity to the 8 closest training pictures. The shown score is `(raw - 0.75) / (0.95 - 0.75)`, clamped to 0-1.
  - Badge colors: green from 0.70, yellow from 0.40, red below.
- The gallery shows both scores as whole percentages: the score times 100, rounded half up. A likeness of 0.762 reads 76%.

## The node

A V1 node named `KikoLikenessScore`, like every other node in this pack, in the pack's existing image category.

**Inputs**
- `reference`, IMAGE: one or more training photos of the person.
- `images`, IMAGE: the batch to score.
- `labels`, optional STRING: one label per image, newline separated. The report uses them; without them the report uses "image N".
- `annotate`, BOOLEAN, default true: print the score on each output image.

- `style_reference`, optional IMAGE: the pictures whose look the images are compared with, normally the training set. The Local Image Loader's `refs_preview` output gives up to 256 picked images as one batch. Without this input there is no style score and DINOv2 is neither downloaded nor loaded.
- `face`, optional dropdown, "largest" (default) or "best match": which face of an image is scored. A call without it means "largest", and an unknown value is an error.
- `best_from`, optional INT, default 0, minimum 0: the first image that can be the best one. A value at or past the batch size, or below 0, is an error that names the value and the number of images, before any model is fetched.

`face` and then `best_from` come last, in the order they were added, so the widget values in saved workflows keep their places.

**Outputs**
- `images`, IMAGE: the input batch. When `annotate` is on, each image gets a strip added below it with its score, so the output is taller than the input, and the best image gets a gold outline. The strip hides no pixels; the outline covers a thin edge of one image. The strip says "likeness 76%", colored green for match (0.42 or more), yellow for borderline (0.36 or more) and red below that. With a style score the strip has two halves, likeness on the left and "style 97%" on the right, each in its own color. An image with no face says "no face".
- `scores`, FLOAT, as a list: one per image. An image with no face gets -1.
- `report`, STRING: the images ranked by score, with the reference count and the thresholds, ready for a text-save node.
- `best_index`, INT: the index of the highest likeness score, or -1 when no image that counts for `best_from` has a face. It counts from 0 over all images.
- `style_scores`, FLOAT, as a list: one per image, 0-1, or -1 for every image when `style_reference` is not connected. It is the last output, so the others keep their positions.

**Behavior**
- Each reference photo is embedded once per run.
- A reference without a detectable face fails with an error that names its index. The score is meaningless without it.
- The score is the mean cosine similarity of the L2-normalized embeddings, using the largest face in each image. That is Fizgig's method, and what `face` = "largest" does.
- With `face` = "best match", every face the detector keeps is embedded and scored against the references, and the image gets the highest of those scores. When only the padded retry finds faces, all faces found in that padded image count. References always use their largest face.
  - Why: in a picture with several people the largest face can be someone else's, and then the score is theirs. Contact sheets with a second person in the prompt read low although the subject looked right.
  - The score is never below the "largest" one, because the largest face is one of the candidates. It can flatter an image where a stranger happens to look more like the person, and it is not Fizgig's number, so the two must not be compared. The report names the choice when it is "best match". The strip, the outputs, the thresholds and the style score do not change.
  - The network is loaded once per run, the faces are embedded one at a time, and the run can be cancelled between faces.
- The best image is the one with the highest likeness, the first of equals. The style does not count.
  - Images before `best_from` are scored, ranked and annotated, but cannot be the best. Why: a sheet often starts with a real photo for comparison, and that photo nearly always scores highest.
  - The report marks the best image and the ones left out, and says from which image the best was chosen. The ranking and the numbers do not depend on `best_from`.
- The outline is drawn only with `annotate` on and only when there is a best image.
  - It goes around the whole tile, strip included, and stays inside it, so tile sizes do not change and sheets still line up.
  - The gold is 2% of the image's shorter side wide, at least 2 pixels: 20 on a 1024 pixel image, about 15 once the sheet is scaled to 728. It is more orange than the yellow of a borderline strip. A dark line on its inner edge, 0.2% and at least 1 pixel, separates it from bright or golden pictures and from that strip.
  - On an image a few pixels wide it gets thinner, the dark line first, so that it never meets itself.
  - The text on that tile's strip moves up by half the outline's width. Without that the outline cuts off the "y" of "style". The strip is 7.5% of the shorter side high, so the text has the same size on every tile.
  - The outline is opaque. Every other pixel keeps its alpha, the other images do not change, and the input tensor is never written to.
- The outputs keep the scale of Fizgig's files: `scores` are cosine similarities, at most 1 and slightly below 0 for some strangers, and `style_scores` are 0-1. Only the strip and the report use percentages.
- The shown likeness is rounded to four decimals before it becomes a percentage, because Fizgig saves four and its gallery rounds what was saved. The `scores` output, the verdict and the ranking use the exact value.
- A picture with transparency is laid on white before either score, as in Fizgig, so colors hidden under transparent pixels do not count. The annotated output keeps its own alpha.
- The report ranks by likeness and shows both percentages, and says how many style pictures were used. In a test on one training set, 3 to 8 style pictures read about 19 points lower than the full set and ranked the images differently; 32 read about 3 points lower. With fewer than 32 the report says that the style score reads low.
- A `reference` or `style_reference` batch of 1x1 pixels is the Local Image Loader's output when nothing is picked. It is an error that says to pick images.
- A label count that differs from the batch size is an error that names both counts.
- The detector runs on onnxruntime's CPU provider, as in Fizgig, because ComfyUI cannot manage onnxruntime's VRAM.
- AdaFace runs in float32 on the ComfyUI device, loaded through `comfy.model_management`, and leaves nothing on the GPU after the call, including when the call fails.

## Models

Store the models in a `models/face_identity/` folder registered through `folder_paths`:

| File | Source | SHA-256 |
|---|---|---|
| `det_10g.onnx` | `public-data/insightface`, revision 33c1063c49c785b7652d3fd529f86fa4f149392b, `models/buffalo_l/det_10g.onnx` | 5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91 |
| `adaface_vit_base_webface4m.safetensors` | `minchul/cvlface_adaface_vit_base_webface4m`, revision c6fed2ff09ac0a29cccc72c09127ad7b4bd3fa9e, `model.safetensors` | 5fafd6b7d599a3ede5fac5bd1d01ad05e9e93e89b39b7687d4a3bc93ff2aebc0 |
| `dinov2_base.safetensors` | `facebook/dinov2-base`, revision f9e44c814b77203eaa57a6bdbbd535f21ede1415, `model.safetensors` | d73036b56966966d07975d696bde331762f37297e2f095de8cea0040c3aa0841 |

- Download each on first use through the model downloader's `HuggingFaceDownloader`, pinned to the revision, with `expected_sha256` set (#124). Check the SHA-256 of a file that is already there too, once per process, and refuse a mismatch. Never bundle them.
- The two face models' weights are for non-commercial research use. DINOv2-base is Apache-2.0. Say so in the README and in the node description.
- Someone who already has either file can copy it into the folder to avoid the download.

## Dependencies

- The ComfyUI venv has `onnxruntime-gpu` 1.31 and OpenCV. It does **not** have the `insightface` package, which needs a compiler to build.
- Run SCRFD (`det_10g`) through onnxruntime directly: decode its boxes and 5 keypoints, and compute the `norm_crop` similarity transform as a least-squares (Umeyama) fit in numpy, then `cv2.warpAffine`. InsightFace fits with skimage's `SimilarityTransform`, which is least squares; `cv2.estimateAffinePartial2D` rejects outliers and can give a different crop.
- Port the AdaFace network from `face_vit.py`, keeping Fizgig's Apache-2.0 notice and the CVLface MIT credit.
- Do not add the `insightface` package. Do not pin `onnxruntime` (CPU-only): ComfyUI's environment must keep `onnxruntime-gpu`.
- Import OpenCV and onnxruntime only when the node runs, and fail with a message that names the missing package. Neither goes into `requirements.txt` or `pyproject.toml` dependencies. `opencv-python-headless` goes into the dev requirements for the tests.

## Tests

- **Parity with Fizgig (the acceptance test).** Pick about 8 sample images of one training run, spread across the score range, and the three references Fizgig scored them against. Record Fizgig's scores and crops for them by running Fizgig's own code once in its venv. The node must match every fixture within 0.01, run in ComfyUI's own environment.
  - This repo is public, so no photo, crop or sample of a person is committed. The test reads a local JSON file named by `KIKOTOOLS_LIKENESS_PARITY` and skips when it is unset. CI covers the same code with synthetic data.
- **Style parity.** Same method and limit as the likeness parity: every shown style score within 0.01 of Fizgig's, against the same training pictures.
- **Alignment.** Check that the detector and alignment port gives the same 112x112 crop as `insightface`'s `norm_crop` on one fixture image (mean absolute difference under 2 out of 255). Run this check in Fizgig's venv, which has `insightface`, and record the result.
- **Transparency.** A transparent picture gives the same pixels as its version on white, for both scores.
- **Failure paths.** Cover an empty Local Image Loader batch, a reference with no face, an image with no face, a batch of 1, and labels that don't match the batch size.
- Follow the repo's usual rules: TDD and the 85% coverage gate, and a cross-engine review before the PR.

## Out of scope

- The DINOv2 path Fizgig uses for anime and furry faces. It can be added later as an `embedder` option.
- Choosing reference photos automatically.

## How contact sheets will use it

The workflow puts the node before the images are joined into a sheet:
- **References:** the run's reference photos.
- **Labels:** the tile labels.
- **Output:** the annotated batch goes into the sheet, and the report is saved beside it.
- **Caution:** a tile that is also a reference photo scores too high, because it is compared with itself.
