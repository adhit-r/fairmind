"""Known third-party AI services: how they show up as a hostname in proxy logs and as an
application name in a sign-in provider. Static reference data, extended as vendors appear.

category: chat | api | dev | media | meeting | writing | platform | local (runs models on the laptop)
"""

from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Tuple


class Service(NamedTuple):
    key: str
    label: str
    vendor: str
    category: str
    domains: tuple
    app_name: str  # regex matched against a sign-in provider's application name


SERVICES: List[Service] = [
    Service("azure_openai", "Azure OpenAI", "Microsoft", "api", ("openai.azure.com", "services.ai.azure.com", "cognitiveservices.azure.com"), r"\bazure\s+open\s?ai\b"),
    Service("chatgpt", "ChatGPT", "OpenAI", "chat", ("chatgpt.com", "chat.openai.com", "oaiusercontent.com"), r"\bchat\s?gpt\b"),
    Service("openai_api", "OpenAI API", "OpenAI", "api", ("api.openai.com",), r"\bopen\s?ai\b"),
    Service("claude", "Claude", "Anthropic", "chat", ("claude.ai", "claudeusercontent.com"), r"\bclaude\b"),
    Service("anthropic_api", "Anthropic API", "Anthropic", "api", ("api.anthropic.com", "console.anthropic.com"), r"\banthropic\b"),
    Service("gemini", "Gemini", "Google", "chat", ("gemini.google.com", "bard.google.com", "aistudio.google.com"), r"\bgemini\b"),
    Service("gemini_api", "Gemini API", "Google", "api", ("generativelanguage.googleapis.com",), r"(?!)"),
    Service("vertex_api", "Vertex AI API", "Google", "api", ("aiplatform.googleapis.com",), r"\bvertex\s?ai\b"),
    Service("microsoft_copilot", "Microsoft Copilot", "Microsoft", "chat", ("copilot.microsoft.com", "copilot.cloud.microsoft"), r"\bmicrosoft\s+(365\s+)?copilot\b"),
    Service("github_copilot", "GitHub Copilot", "GitHub", "dev", ("githubcopilot.com", "copilot-proxy.githubusercontent.com"), r"\bgithub\s+copilot\b"),
    Service("cursor", "Cursor", "Anysphere", "dev", ("cursor.com", "cursor.sh"), r"^cursor\b|\bcursor\s+(ai|editor|ide)\b"),
    Service("windsurf", "Windsurf", "Windsurf", "dev", ("windsurf.com", "codeium.com"), r"\b(windsurf|codeium)\b"),
    Service("tabnine", "Tabnine", "Tabnine", "dev", ("tabnine.com",), r"\btabnine\b"),
    Service("replit", "Replit", "Replit", "dev", ("replit.com",), r"\breplit\b"),
    Service("lovable", "Lovable", "Lovable", "dev", ("lovable.dev",), r"\blovable\b"),
    Service("v0", "v0", "Vercel", "dev", ("v0.dev", "v0.app"), r"^v0\b"),
    Service("bolt", "Bolt", "StackBlitz", "dev", ("bolt.new",), r"^bolt(\.new)?$"),
    Service("perplexity", "Perplexity", "Perplexity", "chat", ("perplexity.ai",), r"\bperplexity\b"),
    Service("mistral", "Mistral Le Chat", "Mistral AI", "chat", ("chat.mistral.ai", "console.mistral.ai"), r"\bmistral\b"),
    Service("mistral_api", "Mistral API", "Mistral AI", "api", ("api.mistral.ai",), r"(?!)"),
    Service("cohere", "Cohere", "Cohere", "api", ("cohere.com", "cohere.ai"), r"\bcohere\b"),
    Service("deepseek", "DeepSeek", "DeepSeek", "chat", ("deepseek.com",), r"\bdeepseek\b"),
    Service("grok", "Grok", "xAI", "chat", ("grok.com", "x.ai"), r"\bgrok\b|\bx\.?ai\b"),
    Service("meta_ai", "Meta AI", "Meta", "chat", ("meta.ai",), r"\bmeta\s+ai\b"),
    Service("poe", "Poe", "Quora", "chat", ("poe.com",), r"^poe$"),
    Service("character_ai", "Character.AI", "Character.AI", "chat", ("character.ai",), r"\bcharacter\.?ai\b"),
    Service("huggingface", "Hugging Face", "Hugging Face", "platform", ("huggingface.co", "hf.co"), r"\bhugging\s?face\b"),
    Service("groq", "Groq", "Groq", "api", ("groq.com",), r"\bgroq\b"),
    Service("together", "Together AI", "Together AI", "api", ("together.ai", "together.xyz"), r"\btogether\s+ai\b"),
    Service("fireworks", "Fireworks AI", "Fireworks AI", "api", ("fireworks.ai",), r"\bfireworks\s+ai\b"),
    Service("replicate", "Replicate", "Replicate", "api", ("replicate.com",), r"\breplicate\b"),
    Service("openrouter", "OpenRouter", "OpenRouter", "api", ("openrouter.ai",), r"\bopenrouter\b"),
    Service("sarvam", "Sarvam AI", "Sarvam AI", "api", ("sarvam.ai",), r"\bsarvam\b"),
    Service("krutrim", "Krutrim", "Ola", "chat", ("olakrutrim.com", "krutrim.com"), r"\bkrutrim\b"),
    Service("jasper", "Jasper", "Jasper", "writing", ("jasper.ai",), r"\bjasper(\s+ai)?$"),
    Service("copy_ai", "Copy.ai", "Copy.ai", "writing", ("copy.ai",), r"\bcopy\.ai\b"),
    Service("writer", "Writer", "Writer", "writing", ("writer.com",), r"^writer(\.com)?$"),
    Service("grammarly", "Grammarly", "Grammarly", "writing", ("grammarly.com", "grammarly.io"), r"\bgrammarly\b"),
    Service("gamma", "Gamma", "Gamma", "writing", ("gamma.app",), r"^gamma(\.app)?$"),
    Service("otter", "Otter.ai", "Otter.ai", "meeting", ("otter.ai",), r"\botter(\.ai)?\b"),
    Service("fireflies", "Fireflies.ai", "Fireflies.ai", "meeting", ("fireflies.ai",), r"\bfireflies\b"),
    Service("fathom", "Fathom", "Fathom", "meeting", ("fathom.video",), r"^fathom\b"),
    Service("midjourney", "Midjourney", "Midjourney", "media", ("midjourney.com",), r"\bmidjourney\b"),
    Service("runway", "Runway", "Runway", "media", ("runwayml.com",), r"\brunway(ml)?\b"),
    Service("elevenlabs", "ElevenLabs", "ElevenLabs", "media", ("elevenlabs.io",), r"\beleven\s?labs\b"),
    Service("synthesia", "Synthesia", "Synthesia", "media", ("synthesia.io",), r"\bsynthesia\b"),
    Service("ollama", "Ollama", "Ollama", "local", ("ollama.com",), r"\bollama\b"),
    Service("lm_studio", "LM Studio", "Element Labs", "local", ("lmstudio.ai",), r"\blm\s?studio\b"),
]

# How a service shows up as an installed app: exact app names (compared after _app_name) and bundle IDs.
# Exact on purpose: a regex like "gemini" would also match unrelated apps of that name.
APPS: Dict[str, tuple] = {
    "chatgpt": (("chatgpt",), ("com.openai.chat", "com.openai.codex")),
    "claude": (("claude",), ("com.anthropic.claudefordesktop",)),
    "cursor": (("cursor",), ("com.todesktop.230313mzl4w4u92",)),
    "windsurf": (("windsurf",), ("com.exafunction.windsurf",)),
    "perplexity": (("perplexity",), ()),
    "microsoft_copilot": (("microsoft copilot", "copilot"), ()),
    "deepseek": (("deepseek",), ()),
    "ollama": (("ollama",), ("com.electron.ollama",)),
    "lm_studio": (("lm studio",), ("ai.elementlabs.lmstudio",)),
}

_BY_DOMAIN: Dict[str, Service] = {d: s for s in SERVICES for d in s.domains}
_NAME_RES = [(re.compile(s.app_name, re.I), s) for s in SERVICES]


def by_host(host: str) -> Optional[Service]:
    """The service a hostname belongs to: exact domain or any subdomain of it."""
    host = host.lower().strip().rstrip(".")
    parts = host.split(".")
    for i in range(len(parts) - 1):
        hit = _BY_DOMAIN.get(".".join(parts[i:]))
        if hit:
            return hit
    return None


def by_app_name(name: str) -> Optional[Service]:
    """The service a sign-in provider's application name refers to."""
    name = (name or "").strip()
    if not name:
        return None
    for rx, s in _NAME_RES:
        if rx.search(name):
            return s
    return None


# Editor extensions by marketplace ID (VS Code, Cursor, Windsurf share them), for the laptop script and Fleet.
EXTENSIONS: Dict[str, str] = {
    "github.copilot": "github_copilot",
    "github.copilot-chat": "github_copilot",
    "anthropic.claude-code": "claude",
    "openai.chatgpt": "chatgpt",
    "google.geminicodeassist": "gemini",
    "codeium.codeium": "windsurf",
    "tabnine.tabnine-vscode": "tabnine",
}

_BY_KEY: Dict[str, Service] = {s.key: s for s in SERVICES}
_APP_NAMES: Dict[str, Service] = {n: _BY_KEY[k] for k, (names, _) in APPS.items() for n in names}
_BUNDLES: Dict[str, Service] = {b: _BY_KEY[k] for k, (_, bundles) in APPS.items() for b in bundles}
_APP_NOISE = re.compile(r"\.(app|exe)$|\s*\((user|machine|x64|x86|arm64)\)$|\s+(version\s+)?v?\d+(\.\d+)*$")


def _app_name(name: str) -> str:
    """An installed app's display name without .app/.exe, an installer suffix or a trailing version."""
    n = (name or "").strip().lower()
    prev = None
    while n != prev:
        prev, n = n, _APP_NOISE.sub("", n).strip()
    return n


# App names other vendors use too: with a bundle ID, the name counts only under the tool vendor's namespace
# (a budgeting app is also called "Copilot").
_NAME_VENDOR = {"copilot": "com.microsoft."}


def by_installed(name: str, bundle_id: Optional[str] = None) -> Optional[Service]:
    """The service an installed app belongs to, by bundle ID first, then by exact app name."""
    bundle, n = (bundle_id or "").strip().lower(), _app_name(name)
    if bundle in _BUNDLES:
        return _BUNDLES[bundle]
    if bundle and n in _NAME_VENDOR and not bundle.startswith(_NAME_VENDOR[n]):
        return None
    return _APP_NAMES.get(n)


def by_extension_id(ext_id: str) -> Optional[Service]:
    """The service an editor extension belongs to; an ID may carry a version suffix (github.copilot-1.250.0)."""
    i = (ext_id or "").strip().lower()
    i = re.sub(r"-\d+(\.\d+)*(-[a-z0-9-]+)?$", "", i)
    return _BY_KEY.get(EXTENSIONS.get(i, ""))


# Unknown apps: names the catalogue does not know but that look like AI, for the organisation to review.
# Words left out on purpose: "agent" (every endpoint agent), "chat" (messengers), "assistant" (macOS setup tools).
AI_WORD_LIST = "ai|gpt|llms?|llama|copilot|openai|whisper|diffusion|chatbot|genai"
AI_WORDS = rf"(^|[^a-z])({AI_WORD_LIST})([^a-z]|$)|gpt|llm"
_AI_WORDS = re.compile(AI_WORDS, re.I)
_AI_CAMEL = re.compile(r"[a-z0-9]AI(?![a-z])")  # PixAI, ReadAI
# Bundle ID namespaces of a catalogue vendor (with the tool it most likely is), and ai.: a vendor on a .ai domain.
VENDOR_BUNDLES: Dict[str, Optional[str]] = {"com.openai.": "chatgpt", "com.anthropic.": "claude", "com.exafunction.": "windsurf", "ai.": None}


def ai_looking(name: str, bundle_id: Optional[str] = None) -> Optional[Tuple[str, Optional[str]]]:
    """Why an installed app the catalogue does not match looks like AI: (reason, the catalogue service it
    resembles). reason: like (a catalogue tool's name pattern), word (an AI word), vendor (bundle namespace).
    None for everything else, which is never kept."""
    if by_installed(name, bundle_id):
        return None
    n = (name or "").strip()
    s = by_app_name(n)
    if s:
        return "like", s.key
    if _AI_WORDS.search(n) or _AI_CAMEL.search(n):
        return "word", None
    b = (bundle_id or "").strip().lower()
    for prefix, like in VENDOR_BUNDLES.items():
        if b.startswith(prefix):
            return "vendor", like
    return None


def ai_host(host: str) -> bool:
    """An unknown host that looks like AI: on a .ai domain or naming GPT or LLM."""
    h = (host or "").lower().strip().rstrip(".")
    return not by_host(h) and (h.endswith(".ai") or bool(re.search(r"gpt|llm", h)))


def asset_kind(s: Service) -> str:
    """Developer tools are AI-assisted development; raw API traffic means an internal app calls a model."""
    return {"dev": "ai_assisted_dev", "api": "llm_app"}.get(s.category, "ai_service")
