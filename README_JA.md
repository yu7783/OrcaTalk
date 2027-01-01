# OrcaTalk — 自律型マルチエージェントAIメッセンジャーエンジン

[English README](./README.md)

**OrcaTalk** は、ローカルLLMやOpenAI互換APIと連携し、キャラクターとリアルタイムのメッセンジャー体験ができるオープンソースの自律型AIチャットエンジンです（PCネイティブアプリ / Web・PWA / Androidネイティブアプリ対応）。

---

## 主な特徴

- **Autonomous Multi-Agent Chat（自律対話＆おしゃべりモード）**
  - 曜日・時間帯（`High` / `Medium` / `Low`）に応じた自然な発火率変動により、キャラクターから自発的にメッセージが届きます。グループチャット内のキャラ同士の掛け合いにも対応し、手動で発火頻度を上げる **おしゃべりブーストモード** も搭載。
- **Cross-Room Memory Sync（ルーム間記憶伝播）**
  - グループチャットでの会話や出来事がリアルタイムに個人チャットへ共有され、別ルームでも話題を自然に覚えています（キャラ間の相談リレー機能付き）。
- **Realistic Messenger UX**
  - 1回の生成を自然な **マルチバブル（複数吹き出し）** に分割し、既読ラグ・閲覧ウェイト・タイピングアニメーションを伴って順次配信します。
- **長期記憶（RPAC方式）**
  - ふつうのキャラは人間のように忘れます。会話が止まっている間に、古い会話をLLMが「メモ → まとめ → あなたの人物像と二人の関係」へ段々に要約し、古いことほどぼやけます。昔の話題を出すと原文も検索して思い出し、見つからないときは「見つからない」とキャラに伝えて作り話を防ぎます。
  - **完全記憶**のキャラ（どのキャラでも可。設定画面で選ぶ、`profile.json` に `"memory_mode": "perfect"` と書く、または人格の説明に書けば自動判定）は要約を一切せず、発言の原文を日時や言葉づかいまで正確に引用します。会話が止まっている間にLLMが付けるのは、別の言い方で聞かれても原文を探し出すための索引（表には出ない見出し語）だけです。会話履歴を消すと記憶からも消えます。コンテキストは8K以上を推奨（特にグループ）。
- **Dual RAG Architecture（デュアルRAG構造）**
  - 人格・口調・個人記憶を担う **`CharacterRAG`** と、ワールド設定・店舗メニュー・共有知識を担う **`DataRAG`** を明確に分離。多階層ワールドディレクトリから `data_rag/` を自動継承し、ハイブリッド検索（日本語N-gram＋キーワード＋任意Embedding）で参照します。
- **Micro Thinking Technology**
  - ユーザー入力の文字数に比例して `thinking_budget`（**30〜500 tokens**）を動的にスケーリング。ストリーミング中に思考ブロック（`<think>` / `<thought>` 等）を除去し、会話履歴には残さず破棄することで、応答速度と文脈整合性を両立します。
- **Low-VRAM Friendly**
  - KVキャッシュ効率を最大化する静的プレフィックス設計により、26BクラスのMoEモデル（例: **Gemma 4 26B A4B**）と組み合わせることで、**VRAM 6GB環境（GTX 1660 Super 等）でも実用速度（約10 tok/s）** で動作します。

---

## 2リポジトリ構成とワールド自動インストーラー

1. **`OrcaTalk`（本リポジトリ）**: エンジン本体、PC/Web/Androidクライアント、完全オリジナルサンプル「星見カフェ（Starlight Café）」を同梱。
2. **[`OrcaTalk-worlds`](https://github.com/yu7783/OrcaTalk-worlds)**: 外部ワールド・キャラクターパック専用リポジトリ。

Web画面やPCアプリのサイドバーにある **🌐 ボタン** から、`OrcaTalk-worlds` の `manifest.json` を読み込んで作品名・キャラ名・タグで検索し、ワンクリックでローカルへ追加できます。

---

## セットアップ手順

### 1. Pythonパッケージのインストール

```bash
pip install -r requirements.txt
```

### 2. LLMサーバーの起動（OpenAI互換API）

- **`llama.cpp` (`llama-server`)**:
  ```bash
  llama-server -m models/your-model.gguf --port 8080 -c 8192 -ngl 99 --jinja
  ```
- **Ollama / LM Studio / その他OpenAI互換API**:
  アプリ内の **設定 → LLM設定** から Base URL（例: `http://localhost:11434/v1`）とモデル名を設定してください。

### 3. アプリの起動

- **PCネイティブアプリ＋ハブサーバー同時起動**:
  ```bash
  python run_pc.py
  ```
- **Web/PWA ハブサーバー単体起動**:
  ```bash
  python run.py
  ```
  起動後、ブラウザで `http://localhost:8000` にアクセスしてください。

---

## テスト実行

```bash
pip install pytest
python -m pytest -q
```

---

## ライセンス

MIT License — [LICENSE](./LICENSE) を参照してください。第三者コンポーネントの一覧は [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) にあります。
