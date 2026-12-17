# Third-party notices for Kiko Likeness Score

Parts of this folder are ported from the projects below. The rest of
ComfyUI-KikoTools is under the MIT license in the repository's root.

## Fizgig (Apache License 2.0)

> Fizgig — Klein 9B LoRA Trainer & Workbench
> Copyright 2026 Peter Neill
>
> Licensed under the Apache License, Version 2.0 (the "License");
> you may not use this file except in compliance with the License.
> You may obtain a copy of the License at
>
>     http://www.apache.org/licenses/LICENSE-2.0

The full license text is in `LICENSE-APACHE-2.0.txt`. Ported at commit
56dfb585b36097ca7ae6d6469b87bb8992097cb6, with changes:

- `adaface.py`, from `src/fizgig/face_vit.py`: type hints and formatting, weight
  loading split from the network, the device is passed in.
- `detector.py`, the search with a border in `find_faces`, from
  `src/fizgig/face_utils.py`: rewritten for the detector in the same file.
- `logic.py`, the score and its verdict limits, from `src/fizgig/face_utils.py` and
  `src/fizgig/web/gallery_likeness.py`: reimplemented for image batches.
- `logic.py`, the percentages and the style score's colors, from
  `src/fizgig/web/static/app.js`: reimplemented in Python.
- `style.py`, the style score, from `src/fizgig/web/gallery_style.py`, where it is
  credited to @Murf-Code, and its preprocessing, from `src/fizgig/face_utils.py`:
  rewritten for image batches, the weights are loaded from one pinned file and the
  device is passed in.
- `models.py`, the pinned model files, from `src/fizgig/face_utils.py`.

## CVLface (MIT)

The network in `adaface.py` is CVLface's ViT 'base',
https://github.com/mk-minchul/CVLface.

> MIT License
>
> Copyright (c) 2022 Minchul Kim
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

## InsightFace (MIT)

`detector.py` (the pre- and post-processing) is ported from InsightFace 2.1's
`model_zoo/retinaface.py` and `align.py` (the face template and the crop) from its
`utils/face_align.py`, https://github.com/deepinsight/insightface. Its authors
release the library code under the MIT License; neither the repository nor the
package has a license file with a copyright line, so the author named in those
files is credited here.

> MIT License
>
> Copyright (c) Jia Guo and the InsightFace contributors
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

## Model weights (not included)

The node downloads these files when they are first needed. They are not part of this
package.

For **non-commercial research use only**:

- `det_10g.onnx`, InsightFace's buffalo_l face detector, from
  https://huggingface.co/public-data/insightface
- `adaface_vit_base_webface4m.safetensors`, CVLface's AdaFace ViT-Base trained on
  WebFace4M, from
  https://huggingface.co/minchul/cvlface_adaface_vit_base_webface4m

Under the Apache License 2.0 (see `LICENSE-APACHE-2.0.txt`), downloaded only for the
style score:

- `dinov2_base.safetensors`, DINOv2-base by Meta AI, from
  https://huggingface.co/facebook/dinov2-base
