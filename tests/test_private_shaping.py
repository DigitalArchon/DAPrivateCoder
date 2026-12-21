"""How much each private model reasons: the body Tinfoil's router is sent for each model family and
each level the user may choose, as NanoGPT's proxy shapes it and by SealedLore's rules
(llm/private_mode.py shape_body)."""

import pytest

from daprivatecoder.llm.private_mode import KIMI_MAX_TOKENS, KIMI_MAX_TOKENS_AT_MAX, shape_body

from test_private_mode import LISTED, Relay

LEVELS = [None, "none", "minimal", "low", "medium", "high", "xhigh", "max"]
SAMPLING = {"temperature": 0.3, "top_p": 0.9, "frequency_penalty": 0.1, "presence_penalty": 0.1, "seed": 7}


def shaped(model: str, upstream: str, effort: str | None, messages=None, **params) -> dict:
    params = {**SAMPLING, **params, **({"reasoning_effort": effort} if effort is not None else {})}
    return shape_body(model, upstream, messages or [{"role": "user", "content": "x"}], None, "s", params)


# ------------------------------------------------------------------ per family and level

GLM = {None: None, "none": "low", "minimal": "low", "low": "low", "medium": "high", "high": "high",
       "xhigh": "max", "max": "max"}


@pytest.mark.parametrize("effort", LEVELS)
def test_glm_always_reasons_at_the_level_asked_and_the_least_for_none(effort):
    """GLM-5.x can't be kept from reasoning (thinking false was ignored, live): thinking always on, the level at
    the top level, low for "none" (sent as it was, it reasoned at its default, max), never more than asked."""
    body = shaped("private/glm-5-3", "glm-5-3", effort)
    assert body["chat_template_kwargs"] == {"thinking": True}
    assert body.get("reasoning_effort") == GLM[effort]
    assert body["temperature"] == 0.3                           # its sampling is the one asked for


@pytest.mark.parametrize("effort", LEVELS)
@pytest.mark.parametrize("upstream", ["kimi-k3", "kimi-k3-1-pro"])
def test_kimi_reasons_at_the_level_asked_with_its_own_sampling_and_the_proxys_allowance(upstream, effort):
    body = shaped(f"private/{upstream}", upstream, effort, n=2, logit_bias={"1": 1})
    assert body.get("reasoning_effort") == GLM[effort]
    assert "chat_template_kwargs" not in body
    for field in ("temperature", "top_p", "frequency_penalty", "presence_penalty", "n", "logit_bias"):
        assert field not in body, field
    assert body["seed"] == 7
    # 65,536 at max, and sent no level (its own default is max, as the proxy takes it); 16,384 otherwise
    assert body["max_tokens"] == (KIMI_MAX_TOKENS_AT_MAX if GLM[effort] in (None, "max") else KIMI_MAX_TOKENS)
    assert shaped(f"private/{upstream}", upstream, effort, max_tokens=900)["max_tokens"] == 900


DEEPSEEK = {None: {"thinking": False}, "none": {"thinking": False},
            "minimal": {"thinking": True, "reasoning_effort": "low"}, "low": {"thinking": True, "reasoning_effort": "low"},
            "medium": {"thinking": True, "reasoning_effort": "high"}, "high": {"thinking": True, "reasoning_effort": "xhigh"},
            "xhigh": {"thinking": True, "reasoning_effort": "xhigh"}, "max": {"thinking": True, "reasoning_effort": "xhigh"}}


@pytest.mark.parametrize("effort", LEVELS)
def test_deepseek_thinks_in_its_template_only_when_reasoning_is_asked(effort):
    """Its template doesn't think by default, and a top-level level alone left it so: thinking and its level go
    in the template, and nothing about it at the top level."""
    body = shaped("private/deepseek-v4-1-flash", "deepseek-v4-1-flash", effort)
    assert body["chat_template_kwargs"] == DEEPSEEK[effort]
    assert "reasoning_effort" not in body and "thinking" not in body


DEEPSEEK_1214 = {**DEEPSEEK, "high": {"thinking": True, "reasoning_effort": "high"},
                 "max": {"thinking": True, "reasoning_effort": "max"}}


@pytest.mark.parametrize("effort", LEVELS)
def test_deepseek_v4_1_flash_1214_takes_high_and_max_as_given(effort):
    """Proxy 0.2.35's rule for that upstream exactly (normalizeDeepSeekV4ReasoningEffort): high and max go
    as given; low, medium and xhigh as for the other DeepSeek models; thinking as for them. (DA Toolkit's
    test, b025597.)"""
    body = shaped("private/deepseek-v4-1-flash-1214", "deepseek-v4-1-flash-1214", effort)
    assert body["chat_template_kwargs"] == DEEPSEEK_1214[effort]
    assert "reasoning_effort" not in body and "thinking" not in body
    # an upstream it is only the start of isn't it
    other = shaped("private/deepseek-v4-1-flash-12140", "deepseek-v4-1-flash-12140", effort)
    assert other["chat_template_kwargs"] == DEEPSEEK[effort]
    # and the DeepSeek V4.1 Flash before it keeps its own: high and max are its xhigh
    if effort in ("high", "max"):
        assert shaped("private/deepseek-v4-1-flash", "deepseek-v4-1-flash", effort)["chat_template_kwargs"] == {
            "thinking": True, "reasoning_effort": "xhigh"}


def test_a_deepseek_thinking_model_thinks_whatever_level_is_given():
    body = shaped("private/deepseek-v4-1-flash:thinking", "deepseek-v4-1-flash", None)
    assert body["chat_template_kwargs"] == {"thinking": True}


@pytest.mark.parametrize("effort", LEVELS)
def test_gemma_thinks_for_its_thinking_model_or_above_low(effort):
    """The two private Gemma models are one upstream model: they were sent alike."""
    plain = shaped("private/gemma4-31b", "gemma4-31b", effort)
    thinking = shaped("private/gemma4-31b:thinking", "gemma4-31b", effort)
    assert plain["chat_template_kwargs"] == {"enable_thinking": effort in ("medium", "high", "xhigh", "max")}
    assert thinking["chat_template_kwargs"] == {"enable_thinking": True}
    for body in (plain, thinking):
        assert "reasoning_effort" not in body and "thinking" not in body


@pytest.mark.parametrize("effort", LEVELS)
def test_inkling_reasons_only_as_asked_and_not_at_all_unasked(effort):
    """Proxy 0.2.32 (inklingReasoning.js), by SealedLore's rule: "none" when not reasoning, "none" or no level
    asked; a level it names as asked. Nothing about reasoning or thinking beside it."""
    body = shaped("private/inkling-2-small", "inkling-2-small", effort)
    assert body["chat_template_kwargs"] == {"reasoning_effort": effort or "none"}
    assert "reasoning_effort" not in body and body["temperature"] == 0.3


def test_inkling_takes_its_own_levels_and_high_for_one_it_doesnt_name():
    assert shaped("private/inkling-2-small", "inkling-2-small", " LOW ")["chat_template_kwargs"] == {"reasoning_effort": "low"}
    assert shaped("private/inkling-2-small", "inkling-2-small", "auto")["chat_template_kwargs"] == {"reasoning_effort": "auto"}
    assert shaped("private/inkling-2-small", "inkling-2-small", "extreme")["chat_template_kwargs"] == {"reasoning_effort": "high"}


@pytest.mark.parametrize("upstream", ["gpt-oss-120b", "llama3-3-70b"])
def test_any_other_family_is_sent_as_it_was(upstream):
    body = shaped(f"private/{upstream}", upstream, "medium")
    assert body["reasoning_effort"] == "medium" and body["temperature"] == 0.3
    assert "chat_template_kwargs" not in body and "max_tokens" not in body


# ------------------------------------------------------------------ the reasoning kept in the history

HISTORY = [
    {"role": "user", "content": "disk full?"},
    {"role": "assistant", "content": None, "reasoning_content": "Check df first.",
     "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "propose_commands", "arguments": "{}"}}]},
    {"role": "tool", "tool_call_id": "c1", "content": "queued"},
    {"role": "assistant", "content": "Queued df -h."},                      # a reply that reasoned nothing
    {"role": "user", "content": "done"},
    {"role": "assistant", "content": "It's /var.", "reasoning_content": "The log is big."},
    {"role": "user", "content": "thanks"},
]


@pytest.mark.parametrize("model, upstream, kept", [
    ("private/glm-5-3", "glm-5-3", True), ("private/kimi-k3-1-pro", "kimi-k3-1-pro", True),
    ("private/deepseek-v4-1-flash", "deepseek-v4-1-flash", False), ("private/gemma4-31b:thinking", "gemma4-31b", False),
    ("private/inkling-2-small", "inkling-2-small", False), ("private/gpt-oss-120b", "gpt-oss-120b", False)])
def test_kimi_and_glm_are_given_their_earlier_reasoning_and_no_other_model_is(model, upstream, kept):
    """As the proxy keeps it for Kimi K3 and GLM-5.3 (normalizePrivateModeKimiK3ReasoningFromMessages): each
    earlier reply's own reasoning as reasoning_content on it, and nothing for a reply that had none."""
    body = shaped(model, upstream, "high", messages=HISTORY)
    said = [m.get("reasoning_content") for m in body["messages"] if m["role"] == "assistant"]
    assert said == (["Check df first.", None, "The log is big."] if kept else [None, None, None])
    assert all(set(m) <= {"role", "content", "tool_calls", "tool_call_id", "name", "reasoning_content"}
               for m in body["messages"])


# ------------------------------------------------------------------ through the sealed request

FAMILIES = [("private/glm-5-3", "glm-5-3"), ("private/kimi-k3-1-pro", "kimi-k3-1-pro"),
            ("private/deepseek-v4-1-flash", "deepseek-v4-1-flash"), ("private/gemma4-31b", "gemma4-31b"),
            ("private/gemma4-31b:thinking", "gemma4-31b"), ("private/inkling-2-small", "inkling-2-small")]


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high", "max"])
@pytest.mark.parametrize("model, upstream", FAMILIES)
async def test_the_sealed_body_is_the_shaped_one(model, upstream, effort):
    relay = Relay(upstream=upstream, listed=sorted(set(LISTED) | {model}))
    async for _ in relay.client().stream(model, HISTORY, None, params={**SAMPLING, "reasoning_effort": effort}):
        pass
    body, _ = relay.requests[0]
    expected = shaped(model, upstream, effort, messages=HISTORY)
    assert {k: v for k, v in body.items() if k != "user_cache_secret"} == \
        {k: v for k, v in expected.items() if k != "user_cache_secret"}


# ------------------------------------------------------------------ from Claude Code, through the bridge

async def _no_image(url, context):
    raise AssertionError("no image here")


@pytest.mark.parametrize("model, upstream, kept", [
    ("private/glm-5-3", "glm-5-3", True), ("private/kimi-k3-1-pro", "kimi-k3-1-pro", True),
    ("private/deepseek-v4-1-flash", "deepseek-v4-1-flash", False)])
async def test_claude_codes_thinking_reaches_kimi_and_glm_on_a_tool_turn(model, upstream, kept):
    """Claude Code sends each earlier reply back with its thinking block (the model's reasoning, as the proxy
    showed it, signed as DA Private Coder's): the bridge puts it on that reply as reasoning_content, and the
    sealed body keeps it for GLM-5.3 and Kimi, as NanoGPT's proxy does, on a tool turn and after."""
    from daprivatecoder.llm import anthropic_bridge as bridge

    data = {"model": model, "max_tokens": 32000, "thinking": {"type": "adaptive"},
            "output_config": {"effort": "medium"},
            "tools": [{"name": "Bash", "description": "Run a command.", "input_schema": {"type": "object"}}],
            "messages": [
                {"role": "user", "content": "disk full?"},
                {"role": "assistant", "content": [
                    {"type": "thinking", "thinking": "Check df first.", "signature": bridge.SIGNATURE},
                    {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "df -h"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "/var 100%"}]},
                {"role": "assistant", "content": [
                    {"type": "thinking", "thinking": "The log is big.", "signature": bridge.SIGNATURE},
                    {"type": "text", "text": "It's /var."}]},
                {"role": "user", "content": "thanks"}]}
    messages, tools, params = await bridge.to_openai(data, bridge.ImageDescriber(_no_image, model), native=False)
    relay = Relay(upstream=upstream, listed=sorted(set(LISTED) | {model}))
    async for _ in relay.client().stream(model, messages, tools, params={**params, "reasoning_effort": "medium"}):
        pass
    body, _ = relay.requests[0]
    said = [m.get("reasoning_content") for m in body["messages"] if m["role"] == "assistant"]
    assert said == (["Check df first.", "The log is big."] if kept else [None, None])
    assert body["messages"][1]["tool_calls"][0]["function"]["name"] == "Bash"
