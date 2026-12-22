"""Read a model's recommended sampling settings from its Civitai info."""

import html
import json
import math
import os
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

FIELDS = ("steps", "cfg", "sampler", "scheduler")
# What a KSampler takes, and the longest sampler or scheduler name that is believed.
MAX_STEPS = 10000
MAX_CFG = 100.0
MAX_NAME = 64

Sources = List[Tuple[str, Dict[str, Any]]]

# Civitai / A1111 sampler names (lowercase, "++" written as "pp") that do not
# turn into the ComfyUI name by replacing spaces with underscores.
SAMPLER_ALIASES = {
    "euler a": "euler_ancestral",
    "euler ancestral": "euler_ancestral",
    "dpm2": "dpm_2",
    "dpm2 a": "dpm_2_ancestral",
    "dpmpp 2s a": "dpmpp_2s_ancestral",
    "dpmpp 2m sde gpu": "dpmpp_2m_sde_gpu",
    "dpmpp 3m sde gpu": "dpmpp_3m_sde_gpu",
    "unipc": "uni_pc",
}
SCHEDULER_SUFFIXES = (
    "sgm uniform",
    "karras",
    "exponential",
    "simple",
    "beta",
    "normal",
)


def _normalize(name: str) -> str:
    return " ".join(name.strip().lower().replace("++", "pp").replace("_", " ").split())


def map_sampler(name: str) -> Tuple[str, Optional[str]]:
    """Civitai sampler name -> (ComfyUI sampler, scheduler named in it or None).

    "DPM++ 2M Karras" -> ("dpmpp_2m", "karras"). Whether the result is installed
    is checked by resolve(), which reports the ones that are not.
    """
    text = _normalize(name)
    scheduler = None
    for suffix in SCHEDULER_SUFFIXES:
        if text.endswith(" " + suffix):
            text = text[: -len(suffix) - 1]
            scheduler = suffix.replace(" ", "_")
            break
    sampler = SAMPLER_ALIASES.get(text, re.sub(r"[\s-]+", "_", text))
    return sampler, scheduler


def _mode(values: Iterable, zero_is_value: bool = False) -> Any:
    missing = (None, "") if zero_is_value else (None, "", 0)
    counts = Counter(v for v in values if v not in missing)
    return counts.most_common(1)[0][0] if counts else None


def from_images(images: List[dict]) -> Dict[str, Any]:
    """Most common steps / cfg / sampler / scheduler over the example images."""
    steps, cfg, sampler, scheduler = [], [], [], []
    for image in images or []:
        meta = (image or {}).get("meta") or {}
        steps.append(meta.get("steps"))
        cfg.append(meta.get("cfgScale"))
        named = None
        if meta.get("sampler"):
            mapped, named = map_sampler(str(meta["sampler"]))
            sampler.append(mapped)
        if meta.get("scheduler"):
            scheduler.append(_normalize(str(meta["scheduler"])).replace(" ", "_"))
        else:
            scheduler.append(named)
    found = {
        "steps": _mode(steps),
        "cfg": _mode(cfg, zero_is_value=True),
        "sampler": _mode(sampler),
        "scheduler": _mode(scheduler),
    }
    if found["steps"] is not None:
        found["steps"] = int(found["steps"])
    if found["cfg"] is not None:
        found["cfg"] = float(found["cfg"])
    return {k: v for k, v in found.items() if v is not None}


# Without "<" in the class this takes linear time on a text full of "<".
TAG = re.compile(r"<[^<>]*>")


def _plain_text(text: str) -> str:
    text = html.unescape(TAG.sub(" ", text or ""))
    return " ".join(text.lower().replace("++", "pp").split())


def _find_phrase(text: str, phrases: Iterable[str]) -> Optional[Tuple[int, int, str]]:
    best = None
    for phrase in phrases:
        # "er sde" also matches the ComfyUI spelling "er_sde"
        pattern = re.escape(phrase).replace(r"\ ", "[ _]")
        m = re.search(r"(?<![a-z0-9_])" + pattern + r"(?![a-z0-9_])", text)
        if m and (best is None or (m.start(), -len(phrase)) < (best[0], -len(best[2]))):
            best = (m.start(), m.end(), phrase)
    return best


def _identifier(fragment: str) -> Optional[str]:
    """Leading ComfyUI-style name ("bong_tangent, cfg 1" -> "bong_tangent")."""
    m = re.match(r"([a-z0-9]+_[a-z0-9_]+)", fragment)
    return m.group(1) if m else None


# A ComfyUI-style name after "sampler:", as long as a name may be.
NAMED_SAMPLER = re.compile(
    r"\bsampler\s*[:=]\s*(?=[a-z0-9]+_[a-z0-9_])([a-z0-9_]{1,%d})(?![a-z0-9_])"
    % MAX_NAME
)


def _named_sampler(text: str) -> List[str]:
    """The ComfyUI-style name after "sampler:", installed or not."""
    m = NAMED_SAMPLER.search(text)
    return [m.group(1)] if m else []


def from_description(
    text: str,
    samplers: Sequence[str],
    schedulers: Sequence[str],
    keep_missing_sampler: bool = False,
) -> Dict[str, Any]:
    """Settings written in a model description ("8 steps · CFG 1 · ER SDE · Beta").

    A scheduler is only read right after a sampler name or after the word
    "scheduler", so prose words such as "simple" or "normal" are not taken.
    One that is not installed is kept when written as a ComfyUI name
    ("er_sde/bong_tangent", "scheduler: bong_tangent"), so resolve() can
    substitute it. With `keep_missing_sampler` the same goes for a sampler
    ("sampler: res_2s").
    """
    return _from_plain_text(
        _plain_text(text), samplers, schedulers, keep_missing_sampler
    )


def _from_plain_text(
    text: str,
    samplers: Sequence[str],
    schedulers: Sequence[str],
    keep_missing_sampler: bool,
) -> Dict[str, Any]:
    found: Dict[str, Any] = {}
    # "Steps: 25" beats "25 steps"; "cfg 2.5 steps: 25" is not "5 steps"
    m = re.search(r"steps?\s*[:=]\s*(\d{1,3})\b", text) or re.search(
        r"(?<![\d.])(\d{1,3})\s*(?:[-–]\s*\d{1,3}\s*)?-?\s*steps?\b", text
    )
    if m:
        found["steps"] = int(m.group(1))
    m = re.search(r"\bcfg(?:\s*scale)?\s*[:=]?\s*(\d+(?:\.\d+)?)", text)
    if m:
        found["cfg"] = float(m.group(1))

    scheduler_names = {s.replace("_", " "): s for s in schedulers}
    names = [*samplers, *(_named_sampler(text) if keep_missing_sampler else [])]
    phrases = {name.replace("_", " ") for name in names} | set(SAMPLER_ALIASES)
    hit = _find_phrase(text, phrases)
    if hit:
        found["sampler"], named = map_sampler(hit[2])
        after = re.sub(r"^[\s·•,/|:\-–—]+", "", text[hit[1] : hit[1] + 30])
        sched = _find_phrase(after, scheduler_names)
        if sched and sched[0] == 0:
            found["scheduler"] = scheduler_names[sched[2]]
        elif named or _identifier(after):
            found["scheduler"] = named or _identifier(after)
    if "scheduler" not in found:
        m = re.search(r"\bscheduler\s*([:=]?)\s*([a-z0-9_ ]+)", text)
        if m:
            sched = _find_phrase(m.group(2), scheduler_names)
            if sched and sched[0] == 0:
                found["scheduler"] = scheduler_names[sched[2]]
            elif m.group(1) and _identifier(m.group(2)):
                found["scheduler"] = _identifier(m.group(2))
    return found


def number_in(value: Any, low: float, high: float) -> Optional[float]:
    """A number (or its text) within the limits, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and low <= number <= high else None


def usable(found: Dict[str, Any]) -> Dict[str, Any]:
    """The settings a KSampler can take, from a source that may hold anything."""
    kept: Dict[str, Any] = {}
    steps = number_in(found.get("steps"), 1, MAX_STEPS)
    if steps is not None and steps.is_integer():
        kept["steps"] = int(steps)
    cfg = number_in(found.get("cfg"), 0, MAX_CFG)
    if cfg is not None:
        kept["cfg"] = cfg
    for field in ("sampler", "scheduler"):
        name = found.get(field)
        if isinstance(name, str) and 0 < len(name) <= MAX_NAME:
            kept[field] = name
    return kept


class FoundValue(NamedTuple):
    """A setting and where it is from.

    `value` is None when no source names the field (`origin` is empty) or when the
    named sampler or scheduler is not installed (`origin` says so).
    """

    value: Any
    origin: str


def find_values(
    sources: Sources,
    samplers: Sequence[str],
    schedulers: Sequence[str],
    substitutions: Dict[str, Dict[str, str]],
) -> Dict[str, FoundValue]:
    """Each field from the first source that has it.

    A sampler or scheduler that is not installed is replaced by its entry in
    substitutions["samplers"/"schedulers"] when that one is installed.
    """
    installed = {"sampler": set(samplers), "scheduler": set(schedulers)}

    def pick(field: str) -> FoundValue:
        named = ((s[field], name) for name, s in sources if s.get(field) is not None)
        value, origin = next(named, (None, ""))
        if not origin or field not in installed or value in installed[field]:
            return FoundValue(value, origin)
        origin += f": {value} is not installed"
        substitute = substitutions.get(field + "s", {}).get(value)
        if substitute in installed[field]:
            return FoundValue(substitute, f"{origin}, substituted {substitute}")
        return FoundValue(None, origin)

    return {field: pick(field) for field in FIELDS}


def resolve(
    sources: Sources,
    widgets: Dict[str, Any],
    use_model: Dict[str, bool],
    samplers: Sequence[str],
    schedulers: Sequence[str],
    substitutions: Dict[str, Dict[str, str]],
) -> Tuple[Dict[str, Any], str]:
    """Pick each field from the first source that has it, else the widget.

    A widget's sampler or scheduler may be missing too, and is then substituted
    in the same way.
    """
    lists = (samplers, schedulers, substitutions)
    from_model = find_values(sources, *lists)
    from_widgets = find_values([("widget", widgets)], *lists)
    values, lines = {}, []
    for field in FIELDS:
        used = from_model[field] if use_model.get(field, True) else FoundValue(None, "")
        value, origin = used if used.origin else from_widgets[field]
        if value is None:
            value, origin = widgets[field], f"{origin}, using the widget"
        values[field] = value
        lines.append(f"{field} {value} ({origin})")
    return values, "\n".join(lines)


def _load_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


class Sidecar(NamedTuple):
    """A model's info file, in LoRA Manager's .metadata.json layout."""

    data: Dict[str, Any]
    path: str
    # The model file it is about, or None when only the file name is the same.
    model: Optional[str]


def _adjacent_sidecar(path: str) -> Optional[Sidecar]:
    base = os.path.splitext(path)[0]
    data = _load_json(base + ".metadata.json")
    if data is not None:
        return Sidecar(data, base + ".metadata.json", path)
    data = _load_json(base + ".civitai.info")
    if data is not None:
        return Sidecar({"civitai": data}, base + ".civitai.info", path)
    return None


def locate_sidecar(
    model_paths: List[str], central_root: Optional[str]
) -> Optional[Sidecar]:
    """A sidecar next to the model, else one in LoRA Manager's central store."""
    for path in model_paths:
        sidecar = _adjacent_sidecar(path)
        if sidecar is not None:
            return sidecar

    if not central_root or not os.path.isdir(central_root):
        return None
    wanted = {
        os.path.splitext(os.path.basename(p))[0] + ".metadata.json" for p in model_paths
    }
    real = {os.path.normpath(p): p for p in model_paths}
    fallback = None
    for root, _, files in os.walk(central_root):
        for name in wanted.intersection(files):
            path = os.path.join(root, name)
            data = _load_json(path)
            if data is None:
                continue
            model = real.get(os.path.normpath(str(data.get("file_path", ""))))
            if model is not None:
                return Sidecar(data, path, model)
            fallback = fallback or Sidecar(data, path, None)
    return fallback


def find_sidecar(model_paths: List[str], central_root: Optional[str]) -> Optional[dict]:
    """Civitai info for a model: a sidecar next to it, else LoRA Manager's central store.

    Returns LoRA Manager's .metadata.json layout; a Civitai Helper
    .civitai.info is wrapped as {"civitai": ...}.
    """
    sidecar = locate_sidecar(model_paths, central_root)
    return sidecar.data if sidecar else None


RECOMMENDED = re.compile(r"recommend|\bsettings?\b")


def sources_from_sidecar(
    sidecar: dict,
    samplers: Sequence[str],
    schedulers: Sequence[str],
    keep_missing_sampler: bool = False,
) -> Sources:
    lists = (samplers, schedulers, keep_missing_sampler)
    civitai = sidecar.get("civitai") or {}
    description = " ".join(
        str(t)
        for t in (
            civitai.get("description"),
            sidecar.get("modelDescription"),
            (civitai.get("model") or {}).get("description"),
        )
        if t
    )
    images = ("Civitai images", from_images(civitai.get("images") or []))
    text = _plain_text(description)
    recommended = RECOMMENDED.search(text)
    # Settings the author calls recommended beat the example images, which are
    # often made with extra passes; settings written before them (an older
    # version's, say) are ignored. Otherwise the images are the better guess.
    if recommended:
        passage = text[recommended.start() :]
        return [
            ("description", _from_plain_text(passage, *lists)),
            images,
        ]
    return [images, ("description", _from_plain_text(text, *lists))]
