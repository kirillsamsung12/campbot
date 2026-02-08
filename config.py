"""
Конфигурация бота: константы, веса скоринга, списки моделей.
"""
import re

# ─────────────────────────────────────────────────────────────
# Модели Ollama (от лучшей к быстрой)
# ─────────────────────────────────────────────────────────────
OLLAMA_MODELS = [
    "qwen3:235b-a22b",
    "deepseek-r1:70b",
    "llama3.3:70b",
    "qwen3:32b",
    "deepseek-v3.2",
]

# ─────────────────────────────────────────────────────────────
# Лимиты Ollama API
# ─────────────────────────────────────────────────────────────
OLLAMA_MAX_4H = 300
OLLAMA_WIN_4H = 4 * 3600

OLLAMA_MAX_5D = 950
OLLAMA_WIN_5D = 5 * 24 * 3600

# ─────────────────────────────────────────────────────────────
# Telegram
# ─────────────────────────────────────────────────────────────
TG_MESSAGE_LIMIT = 4096

# ─────────────────────────────────────────────────────────────
# Возрастные группы
# ─────────────────────────────────────────────────────────────
AGE_GROUPS = {
    "junior": {"label": "6–8 лет", "min": 6, "max": 8},
    "middle": {"label": "9–13 лет", "min": 9, "max": 13},
    "senior": {"label": "14–17 лет", "min": 14, "max": 17},
}

# ─────────────────────────────────────────────────────────────
# Маппинг мест
# ─────────────────────────────────────────────────────────────
PLACE_MAP = {
    "room": ["indoor", "small_space"],
    "hall": ["indoor", "hall"],
    "outdoor": ["outdoor"],
    "bus": ["bus"],
}

# ─────────────────────────────────────────────────────────────
# Блоки: code → label
# ─────────────────────────────────────────────────────────────
BLOCK_LABELS = {
    "tactile": "Тактильный контакт",
    "intro_primary": "Первичное знакомство",
    "intro_fix": "Закрепление знакомства",
    "intro_deep": "Углубление знакомства",
    "team": "Командообразование",
    "leader": "Выявление лидера",
    "mixer": "Миксер",
    "mixer_focus": "Миксер на внимательность",
    "prank": "Розыгрыш",
    "calm": "Снятие напряжения",
    "hall": "Игры с залом",
    "bus": "Игры в автобусе",
    "energizer": "Энерджайзер",
}

# Маппинг original_block → code
BLOCK_CODE_MAP = {
    # Тактильный контакт
    "Игры на тактильный контакт": "tactile",
    
    # Знакомство
    "Игры на первичное знакомство": "intro_primary",
    "Игры на закрепление знакомства": "intro_fix",
    "Игры на углубление знакомства": "intro_deep",
    
    # Командообразование
    "Игры на командообразование": "team",
    "Игры на выявление лидера": "leader",
    
    # Миксеры
    "Игры «Миксеры»": "mixer",
    "Миксеры": "mixer",
    "Миксеры на внимательность": "mixer_focus",
    "Миксеры-розыгрыши": "prank",
    
    # Снятие напряжения
    "Игры на снятие эмоционального напряжения": "calm",
    "Игры на снятие напряжения": "calm",
    
    # Места
    "Игры с залом": "hall",
    "Игры в автобусе": "bus",
    
    # Сквозняки
    "Сквозняки": "energizer",
}

# Маппинг mood_category → code
MOOD_TO_BLOCK = {
    "Icebreaking": "intro_primary",
    "Teambuilding": "team",
    "Energizer": "energizer",
    "Calming": "calm",
    "Leadership": "leader",
    "Fun": "mixer",
}

# ─────────────────────────────────────────────────────────────
# Веса скоринга
# ─────────────────────────────────────────────────────────────
SCORE_WEIGHTS = {
    # Блок
    "block_exact": 30,
    "block_related": 15,
    
    # Место
    "place_exact": 10,
    "place_compatible": 5,
    
    # Возраст
    "age_exact": 20,
    "age_compatible": 10,
    
    # Энергия
    "energy_match": 8,
    "energy_mismatch": -5,
    
    # Шум
    "noise_match": 8,
    "noise_quiet_violation": -20,
    
    # Реквизит
    "props_no_required": 5,
    "props_required_but_none": -15,
    
    # Время
    "duration_fit": 6,
    "duration_too_long": -10,
    
    # Контакт
    "contact_match": 5,
    "contact_high_unwanted": -15,
    
    # Ключевые слова
    "keyword_match": 3,
}

# ─────────────────────────────────────────────────────────────
# Регулярки для парсинга
# ─────────────────────────────────────────────────────────────
RE_AGE_RANGE = re.compile(
    r"\b([6-9]|1[0-7])\s*[-–—]\s*([6-9]|1[0-7])\s*(?:лет|г(?:ода|од)?)?\b",
    re.IGNORECASE
)

RE_AGE_SINGLE = re.compile(r"\b([6-9]|1[0-7])\s*лет\b", re.IGNORECASE)

RE_TIME_MINUTES = re.compile(r"\b(\d{1,2})\s*(?:мин|минут)", re.IGNORECASE)

# Контакт в тексте
RE_NO_CONTACT = re.compile(
    r"(без\s+контакт|бесконтактн|не\s+касаться|не\s+трогать)",
    re.IGNORECASE
)

RE_HIGH_CONTACT = re.compile(
    r"(тактил|обнимашк|контакт\w*\s+игр|телесн)",
    re.IGNORECASE
)

# Нормализация ключей BLOCK_CODE_MAP (важно для get_block_code)
BLOCK_CODE_MAP = {k.lower().strip(): v for k, v in BLOCK_CODE_MAP.items()}

# --- normalize BLOCK_CODE_MAP keys (важно: get_block_code ищет по lower()) ---
BLOCK_CODE_MAP = {k.lower().strip(): v for k, v in BLOCK_CODE_MAP.items()}

# важно: data_store.get_block_code() ищет original_block.lower().strip()
BLOCK_CODE_MAP = {k.lower().strip(): v for k, v in BLOCK_CODE_MAP.items()}

# важно: data_store.get_block_code() ищет original_block.lower().strip()
BLOCK_CODE_MAP = {k.lower().strip(): v for k, v in BLOCK_CODE_MAP.items()}
