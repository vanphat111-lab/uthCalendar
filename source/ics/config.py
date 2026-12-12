import os


def api_url():
    return os.getenv("CALDERA_API_URL", "").strip()
