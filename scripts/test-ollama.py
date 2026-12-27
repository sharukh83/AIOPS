import os
import sys
import httpx

from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")

OLLAMA_URL = os.getenv(
    "OLLAMA_URL",
    "http://127.0.0.1:11434"
)

MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")

try:
    print("Connecting to Ollama:", OLLAMA_URL)

    response = httpx.get(
        f"{OLLAMA_URL}/api/tags",
        timeout=30
    )

    response.raise_for_status()

    models = [
        model["name"]
        for model in response.json().get("models", [])
    ]

    print("Available models:", models)

    if MODEL not in models:
        print(f"Configured model {MODEL} is unavailable.")
        print("Update OLLAMA_MODEL in aiops/.env")
        sys.exit(1)

    print("Using model:", MODEL)
    print("Sending test request...")

    payload = {
        "model": MODEL,
        "stream": False,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a Senior Kubernetes SRE. "
                    "Provide evidence-based troubleshooting. "
                    "Do not invent operational facts."
                )
            },
            {
                "role": "user",
                "content": (
                    "How would you investigate a Kubernetes "
                    "pod in CrashLoopBackOff? Explain using "
                    "mitigate, stabilize and prevent."
                )
            }
        ],
        "options": {
            "temperature": 0.1,
            "num_ctx": 4096,
            "num_predict": 512
        },
        "keep_alive": "5m"
    }

    response = httpx.post(
        f"{OLLAMA_URL}/api/chat",
        json=payload,
        timeout=300
    )

    response.raise_for_status()

    print("\n========== AI RESPONSE ==========\n")

    print(response.json()["message"]["content"])

    print("\nOllama connectivity test PASSED.")

except httpx.HTTPError as error:
    print("Ollama connection failed:", error)
    sys.exit(1)
