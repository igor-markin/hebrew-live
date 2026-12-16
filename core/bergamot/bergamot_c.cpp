// C bridge to Firefox's translator engine (bergamot-translator, mozilla/translations inference/) for core/mt_bergamot.py
// (ctypes). The same calls as Hebrew Live for Android's JNI bridge (app/src/main/cpp/bergamot_jni.cpp): one
// BlockingService for the process, a model is a TranslationModel built from a marian YAML config.
// Not thread safe: one caller at a time (mt_bergamot.Bergamot holds a lock).
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>
#include "translator/parser.h"
#include "translator/response.h"
#include "translator/response_options.h"
#include "translator/service.h"
#include "translator/translation_model.h"
#ifdef HAVE_RUY_THREADS
#include "tensors/cpu/ruy_threads.h"
#endif

using marian::bergamot::BlockingService;
using marian::bergamot::Response;
using marian::bergamot::ResponseOptions;
using marian::bergamot::TranslationModel;

namespace {
BlockingService& service() {
    static BlockingService::Config cfg = [] {
        BlockingService::Config c;
        c.cacheSize = 0;
        c.logger.level = "off";
        return c;
    }();
    static BlockingService s(cfg);
    return s;
}
thread_local std::string lastError;
char* dup(const std::string& s) {
    char* p = static_cast<char*>(std::malloc(s.size() + 1));
    std::memcpy(p, s.c_str(), s.size() + 1);
    return p;
}
}  // namespace

extern "C" {
const char* bg_error() { return lastError.c_str(); }

void* bg_load(const char* config) {
    try {
        auto options = marian::bergamot::parseOptionsFromString(config, /*validate=*/false);
        return new std::shared_ptr<TranslationModel>(std::make_shared<TranslationModel>(options, 1));
    } catch (const std::exception& e) {
        lastError = e.what();
        return nullptr;
    }
}

// Translates n texts with one model, or through two (the first's target is the second's source: he→en→ru).
// Returns n malloc'ed strings (free each with bg_free_str), or null on an error.
char** bg_translate(void* first, void* second, const char** texts, int n) {
    try {
        std::vector<std::string> sources(texts, texts + n);
        ResponseOptions opts;
        opts.qualityScores = false;
        opts.alignment = false;
        opts.HTML = false;
        std::vector<ResponseOptions> os(n, opts);
        auto& a = *static_cast<std::shared_ptr<TranslationModel>*>(first);
        std::vector<Response> out;
        if (second) {
            auto& b = *static_cast<std::shared_ptr<TranslationModel>*>(second);
            out = service().pivotMultiple(a, b, std::move(sources), os);
        } else {
            out = service().translateMultiple(a, std::move(sources), os);
        }
        char** r = static_cast<char**>(std::malloc(sizeof(char*) * n));
        for (int i = 0; i < n; i++) r[i] = dup(i < (int)out.size() ? out[i].target.text : std::string());
        return r;
    } catch (const std::exception& e) {
        lastError = e.what();
        return nullptr;
    }
}

void bg_free_str(char* s) { std::free(s); }
void bg_free_list(char** l) { std::free(l); }
void bg_free_model(void* m) { delete static_cast<std::shared_ptr<TranslationModel>*>(m); }

void bg_set_threads(int n) {
#ifdef HAVE_RUY_THREADS
    marian::cpu::ruyThreads().store(n < 1 ? 1 : n);
#else
    (void)n;
#endif
}
}
