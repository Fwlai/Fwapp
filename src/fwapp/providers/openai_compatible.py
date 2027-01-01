import httpx


class ProviderError(RuntimeError):
    pass


class OpenAICompatibleProvider:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def complete(self, messages: list[dict[str, str]]) -> str:
        if not self.api_key or not self.model:
            raise ProviderError("AI provider is not configured. Set OPENROUTER_API_KEY and AI_MODEL.")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Fwlai/Fwapp",
            "X-Title": "Fwapp",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.9,
            "max_tokens": 1400,
            "reasoning": {"effort": "low", "exclude": True},
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
                if not response.is_success:
                    try:
                        body = response.json()
                        error = body.get("error", {}) if isinstance(body, dict) else {}
                        detail = error.get("message") if isinstance(error, dict) else None
                        code = error.get("code") if isinstance(error, dict) else None
                        if not detail:
                            detail = "No provider error message returned"
                        suffix = f" (code: {code})" if code else ""
                    except ValueError:
                        detail = "Provider returned a non-JSON error response"
                        suffix = ""
                    raise ProviderError(
                        f"OpenRouter returned HTTP {response.status_code}{suffix}: {str(detail)[:800]}"
                    )
                data = response.json()
            return data["choices"][0]["message"]["content"].strip()
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError(f"AI provider request failed: {exc}") from exc
