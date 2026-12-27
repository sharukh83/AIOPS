import os
import re
import json
import httpx
import time
import argparse

from pathlib import Path
from datetime import datetime, timezone
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")

LOKI_URL = os.getenv(
    "LOKI_URL",
    "http://127.0.0.1:3100"
).rstrip("/")

NAMESPACE = os.getenv(
    "K8S_NAMESPACE",
    "logistics-dev"
)

ERROR_PATTERN = (
    "(?i)error|exception|fatal|panic|"
    "failed|timeout|connection refused|"
    "outofmemory|oomkilled"
)


def redact(text):

    text = re.sub(
        r'(?i)(password|passwd|token|api[_-]?key|secret)'
        r'(["\']?\s*[:=]\s*["\']?)'
        r'([^"\s\',}]+)',
        r'\1\2[REDACTED]',
        text
    )

    text = re.sub(
        r'(?i)Bearer\s+[A-Za-z0-9._-]+',
        'Bearer [REDACTED]',
        text
    )

    return text


def validate_name(value):

    if not re.fullmatch(
        r"[a-z0-9][a-z0-9.-]*",
        value
    ):
        raise ValueError(
            f"Invalid resource name: {value}"
        )


def query_loki(query, minutes=30, limit=20):

    end = time.time_ns()
    start = end - minutes * 60 * 1_000_000_000

    try:

        response = httpx.get(
            f"{LOKI_URL}/loki/api/v1/query_range",
            params={
                "query": query,
                "start": str(start),
                "end": str(end),
                "limit": limit,
                "direction": "backward"
            },
            timeout=30
        )

        response.raise_for_status()

        payload = response.json()

        if payload.get("status") != "success":
            return {
                "status": "error",
                "query": query,
                "message": "Loki query failed"
            }

        entries = []

        for stream in payload.get(
            "data", {}
        ).get("result", []):

            labels = stream.get("stream", {})

            for timestamp, message in stream.get(
                "values", []
            ):

                timestamp_utc = datetime.fromtimestamp(
                    int(timestamp) / 1_000_000_000,
                    tz=timezone.utc
                ).isoformat()

                entries.append({
                    "timestamp": timestamp_utc,
                    "pod": labels.get("pod", ""),
                    "container": labels.get("container", ""),
                    "app": labels.get("app", ""),
                    "message": redact(message)[:500]
                })

        entries.sort(
            key=lambda entry: entry["timestamp"],
            reverse=True
        )

        return {
            "status": "success" if entries else "no_data",
            "query": query,
            "window_minutes": minutes,
            "sample_count": len(entries),
            "possibly_truncated": len(entries) >= limit,
            "logs": entries[:limit]
        }

    except Exception as error:

        return {
            "status": "error",
            "query": query,
            "message": redact(str(error))
        }


def collect_logs(
    namespace,
    name="",
    kind="deployment",
    minutes=30
):

    validate_name(namespace)

    if namespace != NAMESPACE:
        raise ValueError("Namespace not allowed")

    if not 1 <= minutes <= 120:
        raise ValueError("Invalid time window")

    selector = f'namespace="{namespace}"'

    if name:

        validate_name(name)

        if kind == "pod":

            selector += f',pod="{name}"'

        elif kind == "deployment":

            selector += f',app="{name}"'

        else:

            raise ValueError(
                "Unsupported resource kind"
            )

    selector = "{" + selector + "}"

    error_query = (
        selector
        + " |~ "
        + json.dumps(ERROR_PATTERN)
    )

    print("[Loki] Collecting error logs")

    error_logs = query_loki(
        error_query,
        minutes=minutes,
        limit=20
    )

    print("[Loki] Collecting recent logs")

    recent_logs = query_loki(
        selector,
        minutes=minutes,
        limit=10
    )

    return {
        "namespace": namespace,
        "resource": name or namespace,
        "kind": kind,
        "error_logs": error_logs,
        "recent_logs": recent_logs,
        "note": (
            "Log samples are bounded and historical. "
            "No matching logs do not prove a healthy workload."
        )
    }


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--namespace",
        default=NAMESPACE
    )

    parser.add_argument(
        "--kind",
        choices=["pod", "deployment"],
        default="deployment"
    )

    parser.add_argument(
        "--name",
        default=""
    )

    parser.add_argument(
        "--minutes",
        type=int,
        default=30
    )

    args = parser.parse_args()

    result = collect_logs(
        args.namespace,
        args.name,
        args.kind,
        args.minutes
    )

    print(json.dumps(result, indent=2))
