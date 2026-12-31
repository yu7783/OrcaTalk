<div align="center">

<img src="assets/icons/orcatalk_icon_256.png" width="112" alt="OrcaTalk icon" />

# OrcaTalk

**AI characters who text you first.**<br>
A self-hosted messenger where your characters have schedules, friends and shared memories.

[![License: MIT](https://img.shields.io/badge/License-MIT-2391a6.svg)](./LICENSE)
![Python](https://img.shields.io/badge/Python-3.10+-17748a.svg)
![LLM](https://img.shields.io/badge/LLM-OpenAI--compatible-1d4567.svg)
![Local first](https://img.shields.io/badge/Local_LLMs-supported-10b981.svg)

**English** ｜ [日本語](./README_JA.md)

[Quick start](#-quick-start) · [Features](#-features) · [Build a world](#-build-your-own-world) · [How it works](#-how-it-works)

<img src="docs/images/demo-en.gif" width="860" alt="After a group chat, Haru sends an unprompted message in a private chat" />

<sub>Recorded in the real app, played at about 1.7x speed. Replies come from a scripted demo LLM; actual quality depends on the model you use.</sub>

</div>

---

## 🐋 How is this different from a chatbot?

A chatbot stays silent until you type. OrcaTalk characters keep their own hours, talk to each other, and come back to yesterday's conversation on their own.

| | Typical AI chat | OrcaTalk |
|---|---|---|
| **Who starts** | Always you | A character pings you with "Guess what!" |
| **How replies arrive** | One wall of text | Read → typing… → a few short bubbles |
| **Groups** | One-on-one only | Characters banter with each other |
| **Memory** | Locked to each chat | What happened in the group comes up in private chats |
| **Your data** | In the cloud | On your PC, when you use a local LLM |

## ✨ Features

### 💬 They message you first

Characters reach out based on an activity schedule (`High` / `Medium` / `Low`) that follows the day of the week and time of day: quiet on weekday afternoons, chatty at night. Want more? Turn on **Talkative Boost** in the desktop app.

### 👥 The group remembers

What is said in a group chat carries over to private chats. In the demo above, Haru brings up the latte they mentioned in the group. Characters also ask each other for advice and pass messages along.

### 🖥️ Desktop app or browser

<img src="docs/images/desktop-en.png" width="780" alt="OrcaTalk desktop app" />

Use the native desktop app (PySide6), which lives in your system tray, or open the web version in a browser. Both connect to the same server, so your chats stay in sync.

### 🌐 Add whole casts from the World Store

<img src="docs/images/world-store-en.png" width="780" alt="World Store" />

Click 🌐 in the sidebar to search for worlds, groups or single characters and add them in one click, avatars and background knowledge included. Packs come from [OrcaTalk-worlds](https://github.com/yu7783/OrcaTalk-worlds).

### 🧠 Built for modest GPUs

- **Micro Thinking** scales the reasoning budget from 30 to 500 tokens with the length of your message, so small talk stays quick.
- **Dual RAG** searches `CharacterRAG` (personality, memories) and `DataRAG` (world lore, menus) separately and adds only what is relevant. Click **＋記憶** (remember) on a message to save it as a memory.
- **KV-cache-friendly prompts**: on the author's GTX 1660 Super (6 GB VRAM), a 26B-class MoE model (Gemma 4 26B A4B) runs at **about 10 tok/s**.

<details>
<summary><b>More features</b></summary>

- Ask for a memo or shopping list and get it as a file (`.md` / `.txt` / `.csv` / `.json`)
- Edit personality, speech style, relationship, current mood and off-limits rules in the GUI
- Edit the activity schedule by day group and time of day
- Mute notifications or turn off proactive messages per character
- A debug mode with shorter waits and generation logs

</details>

## 🚀 Quick start

**You need** Python 3.10+ and an LLM (a local GGUF model or any OpenAI-compatible API).

> [!NOTE]
> The app's interface is currently in Japanese, and the Japanese sample world loads on first launch. To chat in English, click 🌐, set the language filter to `EN`, and add **Starlight Café**.

### 1. Install

```bash
git clone https://github.com/yu7783/OrcaTalk.git
cd OrcaTalk
pip install -r requirements.txt
```

### 2. Launch

**🪟 Windows + local LLM (easiest)**

1. Put a `.gguf` model in `models\`
2. Put `llama-server.exe` from [llama.cpp](https://github.com/ggml-org/llama.cpp/releases), with its DLLs, in `tools\llama-cpp\` (not needed if it is on your PATH)
3. Launch. The LLM server starts along with the app

```bash
python run_pc.py
```

**🐧 Linux / macOS, or if you run your own LLM server**

Start your LLM server, then launch with `--no-llm`.

```bash
python run_pc.py --no-llm
```

**🌍 Browser only**

Once it is running, open <http://localhost:8000> on the same PC.

```bash
python run.py
```

### 3. Connect your LLM

OrcaTalk looks for `http://localhost:8080/v1` by default. To use something else, change it in **Settings (設定) → LLM設定**.

| Backend | Base URL | Notes |
|---|---|---|
| **llama.cpp** | `http://localhost:8080/v1` | Works with the defaults |
| **Ollama** | `http://localhost:11434/v1` | Enter a model name |
| **LM Studio** | `http://localhost:1234/v1` | |
| **Cloud APIs** | Your provider's URL | Enter an API key and model name. Chats are sent to that provider |

<details>
<summary>Starting llama-server by hand</summary>

```bash
llama-server -m models/your-model.gguf --port 8080 -c 8192 -ngl 99 --jinja
```

Lower `-ngl` if the model does not fit in your VRAM. On Windows, `start_llm.bat` picks settings based on the model size.

</details>

The four staff members of the original sample world, **Starlight Café**, are ready to chat. Try asking how the sky looks tonight ☕

## 📱 On your phone

The Android client (Jetpack Compose) pairs with your PC through a QR code in the desktop app (**スマホ接続・QRコード**). You can reply straight from notifications, and connect away from home through [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) or [Tailscale](https://tailscale.com/).

> [!WARNING]
> Part of the Android source (the `com.orcatalk.app.data` package) is currently missing from this repository, so **the app cannot be built as is**.

> [!NOTE]
> - Devices other than the host PC must be paired. The web version has no pairing screen, so use it in a browser on the PC running the server.
> - If `cloudflared` is installed, `run_pc.py` opens a remote-access tunnel automatically. You can turn this off in the settings.

## 🎨 Build your own world

Two small JSON files are enough for your first character.

```text
worlds/EN/MyWorld/
├── world.json          # About the world
├── data_rag/           # Knowledge everyone shares (.json / .md / .txt)
└── Luna/
    ├── profile.json    # Personality and speech style
    └── avatar.png      # Optional
```

`world.json`

```json
{
  "name": "My First World",
  "language": "EN",
  "default_user_name": "You"
}
```

`Luna/profile.json`

```json
{
  "name": "Luna",
  "subtitle": "The stars are lovely tonight",
  "persona": "A night owl who runs the astronomy club.",
  "speech_style": "Speaks casual English in a relaxed, dreamy tone."
}
```

Load it while OrcaTalk is running:

```bash
curl -X POST http://localhost:8000/api/worlds/rescan
```

Folders can be nested as deep as you like, and every character inherits the `data_rag/` folders above it. For group chats (`group.json`) and relationships between characters, see the [Starlight Café sample](./examples/EN/StarlightCafe). For a single character, you can also use **＋** in the app.

## 🔧 How it works

```mermaid
flowchart LR
    PC["🖥️ Desktop app<br/>PySide6"] <--> HUB
    WEB["🌍 Web / PWA"] <--> HUB
    AND["📱 Android<br/>Jetpack Compose"] <--> HUB
    HUB["🐋 OrcaTalk Hub<br/>FastAPI + WebSocket"] <--> LLM["🧠 LLM<br/>OpenAI-compatible API"]
    HUB <--> DB[("💾 SQLite<br/>chats, memories, settings")]
    STORE["🌐 OrcaTalk-worlds"] --> HUB
```

| Folder | What's inside |
|---|---|
| `backend/` | Chat engine, schedule, RAG, pairing, API |
| `pc_app/` | Native desktop app |
| `frontend/` | Web / PWA |
| `android_app/` | Android app |
| `examples/` | Starlight Café sample world (Japanese / English) |

## 🤝 Contributing

Bug reports and ideas are welcome in [Issues](https://github.com/yu7783/OrcaTalk/issues). If you change code, please run the tests:

```bash
pip install pytest
python -m pytest -q
```

## 📄 License

[MIT](./LICENSE). Third-party components are listed in [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md). AI models and World Packs come with their own licenses.
