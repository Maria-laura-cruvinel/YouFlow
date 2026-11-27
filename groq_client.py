"""configuração e transporte do Groq, usados exclusivamente pelo backend."""

import os
import re
from math import isfinite
from pathlib import Path

from groq import APIConnectionError, APIStatusError, APITimeoutError, DefaultHttpxClient
from groq import Groq as GroqSDK

DEFAULT_MODEL = "openai/gpt-oss-20b"
API = "https://api.groq.com"


def load_local_env(path=Path(__file__).with_name(".env")):
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?(GROQ_[A-Z_]+|YOUFLOW_PUBLIC)\s*=\s*(.*?)\s*", line)
            if match:
                os.environ.setdefault(match[1], match[2].strip("'\""))


def scrub(value):
    value = re.sub(r"(?i)\b(?:gsk_[a-z0-9_-]+|bearer\s+[a-z0-9._-]+)", "[credencial removida]", value)
    key = os.environ.get("GROQ_API_KEY")
    return value.replace(key, "[credencial removida]") if key else value


class GroqError(Exception):
    def __init__(self, code, retryable=False, retry_after=None):
        super().__init__(code)
        self.retryable = retryable
        self.retry_after = retry_after


class Groq:
    def __init__(self):
        self.model = os.environ.get("GROQ_MODEL", DEFAULT_MODEL)
        key = os.environ.get("GROQ_API_KEY", "").strip()
        self.enabled = os.environ.get("GROQ_ENABLED", "true").lower() == "true" and bool(key)
        self._client = GroqSDK(api_key=key, base_url=API, timeout=15, max_retries=0,
                               http_client=DefaultHttpxClient(follow_redirects=False)) if self.enabled else None

    def complete(self, messages, *, max_completion_tokens=2048, **options):
        if not self.enabled:
            raise GroqError("Groq desabilitado ou sem credencial")
        try:
            completion = self._client.chat.completions.create(
                messages=messages, model=self.model, temperature=.7,
                max_completion_tokens=max_completion_tokens, **options,
            )
            return completion.model_dump()
        except APIStatusError as error:
            status = error.status_code
            retry_after = None
            if status == 429:
                try:
                    delay = float(error.response.headers.get("retry-after", ""))
                    if isfinite(delay) and delay >= 0:
                        retry_after = delay
                except ValueError:
                    pass
            raise GroqError(f"Groq HTTP {status}", status == 429 or 500 <= status < 600, retry_after) from None
        except APITimeoutError:
            raise GroqError("Tempo limite excedido", True) from None
        except APIConnectionError:
            raise GroqError("Conexão com Groq indisponível", True) from None
        except ValueError:
            raise GroqError("Resposta Groq inválida") from None


def probe():
    load_local_env()
    client = Groq()
    if not client.enabled:
        print("Groq desabilitado ou sem credencial")
        return 2
    try:
        client.complete([{"role": "user", "content": "Responda apenas OK."}], max_completion_tokens=128)
    except GroqError as error:
        print(str(error))
        return 1
    print("Modelo disponível e requisição de teste concluída")
    return 0


if __name__ == "__main__":
    raise SystemExit(probe())
