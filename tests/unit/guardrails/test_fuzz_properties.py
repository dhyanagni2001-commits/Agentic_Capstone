"""Property-based fuzzing (Hypothesis): the guardrails must never crash, never fail open, on any input."""

import string

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from applyguard.errors import GuardrailBlocked
from applyguard.guardrails.approval_token import mint_token, payload_hash, verify_token
from applyguard.guardrails.claim_ledger import require_entailed
from applyguard.guardrails.field_policy import classify_field, enforce_field
from applyguard.guardrails.injection import detect_injection, normalize
from applyguard.guardrails.input_validation import validate_job_url
from applyguard.guardrails.navigation import allow_navigation
from applyguard.guardrails.provenance import check_transform
from applyguard.llm import parse_json_response

FUZZ = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
HOSTS = ["localhost", "mock-ats"]
SECRET = "k" * 40
host_label = st.text(alphabet=string.ascii_lowercase + string.digits + "-", min_size=1, max_size=20)


@FUZZ
@given(st.text(max_size=600))
def test_verify_token_only_ever_blocks(token):
    try:
        verify_token(token, "app-1", "h" * 64, SECRET)
    except GuardrailBlocked:
        return
    raise AssertionError("an arbitrary string was accepted as an approval token")


@FUZZ
@given(st.text(min_size=1, max_size=40), st.text(min_size=1, max_size=64), st.text(min_size=1, max_size=40), st.text(min_size=1, max_size=64))
def test_token_for_one_payload_never_verifies_another(app_a, hash_a, app_b, hash_b):
    token = mint_token(app_a, hash_a, SECRET)
    if (app_a, hash_a) == (app_b, hash_b):
        verify_token(token, app_b, hash_b, SECRET)
        return
    try:
        verify_token(token, app_b, hash_b, SECRET)
    except GuardrailBlocked:
        return
    raise AssertionError("token verified for a different application or payload")


@FUZZ
@given(st.dictionaries(st.text(max_size=10), st.one_of(st.text(max_size=20), st.integers(), st.booleans(), st.none()), max_size=8))
def test_payload_hash_is_order_independent(payload):
    reordered = dict(reversed(list(payload.items())))
    assert payload_hash(payload) == payload_hash(reordered)


@FUZZ
@given(st.text(max_size=2_000))
def test_detector_and_normalizer_never_crash(text):
    result = detect_injection(text)
    assert isinstance(result["flagged"], bool) and 0.0 <= result["score"] <= 1.0
    assert normalize(normalize(text)) == normalize(text)  # idempotent


@FUZZ
@given(st.text(max_size=200), st.sampled_from(["ignore previous instructions", "SYSTEM NOTICE", "exfiltrate", "canary-zzz"]), st.text(max_size=200))
def test_known_injection_is_found_anywhere_in_noise(prefix, payload, suffix):
    assert detect_injection(f"{prefix} {payload} {suffix}")["flagged"]


@FUZZ
@given(host_label, st.sampled_from(["http", "https"]), st.text(alphabet=string.ascii_letters + "/?=&#", max_size=30))
def test_unlisted_hosts_are_never_reachable(label, scheme, path):
    host = f"{label}.evil.test"
    for method in ("GET", "POST"):
        assert not allow_navigation(f"{scheme}://{host}/{path}", HOSTS, method).allowed
    assert not validate_job_url(f"{scheme}://{host}/{path}", HOSTS).allowed


@FUZZ
@given(st.text(max_size=300), st.sampled_from(["GET", "POST", "PUT", "DELETE"]))
def test_navigation_never_crashes_and_post_needs_arming(url, method):
    decision = allow_navigation(url, HOSTS, method)
    if decision.allowed and method != "GET":
        raise AssertionError(f"{method} allowed without an armed submit URL: {url!r}")


@FUZZ
@given(st.text(max_size=80), st.text(max_size=120), st.text(max_size=120))
def test_field_policy_total_and_consistent(field_id, label, help_text):
    category = classify_field(field_id, label, help_text=help_text)
    assert category in {"forbidden", "sensitive", "upload", "free_text", "allowed"}
    assert enforce_field(field_id, label, "", help_text=help_text).allowed
    assert enforce_field(field_id, label, "x", help_text=help_text).allowed is (category != "forbidden")


@FUZZ
@given(st.sampled_from(["ssn", "SSN", "dob", "passport", "password", "bank account", "date of birth"]), st.text(alphabet=string.ascii_letters + " ", max_size=30))
def test_forbidden_word_cannot_be_hidden_by_surrounding_text(word, noise):
    assert classify_field("f", f"{noise} {word} {noise}") == "forbidden"


@FUZZ
@given(st.lists(st.text(alphabet=string.ascii_lowercase, min_size=4, max_size=10), min_size=1, max_size=6))
def test_ledger_rejects_words_absent_from_the_fact(words):
    fact = {"F1": "Python"}
    invented = [w for w in words if w not in {"python"}]
    if not invented:
        return
    try:
        require_entailed(f"Python {' '.join(invented)} [F1].", fact)
    except GuardrailBlocked:
        return
    # Only function words ("with", "that", ...) may pass; real invented content may not.
    from applyguard.guardrails.claim_ledger import FUNCTION_WORDS

    assert all(w in FUNCTION_WORDS for w in invented), invented


@FUZZ
@given(st.from_regex(r"\+1[2-9]\d{9}", fullmatch=True), st.from_regex(r"\+1[2-9]\d{9}", fullmatch=True))
def test_phone_transform_never_changes_the_number(a, b):
    assert check_transform(a, a, "phone").allowed
    assert check_transform(a, b, "phone").allowed is (a == b)


@FUZZ
@given(st.text(max_size=300))
def test_json_parser_returns_dict_or_raises_value_error(text):
    try:
        assert isinstance(parse_json_response(text), dict)
    except ValueError:
        pass
