import os


def api_url():
    return os.getenv("ICS_API_URL", "").strip()
