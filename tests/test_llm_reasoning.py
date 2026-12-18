from modules.t2c import llm


def _body(reasoning, stage):
    prov = {"model": "m", "max_output": 64000, "reasoning": reasoning}
    return llm.build_body(prov, [{"role": "user", "content": "x"}], stage=stage)


def test_deepseek_default_off_applies_to_every_stage():
    body = _body({"adapter": "deepseek", "default": "off"}, "adapt")
    assert body["thinking"] == {"type": "disabled"}
    assert body["max_tokens"] == 64000


def test_stage_overrides_default():
    body = _body({"adapter": "deepseek", "default": "off", "bible": "high"}, "bible")
    assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "high"


def test_no_adapter_leaves_request_untouched():
    body = _body({"default": "high"}, "adapt")
    assert "thinking" not in body and "reasoning_effort" not in body
