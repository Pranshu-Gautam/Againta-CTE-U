"""The registry adapter, driven against a stubbed transport.

Deterministic: no network is touched. The stub records every request, so these
tests verify what the client actually puts on the wire -- which is the only
honest way to check field-limited search and recruiting-only enforcement.
"""

from __future__ import annotations

import httpx
import pytest
from app.agent.contracts import FailureCategory
from app.domain.trial import RecruitmentStatus, SearchParameters
from app.trials.client import (
    DETAIL_FIELDS,
    SEARCH_FIELDS,
    ClinicalTrialsClient,
    PermanentRegistryError,
    RegistryClientConfig,
    RegistryDataError,
    StudyNotFoundError,
    TransientRegistryError,
)

from tests.fixtures.registry_support import (
    build_client,
    json_responder,
    load_fixture,
    query_params,
    run_async,
    sequence_responder,
    status_responder,
)

pytestmark = pytest.mark.integration

DENMARK_SEARCH = SearchParameters.normalized(
    condition_terms=["breast cancer"], location="Denmark"
)


def search(  # type: ignore[no-untyped-def]
    fixture: str, parameters: SearchParameters = DENMARK_SEARCH, **kwargs
):
    client, recorder = build_client(json_responder(load_fixture(fixture)))
    page = run_async(client.search_studies(parameters, **kwargs))
    return page, recorder


class TestSearchRequestConstruction:
    def test_only_summary_fields_are_requested(self) -> None:
        """Discovery is cheap because it physically asks for less."""
        _, recorder = search("search_breast_cancer_denmark")
        requested = query_params(recorder.last_request)["fields"].split(",")
        assert requested == list(SEARCH_FIELDS)

    def test_search_never_requests_eligibility_criteria(self) -> None:
        _, recorder = search("search_breast_cancer_denmark")
        assert "eligibilityCriteria" not in query_params(recorder.last_request)["fields"]

    def test_recruiting_only_is_always_on_the_wire(self) -> None:
        _, recorder = search("search_breast_cancer_denmark")
        assert query_params(recorder.last_request)["filter.overallStatus"] == "RECRUITING"

    def test_there_is_no_argument_that_disables_the_recruiting_filter(self) -> None:
        assert "recruiting" not in str(ClinicalTrialsClient.search_studies.__annotations__).lower()

    def test_condition_terms_are_alternatives(self) -> None:
        parameters = SearchParameters.normalized(condition_terms=["breast cancer", "her2"])
        _, recorder = search("search_breast_cancer_denmark", parameters)
        assert query_params(recorder.last_request)["query.cond"] == "breast cancer OR her2"

    def test_additional_terms_narrow(self) -> None:
        parameters = SearchParameters.normalized(
            condition_terms=["breast cancer"], additional_terms=["her2", "adjuvant"]
        )
        _, recorder = search("search_breast_cancer_denmark", parameters)
        assert query_params(recorder.last_request)["query.term"] == "adjuvant AND her2"

    def test_location_is_passed_through(self) -> None:
        _, recorder = search("search_breast_cancer_denmark")
        assert query_params(recorder.last_request)["query.locn"] == "denmark"

    def test_no_location_means_no_location_parameter(self) -> None:
        parameters = SearchParameters.normalized(condition_terms=["breast cancer"])
        _, recorder = search("search_breast_cancer_denmark", parameters)
        assert "query.locn" not in query_params(recorder.last_request)

    def test_page_size_is_bounded_by_configuration(self) -> None:
        _, recorder = search("search_breast_cancer_denmark")
        assert query_params(recorder.last_request)["pageSize"] == "50"

    def test_page_size_can_be_overridden_per_call(self) -> None:
        _, recorder = search("search_breast_cancer_denmark", page_size=5)
        assert query_params(recorder.last_request)["pageSize"] == "5"

    def test_the_total_is_requested_so_diminishing_returns_are_measurable(self) -> None:
        _, recorder = search("search_breast_cancer_denmark")
        assert query_params(recorder.last_request)["countTotal"] == "true"


class TestSearchResults:
    def test_studies_are_normalized(self) -> None:
        page, _ = search("search_breast_cancer_denmark")
        assert page.returned_nct_ids == ("NCT04512345", "NCT05123456", "NCT06001122")
        assert page.studies[0].summary.status is RecruitmentStatus.RECRUITING

    def test_no_search_result_carries_eligibility(self) -> None:
        page, _ = search("search_breast_cancer_denmark")
        assert all(study.eligibility is None for study in page.studies)

    def test_the_registry_total_is_preserved(self) -> None:
        page, _ = search("search_breast_cancer_denmark")
        assert page.total_count == 31
        assert len(page.studies) == 3, "one page of a larger result set"

    def test_the_page_token_is_surfaced(self) -> None:
        page, _ = search("search_breast_cancer_denmark")
        assert page.next_page_token == "NF0g5JGDNjA"

    def test_locations_survive_discovery(self) -> None:
        page, _ = search("search_breast_cancer_denmark")
        assert page.studies[0].locations[0].city == "Copenhagen"

    def test_a_clean_page_reports_no_issues(self) -> None:
        page, _ = search("search_breast_cancer_denmark")
        assert page.issues == ()
        assert page.skipped_unusable == 0


class TestZeroResults:
    def test_zero_results_is_a_normal_outcome(self) -> None:
        """Not an error. The agent may broaden the search or finish empty."""
        page, _ = search("search_empty")
        assert page.is_empty
        assert page.studies == ()
        assert page.total_count == 0
        assert page.issues == ()

    def test_a_missing_studies_key_is_treated_as_empty(self) -> None:
        client, _ = build_client(json_responder({"totalCount": 0}))
        page = run_async(client.search_studies(DENMARK_SEARCH))
        assert page.is_empty


class TestDefensiveFiltering:
    def test_a_non_recruiting_study_is_dropped_even_if_returned(self) -> None:
        """The filter is on the request; this is the second lock on the door."""
        page, _ = search("search_contaminated")
        assert "NCT03999888" not in page.returned_nct_ids
        assert page.excluded_non_recruiting == 1

    def test_dropping_it_is_recorded_rather_than_silent(self) -> None:
        page, _ = search("search_contaminated")
        assert any("recruiting-only filter" in issue.detail for issue in page.issues)

    def test_unusable_records_are_skipped_without_losing_the_page(self) -> None:
        page, _ = search("search_contaminated")
        assert page.returned_nct_ids == ("NCT04512345",)
        assert page.skipped_unusable == 2

    def test_a_non_object_entry_does_not_crash_the_page(self) -> None:
        client, _ = build_client(
            json_responder({"totalCount": 1, "studies": ["not-a-study"]})
        )
        page = run_async(client.search_studies(DENMARK_SEARCH))
        assert page.is_empty
        assert page.skipped_unusable == 1

    def test_the_reported_total_never_undercounts_what_was_returned(self) -> None:
        studies = load_fixture("search_breast_cancer_denmark")["studies"]
        client, _ = build_client(json_responder({"totalCount": 0, "studies": studies}))
        page = run_async(client.search_studies(DENMARK_SEARCH))
        assert page.total_count >= len(page.studies)


class TestGetStudy:
    def test_detail_requests_the_eligibility_fields(self) -> None:
        client, recorder = build_client(json_responder(load_fixture("study_clean")))
        run_async(client.get_study("NCT04512345"))
        requested = query_params(recorder.last_request)["fields"].split(",")
        assert requested == list(DETAIL_FIELDS)
        assert "protocolSection.eligibilityModule.eligibilityCriteria" in requested

    def test_detail_hits_the_single_study_path(self) -> None:
        client, recorder = build_client(json_responder(load_fixture("study_clean")))
        run_async(client.get_study("NCT04512345"))
        assert recorder.last_request.url.path.endswith("/studies/NCT04512345")

    def test_inspection_returns_structured_eligibility(self) -> None:
        client, _ = build_client(json_responder(load_fixture("study_clean")))
        result = run_async(client.get_study("NCT04512345"))
        assert result.study is not None and result.study.eligibility is not None
        assert result.study.eligibility.minimum_age_years == 18.0
        assert len(result.study.eligibility.exclusion_criteria) == 3

    def test_inspection_surfaces_the_issues_it_found(self) -> None:
        client, _ = build_client(json_responder(load_fixture("study_malformed")))
        result = run_async(client.get_study("NCT07654321"))
        assert result.usable
        assert result.issues, "screening needs to know why a value is absent"

    def test_inspection_does_not_re_apply_the_recruiting_filter(self) -> None:
        """A trial that stopped recruiting since discovery is a fact, not a secret.

        Hiding it here would make the change invisible to screening.
        """
        payload = load_fixture("study_clean")
        payload["protocolSection"]["statusModule"]["overallStatus"] = "ACTIVE_NOT_RECRUITING"
        client, _ = build_client(json_responder(payload))

        result = run_async(client.get_study("NCT04512345"))
        assert result.study is not None
        assert result.study.summary.status is RecruitmentStatus.ACTIVE_NOT_RECRUITING

    def test_an_unusable_detail_record_raises_with_its_issues(self) -> None:
        client, _ = build_client(json_responder({"protocolSection": {}}))
        with pytest.raises(RegistryDataError) as caught:
            run_async(client.get_study("NCT04512345"))
        assert caught.value.issues
        assert caught.value.category is FailureCategory.PERMANENT_TOOL_ERROR


class TestFailureTaxonomy:
    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    def test_server_errors_are_transient(self, status: int) -> None:
        client, _ = build_client(status_responder(status))
        with pytest.raises(TransientRegistryError) as caught:
            run_async(client.search_studies(DENMARK_SEARCH))
        assert caught.value.category is FailureCategory.TRANSIENT_TOOL_ERROR
        assert caught.value.is_retryable

    def test_rate_limiting_is_transient(self) -> None:
        client, _ = build_client(status_responder(429))
        with pytest.raises(TransientRegistryError):
            run_async(client.search_studies(DENMARK_SEARCH))

    @pytest.mark.parametrize("status", [400, 403, 422])
    def test_client_errors_are_permanent(self, status: int) -> None:
        client, _ = build_client(status_responder(status))
        with pytest.raises(PermanentRegistryError) as caught:
            run_async(client.search_studies(DENMARK_SEARCH))
        assert caught.value.category is FailureCategory.PERMANENT_TOOL_ERROR
        assert not caught.value.is_retryable

    def test_a_missing_study_has_its_own_error(self) -> None:
        client, _ = build_client(status_responder(404))
        with pytest.raises(StudyNotFoundError):
            run_async(client.get_study("NCT09999999"))

    def test_a_timeout_is_transient(self) -> None:
        def raise_timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("too slow", request=request)

        client, _ = build_client(raise_timeout)
        with pytest.raises(TransientRegistryError, match="timed out"):
            run_async(client.search_studies(DENMARK_SEARCH))

    def test_a_connection_failure_is_transient(self) -> None:
        def raise_connect_error(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to host", request=request)

        client, _ = build_client(raise_connect_error)
        with pytest.raises(TransientRegistryError, match="could not reach"):
            run_async(client.search_studies(DENMARK_SEARCH))

    def test_non_json_is_a_data_error_not_a_transient_one(self) -> None:
        client, _ = build_client(status_responder(200, body="<html>maintenance</html>"))
        with pytest.raises(RegistryDataError, match="not valid JSON"):
            run_async(client.search_studies(DENMARK_SEARCH))

    def test_a_json_array_at_the_top_level_is_a_data_error(self) -> None:
        client, _ = build_client(lambda _r: httpx.Response(200, json=[1, 2, 3]))
        with pytest.raises(RegistryDataError, match="not a JSON object"):
            run_async(client.search_studies(DENMARK_SEARCH))

    def test_a_studies_field_of_the_wrong_type_is_a_data_error(self) -> None:
        client, _ = build_client(json_responder({"studies": "nope"}))
        with pytest.raises(RegistryDataError, match="not a list"):
            run_async(client.search_studies(DENMARK_SEARCH))


class TestBoundedRetries:
    def test_a_transient_failure_is_retried_and_can_succeed(self) -> None:
        client, recorder = build_client(
            sequence_responder(
                httpx.Response(503),
                httpx.Response(200, json=load_fixture("search_breast_cancer_denmark")),
            )
        )
        page = run_async(client.search_studies(DENMARK_SEARCH))
        assert len(page.studies) == 3
        assert recorder.call_count == 2

    def test_retries_are_bounded(self) -> None:
        """A failing registry must not stall the run indefinitely."""
        client, recorder = build_client(status_responder(503))
        with pytest.raises(TransientRegistryError):
            run_async(client.search_studies(DENMARK_SEARCH))
        assert recorder.call_count == 3, "max_attempts is total attempts, not extra ones"

    def test_the_attempt_budget_is_configurable(self) -> None:
        client, recorder = build_client(
            status_responder(503),
            config=RegistryClientConfig(max_attempts=1, backoff_seconds=0.0),
        )
        with pytest.raises(TransientRegistryError):
            run_async(client.search_studies(DENMARK_SEARCH))
        assert recorder.call_count == 1

    def test_permanent_failures_are_not_retried(self) -> None:
        client, recorder = build_client(status_responder(400))
        with pytest.raises(PermanentRegistryError):
            run_async(client.search_studies(DENMARK_SEARCH))
        assert recorder.call_count == 1

    def test_backoff_grows_between_attempts(self) -> None:
        slept: list[float] = []

        async def record_sleep(seconds: float) -> None:
            slept.append(seconds)

        http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(503))
        )
        client = ClinicalTrialsClient(
            RegistryClientConfig(max_attempts=3, backoff_seconds=0.5),
            http_client=http_client,
            sleep=record_sleep,
        )
        with pytest.raises(TransientRegistryError):
            run_async(client.search_studies(DENMARK_SEARCH))
        assert slept == [0.5, 1.0]


class TestClientLifecycle:
    def test_an_injected_http_client_is_not_closed_by_the_adapter(self) -> None:
        """The caller owns what the caller created."""
        http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
        )
        client = ClinicalTrialsClient(http_client=http_client)
        run_async(client.aclose())
        assert not http_client.is_closed

    def test_an_owned_http_client_is_closed(self) -> None:
        client = ClinicalTrialsClient()
        run_async(client.aclose())
        assert client._http.is_closed

    def test_the_client_works_as_an_async_context_manager(self) -> None:
        async def use_it() -> int:
            http_client = httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json=load_fixture("search_empty"))
                )
            )
            async with ClinicalTrialsClient(http_client=http_client) as client:
                page = await client.search_studies(DENMARK_SEARCH)
            return page.total_count

        assert run_async(use_it()) == 0

    def test_the_base_url_is_configurable(self) -> None:
        client, recorder = build_client(
            json_responder(load_fixture("search_empty")),
            config=RegistryClientConfig(base_url="https://example.test/api/v2"),
        )
        run_async(client.search_studies(DENMARK_SEARCH))
        assert recorder.last_request.url.host == "example.test"


class TestAdapterBoundary:
    def test_registry_json_keys_are_used_only_inside_the_trials_package(self) -> None:
        """Nothing downstream may index into ``protocolSection.*``.

        Documentation strings naming a registry field are fine and useful -- a
        constraint result should be able to say where its evidence came from.
        What must not escape the adapter is *reading* the nested JSON, so
        docstrings are excluded and every other string literal is checked.
        """
        import ast
        from pathlib import Path

        import app

        registry_keys = ("protocolSection", "eligibilityModule", "contactsLocationsModule")
        backend_app = Path(app.__file__).parent
        offenders: list[str] = []

        for path in backend_app.rglob("*.py"):
            if path.parent.name == "trials":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))

            # Module, class, function and attribute docstrings are all bare
            # string expressions; collect them so they can be skipped.
            documentation = {
                id(node.value)
                for node in ast.walk(tree)
                if isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            }

            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                if id(node) in documentation:
                    continue
                if any(key in node.value for key in registry_keys):
                    offenders.append(f"{path.name}: {node.value[:60]}")

        assert offenders == [], f"registry JSON leaked out of the adapter: {offenders}"
