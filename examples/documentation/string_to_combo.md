# Kiko String To Combo

Splits a string on a separator and outputs one part. The output type is wildcard, so it can connect to a combo input, such as a checkpoint or sampler dropdown. It replaces the logicutils node `StringListToCombo`.

**Category:** 🫶 ComfyAssets/🛠️ Utils

## Inputs

| Input | Type | Default | Notes |
|-------|------|---------|-------|
| `string` | STRING | empty | The text to split |
| `separator` | STRING | `$` | Where to split |
| `index` | INT | 0 | Which part to output, counting from 0. Optional |

The output is `value`.

## How the split works

- The string is split on every `separator`. `index` picks one part.
- If `separator` is empty, or the string does not contain it, the string is output unchanged.
- If `index` is past the last part, the last part is output.
- A negative `index` counts from the end, as in Python. `-1` is the last part. An index before the first part, such as `-5` on three parts, raises an error.
- A number or a boolean passed in as `string` is output unchanged.

## Example

With `string` set to `euler$dpmpp_2m$heun` and `separator` set to `$`:

| `index` | `value` |
|---------|---------|
| 0 | `euler` |
| 1 | `dpmpp_2m` |
| 2 | `heun` |
| 7 | `heun` |
| -1 | `heun` |
| -5 | error |

Parts are not trimmed. With `a, b` split on `,`, part 1 is ` b` with a leading space.
