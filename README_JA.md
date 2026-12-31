<div align="center">

<img src="assets/icons/orcatalk_icon_256.png" width="112" alt="OrcaTalk アイコン" />

# OrcaTalk

**話しかけなくても、向こうから連絡がくる。**<br>
自分のPCで動く、AIキャラクターたちのメッセンジャー。

[![License: MIT](https://img.shields.io/badge/License-MIT-2391a6.svg)](./LICENSE)
![Python](https://img.shields.io/badge/Python-3.10+-17748a.svg)
![LLM](https://img.shields.io/badge/LLM-OpenAI互換API-1d4567.svg)
![Local first](https://img.shields.io/badge/ローカルLLM-対応-10b981.svg)

[English](./README.md) ｜ **日本語**

[クイックスタート](#-クイックスタート) ・ [できること](#-できること) ・ [ワールドを作る](#-自分のワールドを作る) ・ [しくみ](#-しくみ)

<img src="docs/images/demo-ja.gif" width="860" alt="グループで会話したあと、ハルから個人チャットに自発的なメッセージが届くデモ" />

<sub>実際のアプリの画面です。返信は台本どおりに返すデモ用LLMのもので、再生は約1.7倍速。会話の質は使うモデルによって変わります。</sub>

</div>

---

## 🐋 普通のAIチャットと何が違うの？

ふつうのAIチャットは、こちらが送るまで黙っています。OrcaTalkのキャラクターには生活リズムがあって、仲間がいて、昨日の話の続きを自分からしてきます。

| | ふつうのAIチャット | OrcaTalk |
|---|---|---|
| **会話の始まり** | いつも自分から | キャラから急に「ねえ聞いて！」が届く |
| **返信の届き方** | 長文が一気に表示 | 既読 → 入力中… → 短い吹き出しがぽんぽん届く |
| **グループ** | 1対1だけ | キャラ同士が勝手に盛り上がる |
| **記憶** | 部屋ごとに別々 | グループでの話を、個人チャットでも覚えている |
| **データ** | クラウドの中 | ローカルLLMなら、会話は自分のPCの中 |

## ✨ できること

### 💬 キャラから話しかけてくる

曜日と時間帯ごとの活動レベル（`High` / `Medium` / `Low`）に合わせて、キャラが自分からメッセージを送ってきます。平日の昼は控えめ、夜はおしゃべり。もっと話してほしいときは、PCアプリの **おしゃべりブースト** をどうぞ。

### 👥 グループの出来事を、みんなが覚えている

グループで話した内容は個人チャットにも伝わります。上のデモで、ハルがグループで言っていたラテの話を個人チャットで続けているのがそれです。キャラ同士で相談したり、伝言を頼んだりもします。

### 🖥️ PCアプリでもブラウザでも

<img src="docs/images/desktop-ja.png" width="780" alt="OrcaTalkのPCアプリ" />

タスクトレイに常駐するPCネイティブアプリ（PySide6）と、ブラウザで開けるWeb版があります。同じサーバーにつながるので、会話はそのまま同期します。

### 🌐 World Storeからキャラをまるごと追加

<img src="docs/images/world-store-ja.png" width="780" alt="World Store の画面" />

サイドバーの 🌐 から、ワールド・グループ・キャラを検索してワンクリックで追加。アバターも背景知識も一緒に入ります。配布元は [OrcaTalk-worlds](https://github.com/yu7783/OrcaTalk-worlds) です。

### 🧠 小さなGPUでも動かせる工夫

- **Micro Thinking**: 入力の長さに合わせて思考量を30〜500トークンに調整。短い雑談で待たされません。
- **2種類のRAG**: 性格や思い出の `CharacterRAG` と、世界設定やメニューの `DataRAG` を分けて検索し、必要な知識だけをプロンプトに入れます。気に入ったセリフは **＋記憶** でその場で覚えさせられます。
- **KVキャッシュを活かすプロンプト設計**: 作者の環境（GTX 1660 Super / VRAM 6GB）では、26BクラスのMoEモデル（Gemma 4 26B A4B）が **約10 tok/s** で動いています。

<details>
<summary><b>ほかにもこんな機能</b></summary>

- 頼むと、メモや買い物リストをファイル（`.md` / `.txt` / `.csv` / `.json`）で送ってくれる
- 性格・口調・関係性・今の気分・NGルールをGUIから編集
- 活動スケジュールを曜日グループ・時間帯ごとに編集
- キャラごとの通知ミュート、自発メッセージのON/OFF
- 既読待ちを短縮し、生成ログを確認できるデバッグモード

</details>

## 🚀 クイックスタート

**用意するもの**: Python 3.10以上と、LLM（ローカルのGGUFモデル、またはOpenAI互換API）

### 1. ダウンロードして準備

```bash
git clone https://github.com/yu7783/OrcaTalk.git
cd OrcaTalk
pip install -r requirements.txt
```

### 2. 起動する

**🪟 Windows ＋ ローカルLLM（いちばん簡単）**

1. `.gguf` モデルを `models\` に置く
2. [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) の `llama-server.exe` を、付属のDLLごと `tools\llama-cpp\` に置く（PATHが通っていれば不要）
3. 起動。LLMサーバーも一緒に立ち上がります

```bash
python run_pc.py
```

**🐧 Linux / macOS、またはLLMを自分で用意する場合**

LLMサーバーを起動してから、`--no-llm` を付けて起動します。

```bash
python run_pc.py --no-llm
```

**🌍 ブラウザだけで使う場合**

起動したら、同じPCのブラウザで <http://localhost:8000> を開きます。

```bash
python run.py
```

### 3. LLMにつなぐ

初期設定の接続先は `http://localhost:8080/v1` です。ほかを使うときは **設定 → LLM設定** で変えてください。

| バックエンド | Base URL | メモ |
|---|---|---|
| **llama.cpp** | `http://localhost:8080/v1` | 初期設定のまま |
| **Ollama** | `http://localhost:11434/v1` | モデル名の入力が必要 |
| **LM Studio** | `http://localhost:1234/v1` | |
| **クラウドAPI** | 各サービスのURL | APIキーとモデル名を入力。会話はそのサービスに送信されます |

<details>
<summary>llama-server を手動で起動する例</summary>

```bash
llama-server -m models/your-model.gguf --port 8080 -c 8192 -ngl 99 --jinja
```

モデルがVRAMに収まらないときは `-ngl` の数字を減らしてください。Windowsでは `start_llm.bat` がモデルのサイズに合わせて設定を選びます。

</details>

起動すると、オリジナルのサンプルワールド **星見カフェ** の4人がもう待っています。まずは「今夜の天気どう？」と話しかけてみてください ☕

## 📱 スマホから使う

Android用クライアント（Jetpack Compose）では、PCアプリの **スマホ接続・QRコード** から端末をペアリングします。通知からの直接返信に対応し、外出先からは [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) か [Tailscale](https://tailscale.com/) を経由してつながります。

> [!WARNING]
> 現在、Androidソースの一部（`com.orcatalk.app.data` パッケージ）がこのリポジトリに含まれていないため、**このままではビルドできません**。

> [!NOTE]
> - PC以外の端末からの接続には、ペアリングが必要です。Web版にはペアリング画面がないので、サーバーと同じPCのブラウザで使ってください。
> - `cloudflared` が入っているPCで `run_pc.py` を起動すると、外出先用のトンネルが自動で開きます。使わないときは設定でOFFにできます。

## 🎨 自分のワールドを作る

JSONを2つ置くだけで、自分だけのキャラが作れます。

```text
worlds/JA/MyWorld/
├── world.json          # ワールドの情報
├── data_rag/           # みんなが知っている知識（.json / .md / .txt）
└── Luna/
    ├── profile.json    # キャラの性格と口調
    └── avatar.png      # なくてもOK
```

`world.json`

```json
{
  "name": "はじめてのワールド",
  "language": "JA",
  "default_user_name": "あなた"
}
```

`Luna/profile.json`

```json
{
  "name": "ルナ",
  "subtitle": "今日も星がきれいだね",
  "persona": "夜更かし好きな天文部の先輩。",
  "speech_style": "一人称は「わたし」。のんびりしたタメ口。"
}
```

OrcaTalkを起動したまま読み込みます。

```bash
curl -X POST http://localhost:8000/api/worlds/rescan
```

フォルダは好きな深さまで入れ子にできて、上の階層の `data_rag/` は下のキャラ全員に引き継がれます。グループチャット（`group.json`）やキャラ同士の関係は、[星見カフェのサンプル](./examples/JA/StarlightCafe) が参考になります。1キャラだけなら、アプリの **＋** からも作れます。

## 🔧 しくみ

```mermaid
flowchart LR
    PC["🖥️ PCアプリ<br/>PySide6"] <--> HUB
    WEB["🌍 Web / PWA"] <--> HUB
    AND["📱 Android<br/>Jetpack Compose"] <--> HUB
    HUB["🐋 OrcaTalk Hub<br/>FastAPI + WebSocket"] <--> LLM["🧠 LLM<br/>OpenAI互換API"]
    HUB <--> DB[("💾 SQLite<br/>会話・記憶・設定")]
    STORE["🌐 OrcaTalk-worlds"] --> HUB
```

| フォルダ | 中身 |
|---|---|
| `backend/` | 会話エンジン、スケジュール、RAG、ペアリング、API |
| `pc_app/` | PCネイティブアプリ |
| `frontend/` | Web / PWA |
| `android_app/` | Androidアプリ |
| `examples/` | サンプルワールド「星見カフェ」（日本語 / 英語） |

## 🤝 開発に参加する

バグ報告やアイデアは [Issues](https://github.com/yu7783/OrcaTalk/issues) へどうぞ。コードを変えたら、テストを実行してください。

```bash
pip install pytest
python -m pytest -q
```

## 📄 ライセンス

[MIT License](./LICENSE) です。第三者コンポーネントは [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) にまとめています。AIモデルとワールドパックには、それぞれのライセンスが適用されます。
