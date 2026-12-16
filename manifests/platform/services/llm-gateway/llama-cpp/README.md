# Qwen4 Strata cache

The deployment reads its runtime and model from the `qwen4-strata-cache` PVC.
The PVC was populated from the NAS model directory `Models/Qwen4-35B-A3B-Strata-Q4KM`.
An empty replacement PVC must be populated before the deployment can start.

The runtime archives are from [Strata v0.2.32](https://github.com/Niko1221/Strata/releases/tag/v0.2.32).
Use `strata-control-0.1.82-linux-x86_64.tar.gz` and
`strata-q4-lite-0.1.81-linux-x86_64-cuda-cuda13.tar.gz`. Their SHA-256 hashes are
`3a10b3950841a2cee7ac68306800225d0998bb2e80418929f0db58f047f2b3fa` and
`c163b1282f6227cd7a8996a553675a8011e6c3ff5acc76424d0c084e85ea3440`, respectively.
The Q4 Lite runtime includes CUDA support for the RTX 3060 Ti's SM86 architecture.

To prepare an empty PVC mounted at `$ROOT`, with the archives in `$ARCHIVES` and
the NAS model directory at `$MODEL`, extract and copy the files as follows.
Keep the deployment stopped while writing to the PVC.

```sh
mkdir -p "$ROOT/runtime/control" "$ROOT/runtime/q4lite" "$ROOT/models"
tar -xzf "$ARCHIVES/strata-control-0.1.82-linux-x86_64.tar.gz" -C "$ROOT/runtime/control"
tar -xzf "$ARCHIVES/strata-q4-lite-0.1.81-linux-x86_64-cuda-cuda13.tar.gz" -C "$ROOT/runtime/q4lite"
cp "$MODEL/qwen4-35b-a3b-trunk40.gguf" "$MODEL/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf" \
   "$MODEL/expert-profile.bin" "$MODEL/mmproj-BF16.gguf" "$ROOT/models/"
"$ROOT/runtime/control/python/bin/python3" "$ROOT/runtime/control/tools/iq_pack.py" \
  --gguf "$ROOT/models/qwen4-35b-a3b-trunk40.gguf" --out "$ROOT/pack" --compat-bf16 --skip-experts
```

The source model files used for this deployment have the following SHA-256 hashes.

```text
5b554d635155df5b9af66edd557017b68d413b4b0ec003e0459b83d6e01eb9b4  qwen4-35b-a3b-trunk40.gguf
419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4  Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf
2d2b771dcf90d3a9d56b0ebb4180717eade94adbf4392308dfe90782040a292c  expert-profile.bin
db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e  mmproj-BF16.gguf
```
