#!/usr/bin/env bash
set -euo pipefail

# Requires Git, CMake, a C++ compiler, CUDA 13.1 and GNU tar.
if [[ $# != 1 ]]; then
    echo "Usage: $0 OUTPUT.tar.gz" >&2
    exit 2
fi
output=$(realpath -m "$1")
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

git -C "$work" init -q source
git -C "$work/source" remote add origin https://github.com/ggml-org/llama.cpp.git
git -C "$work/source" fetch --depth 1 origin cecd4219456a60216d48268de6c8404e3834840c
git -C "$work/source" checkout -q --detach FETCH_HEAD
git -C "$work/source" apply "$script_dir/mistral5-llama-recurrent.patch"
git -C "$work/source" apply "$script_dir/mistral5-llama-sparse.patch"
git -C "$work/source" apply "$script_dir/mistral5-llama-indexer-mma.patch"
git -C "$work/source" apply "$script_dir/mistral5-llama-adaptive-mtp.patch"
git -C "$work/source" apply "$script_dir/mistral5-llama-disk-autosave.patch"
cmake -S "$work/source" -B "$work/build" \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON \
    -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES='86;120a' \
    -DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON \
    -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_BMI2=ON \
    -DGGML_AVX512=OFF -DGGML_AVX512_VBMI=OFF \
    -DGGML_AVX512_VNNI=OFF -DGGML_AVX512_BF16=OFF \
    -DLLAMA_OPENSSL=OFF
cmake --build "$work/build" --target llama-server -j "${BUILD_JOBS:-8}"
mkdir -p "$work/bundle/llama"
cp -a "$work/build/bin/llama-server" "$work/build/bin/"libggml* \
    "$work/build/bin/"libllama* "$work/build/bin/"libmtmd* "$work/bundle/llama/"
cp -a "$work/source/gguf-py" "$work/bundle/"
tar -C "$work/bundle" -czf "$output" llama gguf-py
sha256sum "$output"
