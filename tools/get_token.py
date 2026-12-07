import argparse
import asyncio
import getpass
import os
from pathlib import Path
from patchright.async_api import async_playwright

PORTAL_URL = "https://portal.ut.edu.vn/"


def resolve_credentials() -> tuple[str, str]:
    username = os.getenv("UTH_PORTAL_USER", "").strip()
    if not username:
        username = input("MSSV: ").strip()

    password = os.getenv("UTH_PORTAL_PASS", "")
    if not password:
        password = getpass.getpass("Mat khau Portal: ")

    if not username or not password:
        raise ValueError("MSSV and password are required.")

    return username, password


async def fetch_portal_token(username: str, password: str, timeout_seconds: int = 20) -> str:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()

        try:
            await page.goto(PORTAL_URL, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_selector('input[type="text"]', timeout=15000)
            await page.fill('input[type="text"]', username)
            await page.fill('input[type="password"]', password)
            await page.wait_for_timeout(5000)
            await page.click('button:has-text("ĐĂNG NHẬP")')

            raw_token = None
            for _ in range(timeout_seconds):
                await page.wait_for_timeout(1000)
                raw_token = await page.evaluate("() => localStorage.getItem('account')")
                if raw_token:
                    break

            if not raw_token:
                raise RuntimeError("Failed to obtain token from localStorage['account'].")

            return str(raw_token).strip().strip('"')
        finally:
            await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract a UTH Portal JWT token locally via Patchright.")
    parser.add_argument("--output", "-o", default="", help="Optional path to save the extracted token.")
    args = parser.parse_args()

    username, password = resolve_credentials()
    token = asyncio.run(fetch_portal_token(username, password))

    if args.output:
        Path(args.output).write_text(token, encoding="utf-8")
        print(f"Token saved to {args.output}")

    print(f"/settoken {token}")


if __name__ == "__main__":
    main()
