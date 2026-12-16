"""Serial model calls, recording service costs without headers or credentials."""

import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Event, Thread
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from backend import models

GENERATION = {
    "temperature": 0,
    "max_tokens": 4096,
    "chat_template_kwargs": {"enable_thinking": False},
}


def append(path, row):
    with path.open("a", encoding="utf8") as f:
        print(json.dumps(row, ensure_ascii=False), file=f)


def local_origin(url):
    u = urlsplit(url)
    if (
        u.scheme not in ("http", "https")
        or u.username is not None
        or u.hostname not in ("127.0.0.1", "localhost", "::1")
    ):
        raise ValueError("P1 仅可连接回环地址上的项目模型端点")
    return f"{u.scheme}://{u.netloc}"


def probe(client):
    origins = {
        "qwen": local_origin(os.getenv("QWEN4_BASE_URL", "http://127.0.0.1:8082/v1")),
        "decider": local_origin(
            os.getenv("DECIDER_URL", "http://127.0.0.1:8084/v1/decisions")
        ),
    }
    info = dict(
        models.model_config(),
        generation=GENERATION,
        started=datetime.now(timezone.utc).isoformat(),
    )
    for name, origin in origins.items():
        try:
            response = client.get(origin + "/health", timeout=5)
            response.raise_for_status()
            data = response.json()
            info[name] = {
                k: data[k]
                for k in (
                    "status",
                    "model",
                    "revision",
                    "dtype",
                    "cuda",
                    "devices",
                    "loaded",
                )
                if k in data
            }
        except (ValueError, httpx.HTTPError, TypeError):
            info[name] = None
            continue
        if data.get("model") and data["model"] != info[name + "_model"]:
            raise ValueError(f"{name} 端点报告的模型与配置不符")
    return origins["qwen"], info


@contextmanager
def monitor(origin, folder, clock):
    """Sample the Qwen service host. This does not measure individual process energy."""
    done = Event()
    path = folder / "hardware.jsonl"

    def sample(client, phase):
        record = {"phase": phase}
        try:
            r = client.get(origin + "/metrics", timeout=3)
            r.raise_for_status()
            data = r.json()
            hw = data["hardware"]
            record.update(
                server_time=data["time"],
                cpu_pct=hw["cpu"],
                ram_bytes=hw["ram_used"],
                gpus=[
                    {
                        k: gpu[k]
                        for k in (
                            "index",
                            "name",
                            "mem_used",
                            "mem_total",
                            "util",
                            "power",
                        )
                    }
                    for gpu in hw["gpus"]
                ],
            )
        except (ValueError, KeyError, TypeError, httpx.HTTPError) as e:
            record["error"] = type(e).__name__
        append(path, dict(record, at=perf_counter() - clock))
        return "error" not in record

    def poll(client):
        while not done.wait(0.75):
            sample(client, "run")

    with models.model_client(trust_env=False) as client:
        if not sample(client, "before"):
            yield
            return
        worker = Thread(target=poll, args=(client,), daemon=True)
        worker.start()
        try:
            yield
        finally:
            done.set()
            worker.join()
            sample(client, "after")


class Recorder:
    """Adapter around the existing model contracts. Retain each attempt, even on retry."""

    def __init__(self, client, folder, clock, budget=None, *, generation=GENERATION):
        self.client, self.folder, self.clock = client, folder, clock
        self.remaining = budget
        self.history = []
        self.generation = generation

    def post(self, url, **kwargs):
        local_origin(url)
        if self.log["stage"] == "qwen" and "response_format" not in kwargs["json"]:
            kwargs["json"].update(self.generation)
        if self.log["stage"] == "qwen" and "response_format" in kwargs["json"]:
            self.log["thinking"] = kwargs["json"]["chat_template_kwargs"][
                "enable_thinking"
            ]
        r = self.client.post(url, **kwargs)
        self.log.update(status=r.status_code, bytes=len(r.content))
        if r.is_success:
            data = r.json()
            if not isinstance(data, dict):
                raise ValueError("invalid response")
            self.log.update(usage=data.get("usage"), timings=data.get("timings"))
            if self.log["stage"] == "qwen":
                self.log["model"] = data.get("model")
                if data.get("model") and data["model"] != kwargs["json"]["model"]:
                    raise ValueError("unexpected model")
                choices = data.get("choices")
                if (
                    isinstance(choices, list)
                    and choices
                    and isinstance(choices[0], dict)
                ):
                    self.log["finish"] = data["choices"][0].get("finish_reason")
                    if (
                        self.log["finish"] == "length"
                        and "response_format" not in kwargs["json"]
                    ):
                        raise ValueError("truncated")
        return r

    def call(self, stage, source, batch, count, chars, invoke):
        retry_reason = None
        for attempt in range(2):
            if self.remaining == 0:
                return None
            if self.remaining is not None:
                self.remaining -= 1
            start = perf_counter()
            self.log = {
                "stage": stage,
                "source": source,
                "batch": batch,
                "count": count,
                "chars": chars,
                "attempt": attempt + 1,
                "at": start - self.clock,
            }
            if retry_reason is not None:
                self.log["retry_reason"] = retry_reason
            result = None
            retry = True
            try:
                value = invoke(self)
                self.log["returned"] = len(
                    value["relations"]
                    if isinstance(value, dict) and "relations" in value
                    else value
                )
                result = value
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                self.log["error"] = getattr(
                    exc, "code", type(exc.__cause__ or exc).__name__
                )
                retry_reason = self.log["error"]
                retry = getattr(exc, "retry", True)
            self.log["seconds"] = perf_counter() - start
            append(self.folder / "requests.jsonl", self.log)
            self.history.append(self.log)
            if (
                result is not None
                or not retry
                or self.log.get("status") in (400, 401, 403, 404, 422)
            ):
                return result
        return None
