# OrcaTalk — Autonomous Multi-Agent AI Messenger Engine

[日本語版 README はこちら (README_JA.md)](./README_JA.md)

**OrcaTalk** is an open-source, self-hosted autonomous AI messenger engine for PC (PySide6 native desktop), Web/PWA, and Android (Jetpack Compose). Built around local and OpenAI-compatible LLMs, it turns static prompt-response chat into a living messenger where AI characters talk proactively, share memories across rooms, and reply with realistic timing.

---

## Key Features

- **Autonomous Multi-Agent Chat (Proactive & Boost Mode)**
  - Characters initiate conversations on their own based on a weekday/weekend time-of-day activity schedule (`High` / `Medium` / `Low` firing probabilities) and inter-character group banter.
  - Includes a manual **Talkative Boost** mode for rapid-fire testing or lively group conversations.
- **Cross-Room Memory Sync**
  - Events, consultations, and topics from **Group Chats** propagate in real time to **1-on-1 Solo Chats** (and vice versa via social relay events), so characters naturally remember what happened in the group room.
- **Realistic Messenger UX**
  - Single LLM turns are streamed and split into discrete **multi-bubble messages** with natural read-receipt lag, reading pauses, and per-bubble typing indicator delays.
- **Dual RAG Architecture (`CharacterRAG` + `DataRAG`)**
  - Separates **`CharacterRAG`** (personality, speech quirks, personal memories) from **`DataRAG`** (world lore, locations, menus, shared facts) inherited recursively from World Packs and queried autonomously via hybrid lexical/n-gram + optional dense embeddings.
- **Micro Thinking Technology**
  - Dynamically scales `thinking_budget` (**30–500 tokens**) in proportion to the user's input length, while stripping `<think>` / `<thought>` blocks on the fly and discarding reasoning tokens before saving history—preserving both fast response times and multi-turn consistency without context bloat.
- **Low-VRAM Friendly**
  - Designed with KV-cache-friendly static prefixes and compact context fitting so 26B-class MoE models (such as **Gemma 4 26B A4B**) run at practical speeds (**~10 tok/s**) even on **6 GB VRAM** GPUs (e.g., GTX 1660 Super) via `llama.cpp`.

### More on Web and Desktop
Open them from the **Tools** menu in the sidebar, unless noted otherwise.

- **Message search**: type in the sidebar search box to look through every conversation, then jump to the message in its context.
- **Backup & export**: save all characters, conversations and attachments as one ZIP and restore it later. API keys, tunnel tokens and paired devices are never included, and the current data is set aside in `data/backups/` before a restore. Single conversations export as HTML or text.
- **Character Studio**: create worlds, characters, groups and knowledge without editing files, try a conversation that leaves no history, and share the result as a World Pack ZIP.
- **Statistics**: messages and characters per day, active hours, streaks, a ranking of characters and a yearly review.
- **Read aloud**: 🔊 on a message reads it, or let new messages be read automatically, with a voice, pitch and speed per character. Uses the voices installed on the device by default.
- **Stamps & reactions**: twelve original stamps and six reactions. Characters use them too (this can be switched off in **Settings → Schedule**), and they notice your reactions in their next reply.

---

## Repository Architecture

OrcaTalk separates the engine from community/custom character packs:

1. **`OrcaTalk`** (this repository): Core engine, Web/PWA, PC native app, Android client, and an original bundled sample world (**Starlight Café**, `examples/JA` & `examples/EN`).
2. **[`OrcaTalk-worlds`](https://github.com/yu7783/OrcaTalk-worlds)**: Dedicated World Pack repository with recursive multi-tier folders (`JA/`, `EN/`, `world.json`, `data_rag/`, `group.json`, `profile.json`) and an auto-generated `manifest.json`.

### Built-in World Pack Auto-Installer
Click the **🌐 (World Store)** button in the Web UI or Desktop App sidebar to search worlds, groups, or individual characters from `OrcaTalk-worlds` (or any custom `manifest.json` URL) and install them—including avatars and Dual RAG knowledge—in one click.

---

## Quick Start

### 1. Install Python Dependencies

```bash
pip install -r requirements.txt
```

### 2. Start an OpenAI-Compatible LLM Backend

OrcaTalk works with any OpenAI-compatible `/v1/chat/completions` endpoint:

- **`llama.cpp` (`llama-server`)** — Recommended for Low-VRAM / MoE setups:
  ```bash
  llama-server -m models/your-model.gguf --port 8080 -c 8192 -ngl 99 --jinja
  ```
  *(On Windows, you can also use `start_llm.bat` / `start_llm.ps1`.)*
- **Ollama**:
  Set LLM Base URL to `http://localhost:11434/v1` and set your model name in **Settings → LLM**.
- **vLLM / LM Studio / Cloud OpenAI-compatible APIs**:
  Configure `llm_base_url`, `llm_api_key`, and `llm_model` in Settings.

### 3. Launch OrcaTalk

- **PC Native Desktop App + Hub Server (Recommended)**:
  ```bash
  python run_pc.py
  ```
- **Headless Hub Server + Web/PWA Only**:
  ```bash
  python run.py
  ```
  Then open `http://localhost:8000` in your browser.

---

## World Pack Folder Format (Multi-Tier Recursive)

Both `examples/` and `worlds/` support arbitrary category nesting under `world.json`:

```text
{lang}/{WorldName}/
├── world.json                  # World metadata, default_user_name, social graph
├── data_rag/                   # Shared DataRAG entries (.json / .md / .txt)
└── ... (any nested categories) .../
    └── {GroupName}/
        ├── group.json          # Group chat definition & member_names
        ├── avatar.png
        └── {CharacterName}/
            ├── profile.json    # Character persona, speech_style, CharacterRAG lore
            ├── avatar.png
            └── character_rag/  # Optional extra CharacterRAG files
```

---

## Running Tests

```bash
pip install pytest
python -m pytest -q
```

---

## License

MIT License — see [LICENSE](./LICENSE). Third-party components are listed in [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
