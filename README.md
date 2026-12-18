# Tirgum Live

On-device Hebrew-to-Russian translation for live phone calls and meetings. Everything runs on my own Mac and Android phone: no cloud, no paid APIs. I built it for my own calls in Hebrew.

<!-- DEMO: put the 60–90 s live call video here when it is recorded -->

- **Live calls:** the translated phrase is on screen 0.7–2.1 s after the speaker stops (streaming Hebrew speech recognition with Zipformer; measured on real calls).
- **Model choice:** evaluated 10+ open translation models. A 1.8B model (Tencent Hy-MT3) with a shared glossary of names and terms got the meaning right in 87 of 100 Common Voice phrases (LLM-judged), close to the 4B model it replaced (88), and 1.5× faster. Mozilla's compact Bergamot scored 65 of 100 at 0.13–0.46 s per phrase on an Android phone.
- **Error analysis:** 41 real call logs, 50 errors classified by type, 13 fixed in the first iteration.

This repository holds two parts:

- [`core/`](core/README.md): the Mac as the server. Recognition and translation for the [Android app](https://github.com/igor-markin/tirgum-live-mobile) and browsers, over Tailscale.
- The **Hebrew Live** desktop app for Apple Silicon (alpha), described below.

The [Chrome extension](https://github.com/igor-markin/tirgum) translates web pages with the same shared dictionary.

## Hebrew Live desktop app (alpha)

Local Hebrew captions and translation for Apple Silicon Macs.

Hebrew Live listens after you press **Start recording**, shows the Hebrew transcript beside its translation, and keeps a local session archive.

> This is an alpha for **arm64 Apple Silicon and macOS 27.0 or later**. It has no Developer ID signature and is not notarized, so macOS blocks a downloaded copy until you allow it once (see [Install and first launch](#install-and-first-launch)). One Apple M5 Mac with 16 GiB is the tested reference; a lower RAM minimum is not established. Installation on a second Mac has not been tested.

### Install and first launch

Download the DMG from [GitHub Releases](https://github.com/igor-markin/tirgum-live/releases), verify its SHA-256 against the attached SHA256SUMS, open it and copy Hebrew Live.app to Applications. Python, Node, Homebrew and the source checkout are not required on the receiving Mac.

The app is not notarized, so macOS blocks the first launch of a downloaded copy. The alpha.2 DMG is reported as “Hebrew Live” is damaged and can't be opened; alpha.3 and later show “Hebrew Live.app” Not Opened, because Apple could not verify it. Do not move it to the Trash: if the SHA-256 matched, the file is intact. After copying the app to Applications, allow it once in Terminal:

```sh
xattr -dr com.apple.quarantine "/Applications/Hebrew Live.app"
```

Then open Hebrew Live again. The command removes only the download mark that the browser put on this app, so macOS stops checking it at launch; run it only for a DMG whose checksum matched. On alpha.3 and later you can instead click **Done** in the prompt, then use **Open Anyway** for Hebrew Live.app in System Settings > Privacy & Security (macOS may ask for your password). [Distribution](docs/DISTRIBUTION.md#opening-the-alpha-on-macos) explains the cause.

1. Read and accept the [software agreement](docs/legal/EULA.en.txt) and linked model terms.
2. Review the Mac, Metal, memory and disk checks.
3. Prepare the pinned Whisper Turbo and MiLMMT files. First preparation downloads about **3.83 GB**; Silero VAD is included in the app. Completed verified files are reused.
4. Choose the interface and translation languages, then confirm audio storage and microphone access.
5. At **Ready to begin**, press **Start recording**.

After preparation, recognition and translation run locally without a network connection. Opening a saved conversation does not start recording. The release uses one recognition mode: **ivrit.ai Whisper Turbo**, with **MiLMMT** translation. GigaAM-He, alternate recognition selection and the CoreML experiment are excluded from the desktop release.

### Models

| Component | Purpose | Placement |
| --- | --- | --- |
| [ivrit.ai Whisper Turbo MLX](https://huggingface.co/mlx-community/ivrit-ai-whisper-large-v3-turbo-mlx/tree/53ad8c6cd8b32eb0303f093a404ae13c1b1d567f) | Hebrew recognition | 1.614 GB downloaded at preparation |
| [MiLMMT-46-4B, 4-bit MLX](https://huggingface.co/translate-studio/MiLMMT-46-4B-v1.0-4bit-MLX/tree/24877ecba801e4b198a5679445501022682d867c) | Translation | 2.217 GB downloaded at preparation |
| [Silero VAD](https://github.com/snakers4/silero-vad/blob/867c2aa692646a1f1de3e94a15c9dd9f614c0acb/LICENSE) | Speech and silence detection | 2.33 MB in the app, copied to model storage |

Weights have separate terms and are not covered by the code's Apache-2.0 license. See the [third-party inventory](docs/THIRD_PARTY.md). The documented provenance/legal review remains open.

### Controls and storage

**Start recording** opens microphone capture. **Finish recording** waits for admitted audio to finish. Settings control interface language, translation target, audio storage and theme. Exit, closing the last window and Command-Q perform complete shutdown.

Text is stored locally even when original-audio storage is off. Model files, local settings and archives live in the Hebrew Live data folder. No historical models or recordings are automatically removed by this release change. Diagnostics omit conversations, recordings, tokens and personal paths; review them before sharing. See [Privacy](PRIVACY.md).

### Build and limits

The [desktop build guide](docs/DESKTOP_BUILD.md) uses the frozen Python 3.12/Node 24 dependency locks, local Silero model input and source-manifest verification. Models are excluded from source, wheel and sdist.

Intel Macs, Rosetta, older macOS, Linux and CUDA are unsupported. System-audio capture, automatic updates and App Store distribution are not included. Historical tests in [DESKTOP_TEST_REPORT.md](docs/DESKTOP_TEST_REPORT.md) describe older builds and do not establish acceptance results for this DMG.

- [CLI/browser usage](docs/CLI.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Third-party software and model terms](docs/THIRD_PARTY.md)
- [Distribution and readiness](docs/DISTRIBUTION.md)
- [Contributing](CONTRIBUTING.md)
- [Security](SECURITY.md)
- [Support](SUPPORT.md)
