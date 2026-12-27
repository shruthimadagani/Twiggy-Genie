"""Streaming client for any OpenAI-compatible chat API (OpenRouter, Groq, Gemini)."""
import asyncio
import json
import os

import httpx2


class LLM:
    def __init__(self):
        self.base = os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
        self.key = os.getenv("LLM_API_KEY", "")
        self.model = os.getenv("LLM_MODEL", "")

    async def stream(self, messages: list, tools: list):
        """Yields ('text', str), then one ('done', {message, usage})."""
        if not self.key or not self.model:
            raise RuntimeError("Set LLM_API_KEY and LLM_MODEL to chat with Genie.")
        body = {"model": self.model, "messages": messages, "tools": tools, "stream": True,
                "temperature": 0, "stream_options": {"include_usage": True}}
        text, calls, usage = "", {}, {}
        try:
            async with httpx2.AsyncClient(timeout=60) as client:
              for attempt in range(3):
                  async with client.stream("POST", f"{self.base}/chat/completions", json=body,
                                           headers={"Authorization": f"Bearer {self.key}"}) as response:
                      if response.status_code in (429, 503) and attempt < 2:  # free tiers rate-limit
                          wait = 5 * 2 ** attempt
                          yield "status", f"The AI service is busy ({response.status_code}). Retrying in {wait}s..."
                          await asyncio.sleep(wait)
                          continue
                      if response.status_code != 200:
                          detail = (await response.aread()).decode(errors="replace")[:300]
                          raise RuntimeError(f"LLM request failed ({response.status_code}): {detail}")
                      async for line in response.aiter_lines():
                          if not line.startswith("data:") or line.endswith("[DONE]"):
                              continue
                          chunk = json.loads(line[5:])
                          usage = chunk.get("usage") or usage
                          for choice in chunk.get("choices", []):
                              delta = choice.get("delta", {})
                              if delta.get("content"):
                                  text += delta["content"]
                                  yield "text", delta["content"]
                              for part in delta.get("tool_calls") or []:
                                  index = part.get("index", len(calls))
                                  if part.get("id") and index in calls and calls[index]["id"] not in ("", part["id"]):
                                      index = max(calls) + 1
                                  call = calls.setdefault(index, {"id": "", "type": "function",
                                                                  "function": {"name": "", "arguments": ""}})
                                  call["id"] = part.get("id") or call["id"]
                                  function = part.get("function", {})
                                  call["function"]["name"] += function.get("name") or ""
                                  call["function"]["arguments"] += function.get("arguments") or ""
                                  for extra in set(part) - {"index", "id", "type", "function"}:
                                      call[extra] = part[extra]  # e.g. Gemini thought signatures
                      break
        except httpx2.HTTPError as e:
            raise RuntimeError(f"Could not reach the AI service ({type(e).__name__}). "
                               "Check your internet connection and LLM_BASE_URL.") from e
        message = {"role": "assistant", "content": text or None}
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
        yield "done", {"message": message, "usage": usage}
