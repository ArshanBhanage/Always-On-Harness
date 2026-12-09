import asyncio
import json
import os
from tempfile import TemporaryDirectory

INSTRUCTIONS = """You are a personal assistant. The input contains the owner's message,
recent exchanges and approved memory. Answer the current message. Return only a JSON
object with kind and text. Use kind 'reply' for an answer, 'remember' to propose
saving one fact, or 'remind' to propose a one-time reminder. For 'remind' include
an integer 'seconds' between 1 and 31536000 and use text as the reminder itself.
Memory and timer changes require owner approval. Ask for clarification when needed."""


async def ask_claude(context):
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

    with TemporaryDirectory() as workspace:
        env = {}
        model = os.getenv("HARNESS_MODEL") or None
        if key := os.getenv("OPENROUTER_API_KEY"):
            env = {
                "ANTHROPIC_BASE_URL": "https://openrouter.ai/api",
                "ANTHROPIC_AUTH_TOKEN": key,
                "ANTHROPIC_API_KEY": "",
                "CLAUDE_CODE_OAUTH_TOKEN": "",
                "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
            }
            model = model or "openai/gpt-4.1-nano"
        options = ClaudeAgentOptions(
            env=env,
            cwd=workspace,
            system_prompt=INSTRUCTIONS,
            tools=[],
            permission_mode="dontAsk",
            setting_sources=[],
            strict_mcp_config=True,
            model=model,
            max_turns=1,
        )
        async with asyncio.timeout(90):
            async for event in query(prompt=json.dumps(context), options=options):
                if isinstance(event, ResultMessage):
                    if event.is_error or not event.result:
                        raise RuntimeError(f"Claude request failed ({event.subtype})")
                    return json.loads(event.result)
    raise RuntimeError("Claude returned no result")
