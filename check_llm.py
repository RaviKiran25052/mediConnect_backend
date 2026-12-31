"""Run: python check_llm.py  - shows why the LLM works or fails."""
import os
import httpx
from dotenv import load_dotenv

load_dotenv()
key = os.getenv("LLM_API_KEY", "").strip()
base = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
print("Key loaded:", bool(key), "| URL:", base, "| Model:", os.getenv("LLM_MODEL"))
r = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=30,
               json={"model": os.getenv("LLM_MODEL"), "messages": [{"role": "user", "content": "Say OK"}]})
print(r.status_code, r.text[:500])
