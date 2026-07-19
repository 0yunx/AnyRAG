"""Low-cost provider connectivity probes with sanitized failures."""

from openai import AsyncOpenAI

from backend.health.service import HealthProbeError


class OpenAICompatibleProviderProbe:
    def __init__(self, *, api_key: str, base_url: str, error_code: str) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        self._error_code = error_code

    async def check(self) -> None:
        try:
            await self._client.models.list()
        except Exception as error:
            raise HealthProbeError(
                self._error_code, "Provider connectivity check failed."
            ) from error
