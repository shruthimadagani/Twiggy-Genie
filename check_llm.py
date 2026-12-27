"""Checks your API key and model, using the same tools Genie sends.   Run: python check_llm.py"""
import asyncio

from genie.agent import tool_specs
from genie.llm import LLM
from twiggy.commerce import Commerce
from twiggy.db import DB
from twiggy.env import load_env
from twiggy.mcp_server import build_mcp


async def main():
    load_env()
    llm = LLM()
    print("Model:", llm.model or "(not set)")
    print("API key:", "found" if llm.key else "NOT FOUND - add it to the .env file and save")
    mcp, _ = build_mcp(Commerce(DB(":memory:")), "http://localhost:8000")
    tools = tool_specs(await mcp.list_tools())
    print("Asking the model (up to a minute)...")
    try:
        async for kind, payload in llm.stream([{"role": "user", "content": "Find me a dosa."}], tools):
            if kind == "status":
                print(payload)
            if kind == "done":
                print("OK: the model answered. Genie should work.")
    except Exception as e:
        print("FAILED:", type(e).__name__, e)


asyncio.run(main())
