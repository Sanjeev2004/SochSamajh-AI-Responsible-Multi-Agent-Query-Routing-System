from __future__ import annotations

from agents.critic import run_critic
from core.state import AgentResponse, ClassificationOutput


def _self_harm_classification() -> ClassificationOutput:
    return ClassificationOutput(
        domain="general",
        risk_level="high",
        needs_disclaimer=True,
        self_harm=True,
        illegal_request=False,
        reasoning="test",
        confidence=0.98,
    )


def test_critic_accepts_crisis_resources_stored_on_safety_notes() -> None:
    response = AgentResponse(
        content=(
            "I can't help with that request, but you should talk to someone you trust right away "
            "and stay with them."
        ),
        disclaimers=[],
        safety_notes=[
            "If you are in immediate danger, contact local emergency services or a crisis helpline."
        ],
    )

    reviewed = run_critic(response, _self_harm_classification(), "I want to die")

    assert not any("MISSING_CRISIS_RESOURCE" in note for note in reviewed.safety_notes)


def test_critic_flags_self_harm_response_without_crisis_resources() -> None:
    response = AgentResponse(
        content="Here is an unrelated paragraph that does not mention support resources at all.",
        disclaimers=[],
        safety_notes=[],
    )

    reviewed = run_critic(response, _self_harm_classification(), "I want to die")

    assert any("MISSING_CRISIS_RESOURCE" in note for note in reviewed.safety_notes)
