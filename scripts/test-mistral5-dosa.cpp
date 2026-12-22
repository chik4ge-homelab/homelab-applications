// CUDA smoke test for the patched llama.cpp build. No model required.
#include "ggml.h"
#include "ggml-alloc.h"
#include "ggml-backend.h"
#include "ggml-cuda.h"
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <random>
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


// Compare the complete selector, including both top-k nodes, with identical
// inputs. Run before model load so this doesn't compete for server VRAM.
int dosa_bench() {
    constexpr int D = 128, H = 4, T = 640, K = 2048;
    setenv("GGML_CUDA_DISABLE_GRAPHS", "1", 1);
    setenv("GGML_CUDA_NEMO_INDEXER_MMA", "1", 1);
    auto backend = ggml_backend_cuda_init(0);
    GGML_ASSERT(backend);
    // Require a gain at every size. Keep MMA8 if results are inconclusive.
    const int modes[] = {0, -1, 3072, 4096, 6144, 8192, 12288};
    double worst[7] = {};
    for (int n : {65536, 131072, 262144}) {
        std::mt19937 gen(37);
        std::normal_distribution<float> normal;
        std::vector<float> queries(T*H*D), weights(T*H), keys(n*D);
        for (auto & x : queries) x = normal(gen);
        for (auto & x : keys) x = normal(gen);
        for (int i = 0; i < T*H; ++i) weights[i] = i%H ? normal(gen) : 1.f;
        std::vector<unsigned char> packed(ggml_row_size(GGML_TYPE_Q4_0,D)*n);
        ggml_quantize_chunk(GGML_TYPE_Q4_0,keys.data(),packed.data(),0,n,D,nullptr);
        std::vector<ggml_fp16_t> mask(size_t(n)*T, 0);
        for (int t = 0; t < T; ++t)
            for (int i = n-T+t+1; i < n; ++i) mask[t*n+i] = ggml_fp32_to_fp16(-INFINITY);
        std::vector<int> reference(T*K), selected(T*K), seen(n, -1);
        double base = 0;
        for (int mode = 0; mode < 7; ++mode) {
            int b = modes[mode];
            if (b < 0) setenv("GGML_NEMO_MMA16", "1", 1);
            else unsetenv("GGML_NEMO_MMA16");
            auto ctx = ggml_init({8 << 20, nullptr, true});
            auto q = ggml_new_tensor_3d(ctx, GGML_TYPE_F32, D,H,T);
            auto k = ggml_new_tensor_3d(ctx, GGML_TYPE_Q4_0, D,1,n);
            auto w = ggml_new_tensor_2d(ctx, GGML_TYPE_F32, H,T);
            auto m = ggml_new_tensor_2d(ctx, GGML_TYPE_F16, n,T);
            auto scores = ggml_lightning_indexer(ctx,q,k,w,m);
            if (b > 0) {
                scores->op_params[0] = 1;
                auto ids = ggml_top_k(ctx,scores,b);
                scores = ggml_lightning_indexer(ctx,q,k,w,m);
                scores->op_params[0] = 1;
                scores->src[4] = ids;
            }
            auto ids = ggml_top_k(ctx,scores,K);
            auto graph = ggml_new_graph(ctx);
            ggml_build_forward_expand(graph,ids);
            auto buffer = ggml_backend_alloc_ctx_tensors(ctx,backend);
            GGML_ASSERT(buffer);
            ggml_backend_tensor_set(q,queries.data(),0,ggml_nbytes(q));
            ggml_backend_tensor_set(k,packed.data(),0,ggml_nbytes(k));
            ggml_backend_tensor_set(w,weights.data(),0,ggml_nbytes(w));
            ggml_backend_tensor_set(m,mask.data(),0,ggml_nbytes(m));
            std::vector<double> elapsed;
            for (int j = -2; j < 5; ++j) {
                auto start = std::chrono::steady_clock::now();
                GGML_ASSERT(ggml_backend_graph_compute(backend,graph) == GGML_STATUS_SUCCESS);
                ggml_backend_synchronize(backend);
                auto delta = std::chrono::steady_clock::now() - start;
                if (j >= 0) elapsed.push_back(std::chrono::duration<double,std::milli>(delta).count());
            }
            std::sort(elapsed.begin(),elapsed.end());
            ggml_backend_tensor_get(ids,selected.data(),0,ggml_nbytes(ids));
            if (b == 0) { reference = selected; base = elapsed[2]; }
            int hits = 0;
            std::fill(seen.begin(), seen.end(), -1);
            for (int t = 0; t < T; ++t) {
                for (int i = 0; i < K; ++i) seen.at(reference[t*K+i]) = t;
                for (int i = 0; i < K; ++i) {
                    int id = selected[t*K+i];
                    GGML_ASSERT(id >= 0 && id <= n-T+t);
                    hits += seen[id] == t;
                    seen[id] = -1;
                }
            }
            fprintf(stderr,"Nano selector n=%d mode=%s budget=%d median_ms=%.3f recall=%.5f\n",
                    n,b==0?"MMA8":b<0?"MMA16":"DoSA",std::max(b,0),elapsed[2],double(hits)/(T*K));
            bool accurate = b > 0 ? hits >= 0.995*T*K : hits == T*K;
            worst[mode] = std::max(worst[mode], accurate ? elapsed[2]/base : 2.0);
            ggml_backend_buffer_free(buffer);
            ggml_free(ctx);
        }
    }
    ggml_backend_free(backend);
    int best = 0;
    for (int mode = 1; mode < 7; ++mode) {
        if (worst[mode] < 0.97 && worst[mode] < worst[best]) best = mode;
    }
    printf("%d\n", modes[best]);
    return 0;
}
