"""Secrets and deployment values come only from environment variables (.env on the server)."""
import os
from pathlib import Path


def env(name, default=""):
    return os.environ.get(name, default).strip()


DATABASE_URL = env("DATABASE_URL", "sqlite:///./monitor.db")
DATA_DIR = Path(env("DATA_DIR", "./data")).resolve()
MEDIA_DIR = DATA_DIR / "media"
SESSION_DIR = DATA_DIR / "sessions"
EPAPER_DIR = DATA_DIR / "epaper"
for _d in (MEDIA_DIR, SESSION_DIR, EPAPER_DIR):
    _d.mkdir(parents=True, exist_ok=True)

PANEL_PATH = "/" + env("PANEL_PATH", "panel").strip("/")
COOKIE_SECURE = env("COOKIE_SECURE", "1") == "1"
DEMO = env("DEMO", "0") == "1"  # sample news, no outside calls

ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
FILTER_MODEL = env("FILTER_MODEL", "claude-haiku-5-5")
WRITER_MODEL = env("WRITER_MODEL", "claude-sonnet-5-5")

X_BEARER_TOKEN = env("X_BEARER_TOKEN")
YOUTUBE_API_KEY = env("YOUTUBE_API_KEY")
SERPER_API_KEY = env("SERPER_API_KEY")

FACEBOOK_MODE = env("FACEBOOK_MODE", "apify")  # apify | graph
APIFY_TOKEN = env("APIFY_TOKEN")
APIFY_ACTOR = env("APIFY_ACTOR", "apify~facebook-posts-scraper")
META_ACCESS_TOKEN = env("META_ACCESS_TOKEN")
META_GRAPH_VERSION = env("META_GRAPH_VERSION", "v24.0")

# Firebase: the service account file stays on the server; the other four are the
# public client values that the app needs.
FCM_SERVICE_ACCOUNT = env("FCM_SERVICE_ACCOUNT")
FIREBASE_CLIENT = {
    "projectId": env("FIREBASE_PROJECT_ID"),
    "appId": env("FIREBASE_APP_ID"),
    "apiKey": env("FIREBASE_API_KEY"),
    "senderId": env("FIREBASE_SENDER_ID"),
}

# USD prices used only for the spend meter in the panel. Change if a vendor does.
PRICES = {
    "x_post": float(env("PRICE_X_POST", "0.005")),
    "x_user": float(env("PRICE_X_USER", "0.010")),
    "google_search": float(env("PRICE_GOOGLE_SEARCH", "0.001")),
    "facebook_post": float(env("PRICE_FACEBOOK_POST", "0.0025")),
}
MODEL_PRICES = {  # USD per million tokens: input, output
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0),
}
USD_INR = float(env("USD_INR", "93"))
