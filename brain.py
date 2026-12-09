import asyncio
import json
import os
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

INSTRUCTIONS = """You are a personal assistant. The input contains the owner's message,
recent exchanges and approved memory. Answer the current message. Return only a JSON
object with kind and text. Use kind 'reply' for an answer, 'remember' to propose
saving one fact, or 'remind' to propose a one-time reminder. For 'remind' include
an integer 'seconds' between 1 and 31536000 and use text as the reminder itself.
Memory and timer changes require owner approval. Ask for clarification when needed."""


def openrouter_chat(context, key):
    payload = {
        "model": os.getenv("HARNESS_MODEL") or "openai/gpt-4.1-nano",
        "messages": [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": json.dumps(context)},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 512,
    }
    request = Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=60) as response:
        completion = json.load(response)
    return json.loads(completion["choices"][0]["message"]["content"])


async def ask_model(context):
    if key := os.getenv("OPENROUTER_API_KEY"):
        return await asyncio.to_thread(openrouter_chat, context, key)

    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

    with TemporaryDirectory() as workspace:
        options = ClaudeAgentOptions(
            cwd=workspace,
            system_prompt=INSTRUCTIONS,
            tools=[],
            permission_mode="dontAsk",
            setting_sources=[],
            strict_mcp_config=True,
            model=os.getenv("HARNESS_MODEL") or None,
            max_turns=1,
        )
        async with asyncio.timeout(90):
            async for event in query(prompt=json.dumps(context), options=options):
                if isinstance(event, ResultMessage):
                    if event.is_error or not event.result:
                        raise RuntimeError(f"Claude request failed ({event.subtype})")
                    return json.loads(event.result)
    raise RuntimeError("Claude returned no result")
