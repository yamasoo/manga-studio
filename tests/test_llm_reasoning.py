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


def test_stage_temperature_overrides_provider_default():
    prov = {"model": "m", "temperature": 1.0, "stage_temperature": {"adapt": 0.2, "qa": ""}}
    msgs = [{"role": "user", "content": "x"}]
    assert llm.build_body(prov, msgs, stage="adapt")["temperature"] == 0.2
    assert llm.build_body(prov, msgs, stage="qa")["temperature"] == 1.0      # 空字串 → 跟隨預設
    assert llm.build_body(prov, msgs, stage="script")["temperature"] == 1.0
    assert llm.build_body(prov, msgs, stage="adapt", temperature=0.9)["temperature"] == 0.9
