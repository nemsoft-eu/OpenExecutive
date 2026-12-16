"""A picture the person sent, through each OpenAI-format backend.

A screenshot sent in chat is an Anthropic ``image`` block in the user turn.
The translator used to drop it, so the Executive saw only the note naming
the file. It now reaches a model that can see pictures as an ``image_url``
part, and any other model gets a note in its place, whichever caller built
the request (the Executive's loop, the committee's revision, a specialist).
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from openexecutive.providers import openrouter_catalog as catalog
from openexecutive.providers import registry
from openexecutive.providers.feature_gate import PICTURE_OMITTED_NOTE, pictures_as_notes
from openexecutive.providers.openai_compatible import OpenAICompatibleProvider
from openexecutive.providers.openrouter_provider import OpenRouterProvider

_PICTURE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
_URL_PART = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}


@pytest.fixture(autouse=True)
def _reset() -> Any:
    catalog._reset_for_tests()
    registry._reset_for_tests()
    yield
    catalog._reset_for_tests()
    registry._reset_for_tests()


def _user(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {"max_tokens": 8, "messages": [{"role": "user", "content": list(blocks)}]}


def _ok() -> MagicMock:
    fake = MagicMock()
    fake.json.return_value = {
        "id": "x",
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
    }
    fake.raise_for_status = MagicMock()
    return fake


def _sent_body(provider: OpenAICompatibleProvider, model: str, kwargs: dict[str, Any]) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    async def fake_post(url: str, **post_kwargs: Any) -> Any:
        captured.update(post_kwargs.get("json", {}))
        return _ok()

    provider._client.post = AsyncMock(side_effect=fake_post)  # type: ignore[method-assign]
    asyncio.run(provider.messages_create(**dict(kwargs, model=model)))
    return captured


def _openrouter() -> OpenRouterProvider:
    return OpenRouterProvider(api_key="sk-or-test", model_resolver=registry._openrouter_model_resolver)


def test_claude_on_openrouter_sees_the_picture_with_the_words_in_order() -> None:
    body = _sent_body(
        _openrouter(),
        "claude-sonnet-5",
        _user({"type": "text", "text": "last year's bill"}, _PICTURE, {"type": "text", "text": "(Attached files: bill.png)"}),
    )

    content = body["messages"][-1]["content"]
    assert [p.get("type") for p in content] == ["text", "image_url", "text"]
    assert content[1] == _URL_PART


def test_a_model_that_cant_see_pictures_is_told_one_was_there() -> None:
    catalog._loaded_models = ["meta-llama/llama-text-only"]
    catalog._known_ids = frozenset({"meta-llama/llama-text-only"})

    body = _sent_body(_openrouter(), "meta-llama/llama-text-only", _user({"type": "text", "text": "q"}, _PICTURE))

    assert PICTURE_OMITTED_NOTE in str(body["messages"])
    assert "image_url" not in str(body["messages"])


def test_an_unknown_slug_on_a_bare_server_gets_the_note_not_the_picture() -> None:
    bare = OpenAICompatibleProvider(base_url="http://localhost:8000/v1")

    body = _sent_body(bare, "some-unlisted-model", _user(_PICTURE))

    assert body["messages"][-1]["content"] == PICTURE_OMITTED_NOTE


def test_the_note_leaves_the_callers_messages_and_other_turns_alone() -> None:
    kwargs = {
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "q"}, _PICTURE]},
            {"role": "assistant", "content": [{"type": "text", "text": "a"}]},
        ]
    }

    out = pictures_as_notes(kwargs)

    assert out["messages"][0]["content"][1] == {"type": "text", "text": PICTURE_OMITTED_NOTE}
    assert out["messages"][1] is kwargs["messages"][1]
    assert kwargs["messages"][0]["content"][1] is _PICTURE
    assert pictures_as_notes({"messages": [{"role": "user", "content": "hi"}]})["messages"][0]["content"] == "hi"
