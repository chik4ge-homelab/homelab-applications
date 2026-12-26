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
    size_t adopted = 0;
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
        const auto rewrite_root = root / "rewrite-tail-test";
        ConversationSpill spill;
        check(spill.open(rewrite_root, 32u << 20, error, nullptr, &id), "open rewritten-tail spill tier");
        check(write(spill, with_checkpoint({1,2,3,4,5,6,7,8,9,10}, {1,2,3,4,5,6,7,8}), 64, 0x35, id, error),
              "write snapshot with a stable prompt checkpoint");
        check(write(spill, with_checkpoint({1,2,3,4,5,6,7,8,90,91,92}, {1,2,3,4,5,6,7,8}), 64, 0x36, id, error),
              "replace re-rendered assistant tail on exact checkpoint lineage");
        check(spill.size() == 1, "re-rendered append atomically replaces the previous file");
        check(write(spill, with_checkpoint({1,2,3,4,5,60,61,62}, {1,2,3,4,5}), 64, 0x37, id, error),
              "write a branch that diverges before the saved checkpoint");
        check(spill.size() == 2, "divergent branch keeps the prior file and creates a new one");
    }
    {
        const auto cap_root = root / "cap-test";
        ConversationSpill spill;
        check(spill.open(cap_root, 10u << 20, error, nullptr, &id), "open bounded spill tier");
        check(write(spill, meta_for({10, 11, 12}), 5u << 20, 0x44, id, error), "write checkpoint within cap");
        const size_t before = spill.size();
        SessionWriteOptions fail_write;
        fail_write.fault = [](const char* step) { return std::string(step) == "file_flush" ? EIO : 0; };
        check(!spill.put_streamed(meta_for({10, 11, 12, 13}), source_for(64, 0x55), id, error, nullptr, fail_write),
              "failed atomic write is refused");
        check(spill.size() == before, "failed atomic write keeps the old checkpoint");
        check(!write(spill, meta_for({10, 11, 12, 13}), 5u << 20, 0x55, id, error),
              "skip append that would exceed cap");
        check(spill.size() == before, "capacity refusal keeps the old checkpoint");
        const auto old = spill.best(std::vector<int32_t>{10, 11, 12, 13, 14}, {}, true);
        check(old.tokens == 3, "old checkpoint remains usable after capacity refusal");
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
