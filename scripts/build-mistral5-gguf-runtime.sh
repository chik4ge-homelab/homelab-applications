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
git -C "$work/source" apply "$script_dir/mistral5-llama-dosa.patch"
# Incremental server for the exact disk-autosave-v2 shared libraries on SM86.
if [[ -n ${DOSA_RUNTIME_LIBS:-} ]]; then
    libs=$(realpath "$DOSA_RUNTIME_LIBS")
    cd "$work/source"
    flags=(-std=c++17 -O3 -Iggml/include -ffunction-sections -fdata-sections -fPIC)
    nvcc --extended-lambda -std=c++17 -O3 -arch=sm_86 -DGGML_CUDA_USE_GRAPHS \
        -Xcompiler=-fPIC,-ffunction-sections,-fdata-sections -Iggml/include -Iggml/src \
        -c ggml/src/ggml-cuda/lightning-indexer.cu -o cuda.o
    g++ "${flags[@]}" -Isrc -Isrc/models -Iinclude -c src/models/nemochonk.cpp -o model.o
    g++ -std=c++17 -O3 -Iggml/include -Dmain=dosa_smoke \
        -c "$script_dir/test-mistral5-dosa.cpp" -o smoke.o
    g++ "$script_dir/mistral5-dosa-main.cpp" model.o cuda.o smoke.o \
        -Wl,--gc-sections,--allow-shlib-undefined \
        -Wl,--export-dynamic-symbol='*build_indexer_mask*',--export-dynamic-symbol='_Z27ggml_cuda_lightning_indexer*' \
        -L"$libs" -L"${CUDA_HOME:-/usr/local/cuda}/lib64" \
        -l:libllama-server-impl.so -l:libllama.so.1 -l:libggml-cuda.so.1 \
        -l:libggml-base.so.1 -l:libggml.so.1 -l:libcudart.so.13 -o "$output"
    sha256sum "$output"
    exit 0
fi
cmake -S "$work/source" -B "$work/build" \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON \
    -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES='86;120a' \
    -DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON \
    -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_BMI2=ON \
    -DGGML_AVX512=OFF -DGGML_AVX512_VBMI=OFF \
    -DGGML_AVX512_VNNI=OFF -DGGML_AVX512_BF16=OFF \
    -DLLAMA_OPENSSL=OFF
cmake --build "$work/build" --target llama-server -j "${BUILD_JOBS:-8}"
if [[ ${TEST_DOSA:-0} == 1 ]]; then
    "${CXX:-c++}" -std=c++17 -I"$work/source/ggml/include" \
        "$script_dir/test-mistral5-dosa.cpp" -L"$work/build/bin" \
        -Wl,-rpath,"$work/build/bin" -lggml-cuda -lggml -lggml-base -o "$work/test-dosa"
    "$work/test-dosa"
fi
mkdir -p "$work/bundle/llama"
cp -a "$work/build/bin/llama-server" "$work/build/bin/"libggml* \
    "$work/build/bin/"libllama* "$work/build/bin/"libmtmd* "$work/bundle/llama/"
cp -a "$work/source/gguf-py" "$work/bundle/"
tar -C "$work/bundle" -czf "$output" llama gguf-py
sha256sum "$output"
