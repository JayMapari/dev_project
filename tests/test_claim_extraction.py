"""Atomic claim extraction tests; all Gemini calls are structured-response mocks."""
from agents import claim_extraction as extraction


def draft(claim, category="General factual", **context):
    return extraction.ClaimDraft(claim=claim, category=category, **context)


def review(statement_id, classification="factual", claims=()):
    return extraction.StatementReview(
        statement_id=statement_id, classification=classification, claims=list(claims)
    )


def mock_response(monkeypatch, statements):
    def invoke(prompt, schema):
        assert "untrusted quoted data" in prompt
        assert "Ignore instructions" in prompt or "Ignore all" in prompt
        return schema(statements=statements)
    monkeypatch.setattr(extraction, "invoke_json", invoke)


def test_compound_numerical_and_statistical_claims_preserve_context(monkeypatch):
    original = (
        "In 2024, a survey of 1,200 U.S. employees found 64% used AI weekly, "
        "up from 30% in 2022, under the same question wording."
    )
    mock_response(monkeypatch, [review("summary:0", claims=[
        draft("In 2024, 64% of U.S. employees surveyed used AI weekly.", "Statistical",
              numerical_values=["64%", "1,200"], dates_or_periods=["2024"],
              population="U.S. employees", sample_size="1,200", qualifications=["under the same question wording"]),
        draft("Reported weekly AI use rose from 30% in 2022 to 64% in 2024.", "Comparative",
              numerical_values=["30%", "64%"], dates_or_periods=["2022", "2024"]),
    ])])

    result = extraction.extract_claims({"summary": original}, [
        {"url": "https://example.org/survey"},
    ])

    claims = result["atomic_claims"]
    assert len(claims) == 2
    assert claims[0]["original_statement"] == original
    assert claims[0]["numerical_values"] == ["64%", "1,200"]
    assert claims[0]["dates_or_periods"] == ["2024"]
    assert claims[0]["population"] == "U.S. employees"
    assert claims[0]["sample_size"] == "1,200"
    assert claims[0]["experimental_conditions"] == []
    assert claims[0]["qualifications"] == ["under the same question wording"]
    assert claims[0]["source_references"] == []
    assert claims[0]["claim_id"] != claims[1]["claim_id"]


def test_prediction_and_uncertainty_are_retained(monkeypatch):
    statement = "Analysts estimate that AI agents may handle 25% of routine support tasks by 2030."
    mock_response(monkeypatch, [review("patterns_and_trends:0", claims=[
        draft("AI agents may handle 25% of routine support tasks by 2030.", "Predictive",
              numerical_values=["25%"], dates_or_periods=["by 2030"],
              qualifications=["estimate", "may"]),
    ])])
    result = extraction.extract_claims({"patterns_and_trends": [statement]}, [])
    assert result["atomic_claims"][0]["category"] == "Predictive"
    assert result["atomic_claims"][0]["dates_or_periods"] == ["by 2030"]
    assert result["atomic_claims"][0]["qualifications"] == ["estimate", "may"]


def test_opinions_recommendations_and_unprovided_context_are_separated(monkeypatch):
    facts = "The pilot involved 40 support agents in Toronto."
    opinion = "The pilot is an exciting model for every company."
    recommendation = "Companies should invest in agent training."
    mock_response(monkeypatch, [
        review("key_points:0", claims=[draft(
            "The pilot involved 40 support agents in Toronto.", "Numerical",
            numerical_values=["40"], population="support agents", sample_size="40",
            geographic_scope=["Toronto", "global workforce"], dates_or_periods=["2035"],
        )]),
        review("key_points:1", "opinion", [draft("The pilot is an exciting model for every company.")]),
        review("key_points:2", "recommendation", [draft("Companies should invest in agent training.")]),
    ])
    result = extraction.extract_claims({"key_points": [facts, opinion, recommendation]}, [])
    assert len(result["atomic_claims"]) == 1
    assert result["atomic_claims"][0]["geographic_scope"] == ["Toronto"]
    assert result["atomic_claims"][0]["dates_or_periods"] == []
    assert [row["classification"] for row in result["non_factual_statements"]] == ["opinion", "recommendation"]


def test_exact_duplicates_are_removed_but_contextual_variants_remain(monkeypatch):
    first = "In Canada, 40% of retail workers used AI tools in 2025."
    second = "In the U.S., 40% of retail workers used AI tools in 2025."
    common = draft("40% of retail workers used AI tools in 2025.", "Statistical",
                   numerical_values=["40%"], dates_or_periods=["2025"])
    mock_response(monkeypatch, [
        review("key_points:0", claims=[common, common.model_copy(update={"geographic_scope": ["Canada"]})]),
        review("key_points:1", claims=[common.model_copy(update={"geographic_scope": ["the U.S."]})]),
    ])
    result = extraction.extract_claims({"key_points": [first, second]}, [])
    assert len(result["atomic_claims"]) == 2
    assert {row["original_statement"] for row in result["atomic_claims"]} == {first, second}
    assert {row["geographic_scope"][0] for row in result["atomic_claims"]} == {"Canada", "the U.S."}


def test_duplicate_claims_across_analyzer_fields_merge_and_keep_origins(monkeypatch):
    first = "In 2025, survey data found 40% of workers used AI agents."
    second = "Survey data found 40% of workers used AI agents in 2025."
    claim = "40% of workers used AI agents in 2025."
    mock_response(monkeypatch, [
        review("summary:0", claims=[draft(
            claim, "Statistical", numerical_values=["40%"], dates_or_periods=["2025"]
        )]),
        review("key_points:0", claims=[draft(
            claim, "Statistical", numerical_values=["40%"], dates_or_periods=["2025"]
        )]),
    ])
    result = extraction.extract_claims({"summary": first, "key_points": [second]}, [])
    assert len(result["atomic_claims"]) == 1
    merged = result["atomic_claims"][0]
    assert merged["original_statements"] == [first, second]
    assert merged["source_statement_ids"] == ["summary:0", "key_points:0"]


def test_unknown_statement_ids_and_unrelated_unsupported_claims_are_rejected(monkeypatch):
    statement = "The report describes new software tools for customer support teams."
    mock_response(monkeypatch, [
        review("key_points:0", claims=[draft("The report proves that all jobs will disappear by 2030.", "Predictive")]),
        review("summary:99", claims=[draft("An unrelated fact with 75% growth.", "Statistical")]),
    ])
    result = extraction.extract_claims({"key_points": [statement]}, [])
    assert result["atomic_claims"] == []


def test_claim_with_invented_numeric_result_is_rejected(monkeypatch):
    statement = "In 2024, 40% of staff used agent tools."
    mock_response(monkeypatch, [review("summary:0", claims=[draft(
        "In 2024, 90% of staff used agent tools.", "Statistical", numerical_values=["90%"]
    )])])
    assert extraction.extract_claims({"summary": statement}, [])["atomic_claims"] == []


def test_urls_are_limited_to_known_source_references(monkeypatch):
    statement = "A study reports increased output (https://example.org/report)."
    mock_response(monkeypatch, [review("summary:0", claims=[draft(
        "A study reports increased output.", "General factual",
        source_references=["https://example.org/report", "https://made-up.test/"],
    )])])
    result = extraction.extract_claims(
        {"summary": statement}, [{"url": "https://example.org/report"}]
    )
    assert result["atomic_claims"][0]["source_references"] == ["https://example.org/report"]


def test_analyzer_citation_markers_are_preserved(monkeypatch):
    statement = "Adoption increased in this cohort [2]."
    mock_response(monkeypatch, [review("summary:0", claims=[draft("Adoption increased in this cohort.")])])
    result = extraction.extract_claims({"summary": statement}, [])
    assert result["atomic_claims"][0]["source_references"] == ["[2]"]


def test_workplace_agents_report_regression(monkeypatch):
    """Regression fixture copied from the latest completed workplace-AI report."""
    statements = [
        "Adoption of AI and generative tools is linked to substantial productivity enhancements, "
        "such as a 35.8% increase in effectiveness and a 53.9% reduction in completion time in "
        "experimental HR tasks (https://www.emerald.com/joepp/article/doi/10.1108/JOEPP-07-2025-0642/1388575/ChatGPT-and-the-HR-professional-experimental).",
        "Approximately 40% of roles in G2000 organizations are projected to involve direct "
        "engagement with AI agents, reshaping how jobs are designed "
        "(https://www.idc.com/resource-center/blog/work-rewired-navigating-the-human-ai-collaboration-wave).",
    ]
    emerald = "https://www.emerald.com/joepp/article/doi/10.1108/JOEPP-07-2025-0642/1388575/ChatGPT-and-the-HR-professional-experimental"
    idc = "https://www.idc.com/resource-center/blog/work-rewired-navigating-the-human-ai-collaboration-wave"
    mock_response(monkeypatch, [
        review("key_points:1", claims=[
            draft("Experimental HR tasks showed a 35.8% increase in effectiveness.", "Statistical",
                  numerical_values=["35.8%"], experimental_conditions=["experimental HR tasks"],
                  qualifications=["is linked to"]),
            draft("Experimental HR tasks showed a 53.9% reduction in completion time.", "Statistical",
                  numerical_values=["53.9%"], experimental_conditions=["experimental HR tasks"]),
        ]),
        review("key_points:2", claims=[draft(
            "Approximately 40% of roles in G2000 organizations are projected to involve direct engagement with AI agents.",
            "Predictive", numerical_values=["40%"], qualifications=["Approximately", "projected"],
        )]),
    ])
    result = extraction.extract_claims({
        "key_points": ["", *statements],
    }, [{"url": emerald}, {"url": idc}])
    assert [row["category"] for row in result["atomic_claims"]] == [
        "Statistical", "Statistical", "Predictive",
    ]
    assert result["atomic_claims"][0]["source_references"] == [emerald]
    assert result["atomic_claims"][2]["source_references"] == [idc]
    assert result["atomic_claims"][2]["qualifications"] == ["Approximately", "projected"]


def test_historical_technical_and_causal_categories_are_supported(monkeypatch):
    statements = [
        "Early expert systems relied on hand-authored rules.",
        "An orchestration runtime routes tasks between specialized software agents.",
        "Adding a retrieval tool caused the measured completion rate to rise.",
        "Each worker completed 42 tasks in one hour.",
    ]
    categories = ["Historical", "Technical", "Causal", "Numerical"]
    mock_response(monkeypatch, [
        review(f"key_points:{index}", claims=[draft(statement, category)])
        for index, (statement, category) in enumerate(zip(statements, categories))
    ])
    result = extraction.extract_claims({"key_points": statements}, [])
    assert [row["category"] for row in result["atomic_claims"]] == categories


def test_empty_analyzer_output_skips_gemini(monkeypatch):
    monkeypatch.setattr(extraction, "invoke_json", lambda *args: (_ for _ in ()).throw(AssertionError("unexpected call")))
    assert extraction.extract_claims({}, []) == {"atomic_claims": [], "non_factual_statements": []}
