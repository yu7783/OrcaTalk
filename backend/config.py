"""Configuration defaults, schedule templates, and dynamic sample world presets."""

from pathlib import Path

from backend.world_loader import load_default_presets

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "orcatalk.db"
FRONTEND_DIR = BASE_DIR / "frontend"
WORLDS_DIR = BASE_DIR / "worlds"
EXAMPLES_DIR = BASE_DIR / "examples"
AVATARS_DIR = BASE_DIR / "assets" / "avatars"

DEFAULT_WORLD_REPO_URL = (
    "https://raw.githubusercontent.com/yu7783/OrcaTalk-worlds/main/manifest.json"
)

DEFAULT_SETTINGS = {
    # LLM / OpenAI-compatible server settings
    "llm_base_url": "http://localhost:8080/v1",
    "llm_api_key": "sk-local",
    "llm_model": "",
    "temperature": 0.85,
    "min_p": 0.05,
    "repeat_penalty": 1.05,
    "presence_penalty": 0.35,
    "top_p": 0.95,
    "top_k": 64,
    "max_tokens": 256,
    "history_limit": 20,
    "llm_disable_thinking": False,
    "micro_thinking_enabled": True,
    "micro_thinking_min_budget": 30,
    "micro_thinking_max_budget": 500,
    "llm_cache_prompt": True,
    "llm_timeout_seconds": 300,
    # Dual RAG settings (CharacterRAG + DataRAG)
    "rag_enabled": True,
    "data_rag_enabled": True,
    "rag_top_k": 2,
    "rag_min_score": 0.18,
    "rag_use_embeddings": False,
    "rag_embedding_model": "",
    "share_group_memory_to_solo": True,
    # Recall older chats beyond history_limit (backend/long_memory.py)
    "memory_recall_enabled": True,
    # Let the LLM condense old chats into fading notes while idle (backend/memory_summary.py)
    "memory_summary_enabled": True,
    # World Pack Repository
    "world_repo_url": DEFAULT_WORLD_REPO_URL,
    # Safe text attachments
    "attachments_enabled": True,
    "attachment_max_chars": 3000,
    # Cross-character social consultation & relay
    "cross_char_interaction_enabled": True,
    "social_callback_delay_seconds": 45,
    "proactive_cross_char_prob": 0.25,
    # Realism / schedule / proactive settings
    "rally_window_minutes": 10,
    "proactive_enabled": True,
    "proactive_check_interval_seconds": 30,
    "proactive_check_interval_minutes": 0.5,
    "proactive_cooldown_minutes": 90,
    "proactive_prob_high": 0.04,
    "proactive_prob_medium": 0.015,
    "proactive_prob_low": 0.005,
    "proactive_followup_min_minutes": 360,
    "proactive_followup_max_minutes": 4320,
    "proactive_followup_prob": 0.18,
    "proactive_casual_chat_prob": 0.25,
    "proactive_free_topic_prob": 0.70,
    # Autonomous group banter settings
    "group_proactive_cooldown_minutes": 20,
    "group_proactive_max_unanswered": 5,
    "group_proactive_prob_mult": 2.2,
    "group_proactive_slot_weight": 0.45,
    "group_aftertalk_enabled": True,
    "group_aftertalk_prob": 0.65,
    "group_aftertalk_delay_seconds": 18,
    # Talkative boost mode settings
    "boost_until": "",
    "boost_character_id": None,
    "boost_interval_minutes": 1.0,
    "boost_cooldown_minutes": 1.5,
    "boost_probability": 0.92,
    "boost_max_unanswered": 4,
    # Remote access & pairing security
    "require_auth_remote": True,
    "remote_public_url": "",
    "auto_start_tunnel": True,
    "cloudflare_tunnel_token": "",
    "keep_pc_awake_remote": True,
    # Debug settings
    "debug_fast_mode": False,
    "debug_time_override": "",
}

# Logical day runs from 05:00 to 29:00 (05:00 next morning)
# so 00:00-05:00 maps naturally to the previous day's late-night rule.
DEFAULT_SCHEDULE = {
    "weekday": [
        {
            "start": "05:00",
            "end": "07:00",
            "level": "High",
            "label": "平日早朝",
            "context": "平日の早朝。出発前の挨拶や体調・持ち物の気遣いをする時間帯。",
        },
        {
            "start": "07:00",
            "end": "16:30",
            "level": "Low",
            "label": "平日日中",
            "context": "平日の日中。お互いに仕事や学校・活動中なので控えめで、返信も少し遅れがち。",
        },
        {
            "start": "16:30",
            "end": "23:00",
            "level": "High",
            "label": "平日夕方〜夜",
            "context": "平日の夕方〜夜。一日の労い（「お疲れ様」など）やメインの雑談を楽しむ時間帯。",
        },
        {
            "start": "23:00",
            "end": "29:00",
            "level": "Medium",
            "label": "平日深夜",
            "context": "平日の深夜。相手の夜更かしを少し心配しつつ、落ち着いたトーンで静かに雑談する時間帯。",
        },
    ],
    "saturday": [
        {
            "start": "05:00",
            "end": "07:00",
            "level": "High",
            "label": "土曜早朝",
            "context": "土曜日の早朝。週末の始まりに気分よく挨拶する時間帯。",
        },
        {
            "start": "07:00",
            "end": "13:00",
            "level": "Low",
            "label": "土曜午前",
            "context": "土曜日の午前中。休日らしくゆっくり自分の時間を過ごしている時間帯。",
        },
        {
            "start": "13:00",
            "end": "23:00",
            "level": "High",
            "label": "土曜午後〜夜",
            "context": "土曜日の午後〜夜。休日気分でリラックスしてたっぷり雑談できる時間帯。",
        },
        {
            "start": "23:00",
            "end": "29:00",
            "level": "High",
            "label": "土曜深夜",
            "context": "土曜の深夜。翌日が日曜日なので、少し夜更かししてもOKなリラックスモード。",
        },
    ],
    "sunday": [
        {
            "start": "05:00",
            "end": "07:00",
            "level": "Medium",
            "label": "日曜早朝",
            "context": "日曜日の早朝。静かな休日の朝の空気感。",
        },
        {
            "start": "07:00",
            "end": "24:00",
            "level": "High",
            "label": "日曜日中〜夜",
            "context": "日曜日の日中〜夜。休日を満喫しつつ、夜になるにつれ少し翌週を意識し始める時間帯。",
        },
        {
            "start": "24:00",
            "end": "29:00",
            "level": "Low",
            "label": "日曜深夜（月曜未明）",
            "context": "日曜深夜（月曜の未明）。翌朝が月曜日なので睡眠優先。無理せず早く寝るよう優しく促す時間帯。",
        },
    ],
}

DEFAULT_TOPIC_SEEDS = {
    "early_morning": [
        "今日のスケジュールや待ち合わせ時間の事前確認",
        "出かける前に確認しておきたい大事な連絡事項や頼み事",
        "昨日話していた作業や提出物の段取り確認",
    ],
    "daytime": [
        "今進めている作業で判断に迷っていることの相談",
        "次の予定までに確認しておきたい書類・連絡事項の照会",
        "ちょっとした頼み事や忘れ物の確認連絡",
    ],
    "evening": [
        "今日の作業や用事の進捗報告と相談",
        "明日以降の予定調整や準備についての確認",
        "気になっていた件について意見をもらいたい相談",
    ],
    "late_night": [
        "翌日の朝一で確認が必要な急ぎ目の連絡事項",
        "今日中に終わらせたい相談事や予定の最終確認",
    ],
    "weekend": [
        "休日のうちに合わせておきたい予定や買い出しの相談",
        "今取り組んでいることについて意見が欲しい相談",
        "次に会う時の持ち物や段取りについての確認",
    ],
    "sunday_late_night": [
        "明日の週明けに向けた予定確認と事前連絡",
        "月曜朝までに確認しておきたい引き継ぎ事項の連絡",
    ],
}

_LOADED_CHARS, _LOADED_GROUPS, DEFAULT_WORLD_SOCIAL = load_default_presets(BASE_DIR)

if _LOADED_CHARS:
    PRESET_CHARACTERS = _LOADED_CHARS
    PRESET_GROUPS = _LOADED_GROUPS
    DEFAULT_CHARACTER = dict(_LOADED_CHARS[0]["character"])
    DEFAULT_LORE_ENTRIES = list(_LOADED_CHARS[0].get("lore", []))
else:
    DEFAULT_CHARACTER = {
        "name": "Minato",
        "subtitle": "Ready to chat anytime.",
        "avatar_text": "M",
        "avatar_color": "#2563EB",
        "avatar_image": "",
        "user_name": "あなた",
        "group_tag": "友だち",
        "is_favorite": True,
        "is_muted": False,
        "proactive_enabled": True,
        "persona": "親しみやすく誠実なAIチャットパートナー。日常の雑談から作業の相談まで自然な会話を行う。",
        "speech_style": "落ち着いた親しみやすい口調で、1〜3吹き出しに分けて自然に返信する。",
        "ng_rules": "ト書きや行動描写（*笑う*など）は書かず、会話の台詞のみを返すこと。",
        "author_note": "",
        "relationship_stage": "気心の知れたパートナー",
        "current_mood": "落ち着いている",
        "current_scenario": "日常のチャット",
        "example_dialogues": [],
        "topic_seeds": ["最近の出来事や気になっていることの雑談"],
    }
    DEFAULT_LORE_ENTRIES = []
    PRESET_CHARACTERS = [{"character": DEFAULT_CHARACTER, "lore": DEFAULT_LORE_ENTRIES}]
    PRESET_GROUPS = []
