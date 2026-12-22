"""Two explicit transports: Hermes provider adapters or direct Chat Completions."""

from __future__ import annotations

import json
import os
import sys
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import panel


def bootstrap(config):
    if all(row["provider"] == "compatible" for row in config["seats"].values()):
        return
    root = panel.hermes_root()
    if root:
        sys.path.insert(0, str(root))
    try:
        import hermes_bootstrap  # noqa: F401 - may relaunch with Hermes Python
        from hermes_cli.env_loader import load_hermes_dotenv

        load_hermes_dotenv(hermes_home=panel.HOME)
    except ImportError:
        raise ValueError(
            "Native providers require Hermes Agent Python. See references/setup.md."
        ) from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_model(row, reported):
    if not isinstance(reported, str) or reported not in [row["model"], *row["aliases"]]:
        raise ValueError("unexpected model")


def compatible(row, messages, limit):
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if row.get("key_env"):
        key = os.getenv(row["key_env"])
        if not key:
            raise ValueError("missing endpoint credential")
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(
        dict(model=row["model"], messages=messages, max_tokens=limit, stream=False), ensure_ascii=False
    ).encode()
    req = Request(row["base_url"] + "/chat/completions", data=data, headers=headers, method="POST")
    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=120) as response:
        raw = response.read(2_097_153)
    if len(raw) > 2_097_152:
        raise ValueError("oversized provider response")
    result = json.loads(raw)
    choice = result["choices"][0]
    message = choice["message"]
    if (
        choice.get("finish_reason") != "stop"
        or message.get("tool_calls")
        or message.get("function_call")
        or message.get("refusal")
    ):
        raise ValueError("incomplete or non-text reply")
    return result.get("model"), message.get("content")


class Live:
    def __init__(self, config, brief, public_text):
        self.config = config
        self.limit = 4096 if brief else 8192
        self.public_text = public_text
        self.clients = {}
        self.api = None

    def prepare(self, todo):
        for slot in todo:
            row = self.config["seats"][slot]
            if slot in self.clients:
                continue
            if row["provider"] == "compatible":
                if row.get("key_env") and not os.getenv(row["key_env"]):
                    raise ValueError(f"{slot}: missing endpoint credential; run doctor")
                continue
            from agent import auxiliary_client

            self.api = auxiliary_client
            client, model = self.api.resolve_provider_client(
                provider=row["provider"], model=row["model"]
            )
            if client is None or model != row["model"]:
                raise ValueError(f"{slot}: provider or exact model unavailable")
            self.clients[slot] = client

    def native(self, slot, row, messages):
        client = self.clients[slot]
        api = self.api
        kwargs = api._build_call_kwargs(
            row["provider"], row["model"], messages, timeout=120, max_tokens=self.limit
        )
        if row["stream"]:
            stream = client.chat.completions.create(**kwargs, stream=True)
            reply = api._aggregate_chat_stream(stream, total_ceiling=130)
        else:
            reply = client.chat.completions.create(**kwargs)
        reply = api._validate_llm_response(
            reply, task="council", provider=row["provider"], base_url=None, client=client
        )
        choice = reply.choices[0]
        if choice.finish_reason != "stop" or any(
            getattr(choice.message, k, None) for k in ("tool_calls", "function_call", "refusal")
        ):
            raise ValueError("incomplete or non-text reply")
        return reply.model, choice.message.content

    def __call__(self, slot, messages):
        row = self.config["seats"][slot]
        if row["provider"] == "compatible":
            reported, text = compatible(row, messages, self.limit)
        else:
            reported, text = self.native(slot, row, messages)
        check_model(row, reported)
        return dict(reported=reported, text=self.public_text(text))
