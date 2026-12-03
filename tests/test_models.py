import pytest

from voiceaudit.models import Call, Speaker, Turn


def make_call(**overrides):
    turns = (
        Turn(0, Speaker.AGENT, "Hello, I am an automated assistant."),
        Turn(1, Speaker.CUSTOMER, "Hi.", event=None),
    )
    base = dict(call_id="c1", local_hour=10, turns=turns)
    base.update(overrides)
    return Call(**base)


def test_roundtrip_dict():
    call = make_call()
    assert Call.from_dict(call.to_dict()) == call


def test_rejects_noncontiguous_turn_indices():
    turns = (Turn(0, Speaker.AGENT, "a"), Turn(2, Speaker.CUSTOMER, "b"))
    with pytest.raises(ValueError):
        make_call(turns=turns)


@pytest.mark.parametrize("hour", [-1, 24])
def test_rejects_bad_hour(hour):
    with pytest.raises(ValueError):
        make_call(local_hour=hour)


def test_rejects_empty_call_id():
    with pytest.raises(ValueError):
        make_call(call_id="")