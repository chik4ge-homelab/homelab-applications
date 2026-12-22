// CUDA smoke test for the patched llama.cpp build. No model required.
#include "ggml.h"
#include "ggml-alloc.h"
#include "ggml-backend.h"
#include "ggml-cuda.h"
#include <cmath>
#include <cstdio>
#include <vector>

int main() {
    constexpr int D = 128, H = 4, N = 1024, T = 11, B = 64;
    auto backend = ggml_backend_cuda_init(0);
    GGML_ASSERT(backend);
    auto ctx = ggml_init({8 << 20, nullptr, true});
    auto q = ggml_new_tensor_3d(ctx, GGML_TYPE_F32, D,H,T);
    auto k = ggml_new_tensor_3d(ctx, GGML_TYPE_Q4_0, D,1,N);
    auto w = ggml_new_tensor_2d(ctx, GGML_TYPE_F32, H,T);
    auto m = ggml_new_tensor_2d(ctx, GGML_TYPE_F16, N,T);
    auto proxy = ggml_lightning_indexer(ctx,q,k,w,m);
    proxy->op_params[0] = 1;
    auto ids = ggml_top_k(ctx,proxy,B);
    auto result = ggml_lightning_indexer(ctx,q,k,w,m);
    result->op_params[0] = 1;
    result->src[4] = ids;
    auto graph = ggml_new_graph(ctx);
    ggml_build_forward_expand(graph,result);
    auto buffer = ggml_backend_alloc_ctx_tensors(ctx,backend);
    GGML_ASSERT(buffer);

    std::vector<float> queries(D*H*T,1.f), keys(D*N), weights(H*T), scores(N*T);
    std::vector<ggml_fp16_t> mask(N*T);
    std::vector<unsigned char> packed(ggml_nbytes(k));
    for (int i=0; i<D*N; ++i) keys[i] = float(1+i/D);
    ggml_quantize_chunk(GGML_TYPE_Q4_0,keys.data(),packed.data(),0,N,D,nullptr);
    for (int t=0; t<T; ++t) {
        weights[t*H] = t%2 ? -1.f : 1.f;
        for (int i=0; i<N; ++i) {
            mask[t*N+i] = ggml_fp32_to_fp16(i < N-T+t ? 0.f : -INFINITY);
        }
    }
    ggml_backend_tensor_set(q,queries.data(),0,ggml_nbytes(q));
    ggml_backend_tensor_set(k,packed.data(),0,ggml_nbytes(k));
    ggml_backend_tensor_set(w,weights.data(),0,ggml_nbytes(w));
    ggml_backend_tensor_set(m,mask.data(),0,ggml_nbytes(m));
    GGML_ASSERT(ggml_backend_graph_compute(backend,graph) == GGML_STATUS_SUCCESS);
    ggml_backend_tensor_get(result,scores.data(),0,ggml_nbytes(result));
    for (int t=0; t<T; ++t) {
        for (int i=0; i<N; ++i) {
            bool selected = false;
            for (int r=t-t%4; r<=t; ++r) {
                int end = N-T+r;
                selected |= r%2 ? i < B : (i >= end-B && i < end);
            }
            float expected = selected ? weights[t*H]*D*(1+i) : -INFINITY;
            GGML_ASSERT(scores[t*N+i] == expected);
        }
    }
    ggml_backend_buffer_free(buffer);
    ggml_free(ctx);
    ggml_backend_free(backend);
    puts("DoSA++ causal candidate union and signed rerank passed");
    return 0;
}
