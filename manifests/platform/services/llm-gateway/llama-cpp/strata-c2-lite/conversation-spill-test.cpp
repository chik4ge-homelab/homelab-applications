#include "src/nemochonk/ncx/ncx_host_spill.hpp"
#include "strata/core/conversation_spill.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <string>
#include <vector>

using namespace strata::core;

static void check(bool ok, const char* message) {
    if (!ok) { std::cerr << "FAIL: " << message << '\n'; std::exit(1); }
}

static SavedConversation meta_for(std::initializer_list<int32_t> ids) {
    SavedConversation m;
    m.geometry[0] = 4096;
    m.layer_lo = 0;
    m.layer_hi = 1;
    m.live.ids.assign(ids);
    m.live.gdn = {0x10, 0x20, 0x30};
    ConversationCheckpoint c = m.live;
    m.checkpoints.push_back(std::move(c));
    return m;
}

static SavedConversation image_meta(std::initializer_list<int32_t> ids, uint64_t image_hash) {
    auto m = meta_for(ids);
    m.live.imgs = {{1, image_hash}};
    m.checkpoints.back().imgs = m.live.imgs;
    return m;
}

static SavedConversation with_checkpoint(std::initializer_list<int32_t> ids,
                                         std::initializer_list<int32_t> checkpoint_ids) {
    auto m = meta_for(ids);
    auto checkpoint = m.live;
    checkpoint.ids.assign(checkpoint_ids);
    m.checkpoints.assign(1, std::move(checkpoint));
    return m;
}

static std::vector<SessionKvSource> source_for(size_t bytes, uint8_t marker) {
    auto data = std::make_shared<std::vector<uint8_t>>(bytes, marker);
    SessionKvSource s;
    s.format = 1;
    s.cells = 3;
    s.heads = 1;
    s.head_dim = 1;
    s.sizes = {bytes, 0, 0, 0, 0};
    s.read = [data](size_t part, size_t offset, void* dst, size_t n) {
        if (part != 0 || offset > data->size() || n > data->size() - offset) return false;
        std::memcpy(dst, data->data() + offset, n);
        return true;
    };
    return {std::move(s)};
}

static bool write(ConversationSpill& spill, const SavedConversation& meta, size_t bytes, uint8_t marker,
                  const SessionFileIdentity& id, std::string& error) {
    return spill.put_streamed(meta, source_for(bytes, marker), id, error);
}

int main() {
    const auto root = std::filesystem::temp_directory_path() / "ncx-conversation-spill-test";
    std::error_code ec;
    std::filesystem::remove_all(root, ec);
    const SessionFileIdentity id{0x1234, 0x5678};
    std::string error;
    {
        constexpr size_t gib = 1ull << 30;
        check(ncx::host_admit(gib, 2*gib, 3*gib, 13.0*gib), "host-cache admission");
        check(!ncx::host_admit(gib, 2*gib, 3*gib, 11.9*gib), "keep restore scratch and safety floor");
        check(!ncx::host_admit(2*gib, 2*gib, 3*gib, 32.0*gib), "respect cap");
        std::vector<uint8_t> dsa(2 * 4 * (8 + 8 + 4)), ring(4 * (8 + 8));
        for (size_t i = 0; i < dsa.size(); ++i) dsa[i] = (uint8_t)i;
        for (size_t i = 0; i < ring.size(); ++i) ring[i] = (uint8_t)(255 - i);
        std::vector<SessionKvSource> src;
        check(ncx::host_sources(dsa, ring, 2, 4, 8, 2, 1, 1, 4, 4, src), "parked buffer geometry");
        check(!ncx::host_sources(dsa, ring, 2, 4, 8, 2, 1, 1, 4, 5, src), "reject wrong MTP size");
        ConversationSpill tier;
        check(tier.open(root / "host", 32u << 20, error, nullptr, &id), "open host test");
        auto meta = meta_for({1, 2, 3, 4});
        uint64_t seq = 0;
        check(tier.put_streamed(meta, src, id, error, &seq), "stream parked KV");
        SavedConversation out;
        check(tier.take_serial(seq, id, {}, out, error) && out.kv.size()==3, "read parked KV");
        size_t off = 0;
        for (size_t i = 0; i < out.kv.size(); ++i) {
            if (i == 2) off = 0;
            const auto& data = i == 2 ? ring : dsa;
            const auto& v = out.kv[i];
            for (const auto* b : {&v.k, &v.v, &v.k_scale, &v.v_scale, &v.pooled}) {
                if (!b->size()) continue;
                check(b->visit(0, b->size(), [&](const uint8_t* p, size_t n, size_t pos) {
                    return !std::memcmp(p, data.data()+off+pos, n);
                }), "each DSA/MTP part round-trips");
                off += b->size();
            }
            if (i) check(off == data.size(), "all bytes accounted for");
        }
    }
    {
        ConversationSpill tier;
        check(tier.open(root / "short", 32u << 20, error, nullptr, &id), "open switch test");
        auto base = meta_for({7,8,9});
        auto next = meta_for({1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16});
        uint64_t seq = 0;
        check(tier.put_streamed(base, source_for(64, 7), id, error, &seq), "save base");
        check(write(tier, next, 64, 8, id, error), "save next");
        auto live = base.live.ids;
        auto target = next.live.ids;
        target.push_back(23);
        live.resize(515, 1);
        size_t n = 0;
        auto eligible = [&]() { return tier.short_text_switch(seq, live, target, 512, n); };
        check(!eligible(), "directory entry alone is insufficient");
        SavedConversation out;
        check(tier.take_serial(seq, id, {}, out, error), "validate full session");
        check(eligible() && n == 512, "512 cumulative tokens");
        live.push_back(2);
        check(!eligible(), "513 cumulative tokens");
        live.pop_back();
        live[1] = 99;
        check(!eligible(), "divergent base");
        live[1] = 8;
        check(!tier.short_text_switch(seq, live, {7,8,9,10}, 512, n), "fork");
        auto file = tier.find(seq)->file;
        std::filesystem::resize_file(file, 10);
        check(!eligible(), "truncated session");
        std::filesystem::remove(file);
        check(!eligible(), "missing session");
    }
    {
        ConversationSpill tier;
        check(tier.open(root / "tekken", 32u << 20, error, nullptr, &id), "open history test");
        auto put = [&](std::initializer_list<int32_t> ids) {
            return tier.put_streamed(meta_for(ids), source_for(64, 1), id, error, nullptr, {}, true);
        };
        check(put({1, 4, 34, 35, 500}), "first response");
        check(put({1, 4, 501, 2, 3, 8, 4}) && tier.size() == 2, "different answer forks");
        check(put({1, 4, 500, 2, 3, 9, 4}) && tier.size() == 2, "historical rendering replaces parent only");
    }
    size_t adopted = 0;
    {   // MTP ring positions are snapshot state, while the window and model geometry remain fixed.
        std::filesystem::create_directories(root);
        const auto path = (root / "mtp-geometry.session").string();
        auto saved = meta_for({1, 2, 3});
        saved.geometry[6] = 8192;
        saved.geometry[8] = 1;
        saved.geometry[10] = 110955;
        saved.geometry[11] = 119147;
        size_t bytes = 0;
        check(session_file_write(path, saved, source_for(64, 0x42), id, bytes, error),
              "write MTP snapshot with nonzero ring positions");
        SessionReadLimits limits;
        auto expected = saved.geometry;
        expected[10] = expected[11] = 0;
        limits.geometry = expected;
        SavedConversation restored;
        check(!session_file_read(path, id, restored, bytes, error, limits),
              "default geometry validation rejects different values");
        limits.geometry_runtime_fields[10] = limits.geometry_runtime_fields[11] = true;
        check(session_file_read(path, id, restored, bytes, error, limits) &&
              restored.geometry[10] == 110955 && restored.geometry[11] == 119147,
              "MTP ring positions survive a checked round trip");
        expected[6] = 4096;
        limits.geometry = expected;
        check(!session_file_read(path, id, restored, bytes, error, limits),
              "a different MTP window is still rejected");
        expected[6] = 8192;
        expected[8] = 0;
        limits.geometry = expected;
        check(!session_file_read(path, id, restored, bytes, error, limits),
              "a different MTP configuration is still rejected");
    }
    {
        ConversationSpill spill;
        check(spill.open(root, 32u << 20, error, nullptr, &id, &adopted), "open persistent spill tier");
        check(spill.persistent(), "spill tier is restart persistent");
        check(write(spill, meta_for({1, 2, 3}), 64, 0x11, id, error), "write initial checkpoint");
        check(write(spill, meta_for({1, 2, 9, 10}), 64, 0x22, id, error), "write divergent branch");
        check(spill.size() == 2, "branch keeps its parent checkpoint");
        check(write(spill, meta_for({1, 2, 3, 4, 5}), 64, 0x33, id, error), "write exact-prefix append");
        check(spill.size() == 2, "append replaces only the matching parent, branch remains");
    }
    {
        ConversationSpill spill;
        check(spill.open(root, 32u << 20, error, nullptr, &id, &adopted), "reopen persistent spill tier");
        check(adopted == 2 && spill.size() == 2, "restart adopts both branch files");
        const auto branch = spill.best(std::vector<int32_t>{1, 2, 9, 10, 11}, {}, true);
        const auto append = spill.best(std::vector<int32_t>{1, 2, 3, 4, 5, 6}, {}, true);
        check(branch.tokens == 4 && append.tokens == 5, "restart restores both independent prefix lineages");
        SavedConversation restored;
        check(spill.take_serial(append.serial, id, {}, restored, error), "read checkpoint file after restart");
        check(restored.live.ids == std::vector<int32_t>({1, 2, 3, 4, 5}), "restored tokens are exact");
        uint8_t first = 0;
        const bool read_first = restored.kv.size() == 1 && restored.kv[0].k.size() == 64 &&
                                restored.kv[0].k.visit(0, 1, [&](const uint8_t* p, size_t, size_t) { first = p[0]; return true; });
        check(read_first && first == 0x33,
              "streamed K/V bytes round-trip exactly");
        size_t files = 0;
        for (const auto& item : std::filesystem::directory_iterator(spill.dir()))
            if (item.path().extension() == ".session") ++files;
        check(files == 2, "one complete file per retained logical conversation");
    }
    {
        const auto rewrite_root = root / "prefix-test";
        ConversationSpill spill;
        check(spill.open(rewrite_root, 32u << 20, error, nullptr, &id), "open exact-prefix spill tier");
        check(write(spill, meta_for({1,2,3,4,5,6,7,8,9,10}), 64, 0x35, id, error),
              "write a complete parent checkpoint");
        check(write(spill, meta_for({1,2,3,4,5,6,7,8,9,10,11,12}), 64, 0x36, id, error),
              "append an exact full-token prefix");
        check(spill.size() == 1, "an exact-prefix append replaces the previous checkpoint");
        check(write(spill, with_checkpoint({1,2,3,4,5,60,61,62}, {1,2,3,4,5}), 64, 0x37, id, error),
              "write a branch that diverges inside the saved token stream");
        check(spill.size() == 2, "a divergent branch keeps the parent and creates a new file");
    }
    {
        const auto cap_root = root / "cap-test";
        ConversationSpill spill;
        check(spill.open(cap_root, 10u << 20, error, nullptr, &id), "open bounded spill tier");
        check(write(spill, with_checkpoint({10, 11, 12}, {10, 11}), 5u << 20, 0x44, id, error),
              "write checkpoint within cap");
        const size_t before = spill.size();
        const uint64_t before_bytes = spill.bytes();
        const auto old_file = spill.entry(0).file;
        auto old_meta = old_file;
        old_meta.replace_extension(".meta");
        const auto backup_session = cap_root / "old-session.backup";
        const auto backup_meta = cap_root / "old-meta.backup";
        const auto old_time = std::filesystem::last_write_time(old_meta);
        std::filesystem::copy_file(old_file, backup_session, std::filesystem::copy_options::overwrite_existing, ec);
        check(!ec, "save a test-only copy for interrupted-commit recovery");
        std::filesystem::copy_file(old_meta, backup_meta, std::filesystem::copy_options::overwrite_existing, ec);
        check(!ec, "save the old index for interrupted-commit recovery");
        SessionWriteOptions fail_write;
        fail_write.fault = [](const char* step) { return std::string(step) == "file_flush" ? EIO : 0; };
        check(!spill.put_streamed(with_checkpoint({10, 11, 12, 13}, {10, 11}), source_for(5u << 20, 0x55),
                                  id, error, nullptr, fail_write),
              "a replacement can be admitted logically, then fail before publish");
        check(spill.size() == before && spill.bytes() == before_bytes && std::filesystem::exists(old_file) &&
              std::filesystem::exists(old_meta), "failed atomic replacement keeps the prior checkpoint and budget");
        size_t temps_after_failure = 0;
        for (const auto& item : std::filesystem::directory_iterator(spill.dir()))
            if (item.path().extension() == ".tmp") ++temps_after_failure;
        check(temps_after_failure == 0, "failed atomic replacement leaves no temporary file");

        check(write(spill, with_checkpoint({10, 11, 12, 13}, {10, 11}), 5u << 20, 0x55, id, error),
              "a replacement larger than remaining logical room uses the superseded bytes");
        check(spill.size() == 1 && spill.bytes() <= (10u << 20) && !std::filesystem::exists(old_file),
              "successful append atomically leaves one logical file under the cap");
        auto active_file = spill.entry(0).file;
        auto active_meta = active_file;
        active_meta.replace_extension(".meta");

        // Model a process stop after the new index was published but before old-file cleanup.
        const auto stale_session = spill.dir() / "conv-50.session";
        auto stale_meta = stale_session;
        stale_meta.replace_extension(".meta");
        std::filesystem::copy_file(backup_session, stale_session, std::filesystem::copy_options::overwrite_existing, ec);
        check(!ec, "seed a crash-left old session file");
        std::filesystem::copy_file(backup_meta, stale_meta, std::filesystem::copy_options::overwrite_existing, ec);
        check(!ec, "seed its matching old index");
        std::filesystem::last_write_time(stale_meta, old_time, ec);
        check(!ec, "mark the crash-left parent older than its replacement");
        spill.close();

        ConversationSpill restored;
        check(restored.open(cap_root, 10u << 20, error, nullptr, &id, &adopted) && adopted == 1 && restored.size() == 1,
              "restart collapses a committed exact-prefix chain to its newest checkpoint");
        check(!std::filesystem::exists(stale_session) && std::filesystem::exists(active_file) &&
              std::filesystem::exists(active_meta), "restart removes only the stale parent file");
        size_t files_after_restart = 0;
        for (const auto& item : std::filesystem::directory_iterator(restored.dir()))
            if (item.path().extension() == ".session") ++files_after_restart;
        check(files_after_restart == 1 &&
              restored.best(std::vector<int32_t>{10, 11, 12, 13, 14}, {}, true).tokens == 4,
              "restart restores the latest full-prefix checkpoint as the only file");

        check(!write(restored, with_checkpoint({10, 11, 90}, {10, 11}), 5u << 20, 0x66, id, error),
              "a divergent fork cannot spend the parent's logical capacity");
        check(restored.size() == 1 &&
              restored.best(std::vector<int32_t>{10, 11, 12, 13, 14}, {}, true).tokens == 4,
              "a refused fork leaves the latest checkpoint usable");
        restored.close();

        ConversationSpill after_refusal;
        check(after_refusal.open(cap_root, 10u << 20, error, nullptr, &id, &adopted) && adopted == 1 &&
              after_refusal.size() == 1 &&
              after_refusal.best(std::vector<int32_t>{10, 11, 12, 13, 14}, {}, true).tokens == 4,
              "restart after cap refusal restores the latest checkpoint");
        after_refusal.close();
    }
    {
        const auto lru_root = root / "lru-atomic-test";
        ConversationSpill spill;
        check(spill.open(lru_root, 13u << 20, error, nullptr, &id), "open replacement-plus-LRU spill tier");
        check(write(spill, with_checkpoint({20, 21, 22}, {20, 21}), 4u << 20, 0x71, id, error),
              "write the append parent before LRU pressure");
        check(write(spill, meta_for({80, 81, 82}), 7u << 20, 0x72, id, error),
              "write an unrelated LRU checkpoint");
        const auto parent_file = spill.entry(0).file;
        const auto lru_file = spill.entry(1).file;
        SessionWriteOptions fail_write;
        fail_write.fault = [](const char* step) { return std::string(step) == "file_flush" ? EIO : 0; };
        const auto grown = with_checkpoint({20, 21, 22, 23}, {20, 21});
        check(!spill.put_streamed(grown, source_for(7u << 20, 0x73), id, error, nullptr, fail_write),
              "a failed write may reserve an LRU victim without deleting it");
        check(spill.size() == 2 && std::filesystem::exists(parent_file) && std::filesystem::exists(lru_file) &&
              spill.best(std::vector<int32_t>{20, 21, 22, 24}, {}, true).tokens == 3,
              "a failed write keeps both the append parent and selected LRU checkpoint usable");
        size_t temps_after_failure = 0;
        for (const auto& item : std::filesystem::directory_iterator(spill.dir()))
            if (item.path().extension() == ".tmp") ++temps_after_failure;
        check(temps_after_failure == 0, "failed LRU replacement leaves no temporary file");

        check(write(spill, grown, 7u << 20, 0x73, id, error),
              "a committed append replaces its parent and evicts only an unrelated LRU checkpoint");
        check(spill.size() == 1 && spill.bytes() <= (13u << 20) && !std::filesystem::exists(parent_file) &&
              !std::filesystem::exists(lru_file) &&
              spill.best(std::vector<int32_t>{20, 21, 22, 23, 24}, {}, true).tokens == 4,
              "successful atomic replacement preserves the latest prefix under the cap");
    }
    {
        const auto fork_root = root / "fork-parent-cap-test";
        ConversationSpill spill;
        check(spill.open(fork_root, 17u << 20, error, nullptr, &id), "open fork-aware LRU spill tier");
        check(write(spill, with_checkpoint({1, 2, 3}, {1, 2}), 4u << 20, 0x81, id, error),
              "write the original branch parent");
        check(write(spill, with_checkpoint({1, 2, 4}, {1, 2}), 4u << 20, 0x82, id, error),
              "write the divergent branch");
        check(write(spill, meta_for({80, 81, 82}), 7u << 20, 0x83, id, error),
              "write an unrelated least-recent checkpoint");
        auto child = with_checkpoint({1, 2, 4, 5}, {1, 2, 4});
        child.checkpoints.insert(child.checkpoints.begin(), with_checkpoint({1, 2}, {1, 2}).live);
        check(write(spill, child, 6u << 20, 0x84, id, error),
              "append to one fork while preserving the shared ancestor");
        check(spill.size() == 2 &&
              spill.best(std::vector<int32_t>{1, 2, 3, 6}, {}, true).tokens == 3 &&
              spill.best(std::vector<int32_t>{1, 2, 4, 5, 6}, {}, true).tokens == 4 &&
              spill.best(std::vector<int32_t>{80, 81, 82, 83}, {}, true).tokens == 0,
              "safe LRU eviction keeps both fork lineages and removes only the unrelated checkpoint");
    }
    {
        const auto image_root = root / "image-test";
        {
            ConversationSpill spill;
            check(spill.open(image_root, 32u << 20, error, nullptr, &id), "open image-aware spill tier");
            check(write(spill, image_meta({1, 10, 10, 2}, 0xaaaa), 64, 0x61, id, error), "write first image checkpoint");
            check(write(spill, image_meta({1, 10, 10, 2, 8}, 0xbbbb), 64, 0x62, id, error),
                  "different image is a separate branch");
            check(spill.size() == 2, "different image bytes do not supersede a checkpoint at equal tokens");
            check(write(spill, image_meta({1, 10, 10, 2, 9}, 0xaaaa), 64, 0x63, id, error),
                  "append to the matching image lineage");
            check(spill.size() == 2, "matching image append replaces only its own parent");
        }
        ConversationSpill reopened;
        check(reopened.open(image_root, 32u << 20, error, nullptr, &id, &adopted), "reopen image-aware cache");
        check(reopened.best(std::vector<int32_t>{1, 10, 10, 2, 9, 7}, {{1, 0xaaaa}}, true).tokens == 5,
              "restart restores matching image lineage");
        check(reopened.best(std::vector<int32_t>{1, 10, 10, 2, 8, 7}, {{1, 0xbbbb}}, true).tokens == 5,
              "restart retains the separate image branch");
    }
    std::filesystem::remove_all(root, ec);
    std::cout << "NCX persistent spill tests passed\n";
    return 0;
}
