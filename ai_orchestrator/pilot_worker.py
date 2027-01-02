"""Outbound-only pilot. No CRM credentials or inbound ports required."""
import argparse
import getpass
import time
from urllib.parse import urlsplit

import requests
from pydantic_ai import Agent, ToolOutput
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

from .agent_pilot import MODELS


def lookup():
    """Show banker details or current designation."""
    return "lookup"


def count_deals():
    """Count how many deals are linked to the contact."""
    return "count_deals"


def history():
    """List deals or show deal history."""
    return "history"


def research():
    """Search public sources for employment evidence."""
    return "research"


def preview():
    """Preview a requested designation change."""
    return "preview"


def build_router(model):
    provider = OpenAIProvider(base_url="http://127.0.0.1:11434/v1", api_key="local")
    return Agent(
        OpenAIChatModel(model, provider=provider),
        output_type=[ToolOutput(f) for f in (lookup, count_deals, history, research, preview)],
        instructions="Select one tool for the request. No arguments. No explanation.",
        model_settings={"temperature": 0, "timeout": 35, "max_tokens": 80,
                        "extra_body": {"reasoning_effort": "none"}},
        retries=0,
    )


def route(agent, prompt):
    return agent.run_sync(prompt, usage_limits=UsageLimits(request_limit=1)).output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="Railway backend HTTPS origin")
    parser.add_argument("--model", choices=MODELS, default="qwen2.5:1.5b")
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if not url.hostname or url.username or url.path not in ("", "/") or url.query or url.fragment:
        parser.error("Use a bare backend origin")
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname == "127.0.0.1"):
        parser.error("HTTPS required outside loopback")
    agent = build_router(args.model)
    key = getpass.getpass("Pairing token from Django pilot page: ").strip()
    if not key:
        parser.error("Pairing token required")
    print("Polling for masked pilot requests. Ctrl-C to disconnect.")
    data = {}
    while True:
        try:
            response = requests.post(
                args.origin.rstrip("/") + "/agent-pilot/worker/",
                json=data, headers={"Authorization": "Bearer " + key},
                timeout=12, allow_redirects=False,
            )
            if response.status_code in (401, 403, 404):
                raise SystemExit("Pairing inactive. Generate a fresh token.")
            if response.status_code != 200:
                time.sleep(5)
                continue
            job = response.json()
            data = {}
            if not job:
                time.sleep(3)
                continue
            try:
                result = route(agent, job["prompt"])
            except Exception as exc:
                print("Local inference failed:", type(exc).__name__)
                result = "unavailable"
            data = {"id": job["id"], "action": result, "model": args.model}
        except (requests.RequestException, ValueError):
            time.sleep(5)


if __name__ == "__main__":
    main()
