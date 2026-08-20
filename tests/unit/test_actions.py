"""The action surface: four choices, one per cycle, each explained."""

from __future__ import annotations

import pytest
from app.domain.actions import (
    MAX_TRIALS_PER_INSPECTION_ACTION,
    ActionType,
    AgentAction,
    AskUserAction,
    FinishAction,
    InspectTrialsAction,
    OrchestratorDecision,
    SearchTrialsAction,
)
from pydantic import TypeAdapter, ValidationError

from tests.fixtures.builders import gap_id, nct_id

pytestmark = pytest.mark.unit

_ACTION_ADAPTER: TypeAdapter[AgentAction] = TypeAdapter(AgentAction)


def _ask() -> AskUserAction:
    return AskUserAction(
        question="Do you know whether your breast cancer is HER2-positive or HER2-negative?",
        knowledge_gap_ids=(gap_id(1),),
        decision_summary="HER2 status affects three of the most relevant candidates",
    )


def _search() -> SearchTrialsAction:
    return SearchTrialsAction(
        search_intent="Find recruiting breast-cancer trials within Denmark",
        condition_terms=("breast cancer",),
        location="Denmark",
        decision_summary="No candidates yet; start from the stated condition and country",
    )


class TestActionSurface:
    def test_exactly_four_action_types_exist(self) -> None:
        assert {member.value for member in ActionType} == {
            "ASK_USER",
            "SEARCH_TRIALS",
            "INSPECT_TRIALS",
            "FINISH",
        }

    @pytest.mark.parametrize(
        "action",
        [
            _ask(),
            _search(),
            InspectTrialsAction(trial_ids=(nct_id(1),), decision_summary="Most promising match"),
            FinishAction(ranked_trial_ids=(nct_id(1),), decision_summary="Useful shortlist ready"),
        ],
    )
    def test_every_action_round_trips_through_the_union(self, action: AgentAction) -> None:
        restored = _ACTION_ADAPTER.validate_python(action.model_dump())
        assert restored == action

    @pytest.mark.parametrize(
        "payload",
        [
            {"action_type": "SEARCH_TRIALS", "condition_terms": ["breast cancer"]},
            {"action_type": "ASK_USER", "question": "How old are you?"},
            {"action_type": "FINISH", "ranked_trial_ids": []},
        ],
    )
    def test_an_action_without_a_decision_summary_is_rejected(self, payload: dict) -> None:
        """An unexplained action is an unauditable one."""
        with pytest.raises(ValidationError):
            _ACTION_ADAPTER.validate_python(payload)

    def test_a_blank_decision_summary_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FinishAction(decision_summary="   ")

    def test_an_unknown_action_type_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _ACTION_ADAPTER.validate_python(
                {"action_type": "DELETE_PATIENT", "decision_summary": "no"}
            )


class TestOneActionPerCycle:
    """Enforced by the type, not by a check the loop has to remember to run."""

    def test_a_decision_holds_exactly_one_action(self) -> None:
        decision = OrchestratorDecision(action=_search())
        assert decision.action_type is ActionType.SEARCH_TRIALS

    def test_a_list_of_actions_does_not_parse(self) -> None:
        with pytest.raises(ValidationError):
            OrchestratorDecision.model_validate(
                {"action": [_search().model_dump(), _ask().model_dump()]}
            )

    def test_a_second_action_smuggled_alongside_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            OrchestratorDecision.model_validate(
                {
                    "action": _search().model_dump(),
                    "then": _ask().model_dump(),
                }
            )

    def test_ask_user_pauses_and_does_not_terminate(self) -> None:
        decision = OrchestratorDecision(action=_ask())
        assert decision.pauses_execution is True
        assert decision.terminates_run is False

    def test_finish_terminates_and_does_not_pause(self) -> None:
        decision = OrchestratorDecision(action=FinishAction(decision_summary="Nothing suitable"))
        assert decision.terminates_run is True
        assert decision.pauses_execution is False

    @pytest.mark.parametrize("action", [_search(), _ask()])
    def test_non_finish_actions_do_not_terminate(self, action: AgentAction) -> None:
        assert OrchestratorDecision(action=action).terminates_run is False


class TestInspectTrialsBatching:
    def test_batching_several_trials_is_one_action(self) -> None:
        action = InspectTrialsAction(
            trial_ids=tuple(nct_id(i) for i in range(1, 5)),
            decision_summary="Four candidates match condition and location most closely",
        )
        assert len(action.trial_ids) == 4

    def test_the_batch_ceiling_is_enforced(self) -> None:
        oversized = tuple(nct_id(i) for i in range(1, MAX_TRIALS_PER_INSPECTION_ACTION + 2))
        with pytest.raises(ValidationError):
            InspectTrialsAction(trial_ids=oversized, decision_summary="too many")

    def test_an_empty_inspection_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            InspectTrialsAction(trial_ids=(), decision_summary="nothing to do")

    def test_the_same_trial_cannot_be_inspected_twice_in_one_action(self) -> None:
        with pytest.raises(ValidationError, match="same trial twice"):
            InspectTrialsAction(trial_ids=(nct_id(1), nct_id(1)), decision_summary="dupe")

    def test_malformed_trial_ids_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            InspectTrialsAction(trial_ids=("NCT123",), decision_summary="bad id")


class TestFinishAction:
    def test_an_empty_shortlist_is_valid(self) -> None:
        """Zero honest candidates beats fabricated recommendations."""
        action = FinishAction(
            decision_summary="No recruiting trials matched the condition and travel scope"
        )
        assert action.ranked_trial_ids == ()
        assert action.is_empty_shortlist

    def test_a_shortlist_cannot_repeat_a_trial(self) -> None:
        with pytest.raises(ValidationError, match="same trial twice"):
            FinishAction(
                ranked_trial_ids=(nct_id(1), nct_id(1)), decision_summary="duplicated ranking"
            )

    def test_ranking_order_is_preserved(self) -> None:
        ordered = (nct_id(3), nct_id(1), nct_id(2))
        action = FinishAction(ranked_trial_ids=ordered, decision_summary="ranked")
        assert action.ranked_trial_ids == ordered


class TestSearchAction:
    def test_a_search_needs_at_least_one_condition_term(self) -> None:
        with pytest.raises(ValidationError):
            SearchTrialsAction(
                search_intent="search for nothing in particular",
                condition_terms=(),
                decision_summary="no terms",
            )

    def test_search_intent_is_required(self) -> None:
        with pytest.raises(ValidationError):
            SearchTrialsAction(
                search_intent="  ",
                condition_terms=("breast cancer",),
                decision_summary="unexplained search",
            )

    def test_to_parameters_canonicalises_model_supplied_terms(self) -> None:
        action = SearchTrialsAction(
            search_intent="Find recruiting breast-cancer trials in Denmark",
            condition_terms=("Breast Cancer", "breast cancer"),
            location="Denmark",
            additional_terms=("HER2",),
            decision_summary="Start from the stated condition",
        )
        params = action.to_parameters()

        assert params.condition_terms == ("breast cancer",)
        assert params.location == "denmark"
        assert params.additional_terms == ("her2",)
        assert params.recruiting_only is True

    def test_recruiting_only_is_not_something_the_model_can_set(self) -> None:
        """It is not on the action surface at all, so the agent cannot ask for it."""
        assert "recruiting_only" not in SearchTrialsAction.model_fields

    def test_two_cosmetically_different_searches_share_a_fingerprint(self) -> None:
        first = SearchTrialsAction(
            search_intent="initial search",
            condition_terms=("Breast Cancer",),
            location="Denmark",
            decision_summary="first attempt",
        )
        second = SearchTrialsAction(
            search_intent="retry with different wording",
            condition_terms=("breast cancer  ",),
            location="denmark",
            decision_summary="second attempt",
        )
        assert first.to_parameters().fingerprint == second.to_parameters().fingerprint
