"""Failure-cause classification: every failed run must carry a specific,
user-facing cause and message (never raw provider text as the headline)."""
from providers.errors import ErrorCategory, ProviderError
from services import failure_cause
from services.failure_cause import classify_exception


class TestClassify:
    def test_rate_limit_by_status(self):
        exc = Exception("429 Too Many Requests")
        out = classify_exception(exc)
        assert out["cause"] == failure_cause.CAUSE_RATE_LIMIT

    def test_rate_limit_by_provider_error(self):
        exc = ProviderError("rate limited", ErrorCategory.RATE_LIMIT, retryable=True, status_code=429)
        out = classify_exception(exc)
        assert out["cause"] == failure_cause.CAUSE_RATE_LIMIT

    def test_daily_limit_maps_to_quota(self):
        out = classify_exception(Exception("402 Payment Required: daily free limit reached"))
        assert out["cause"] == failure_cause.CAUSE_QUOTA

    def test_quota_words_map_to_quota(self):
        out = classify_exception(Exception("OpenRouter API error: quota exceeded for model"))
        assert out["cause"] == failure_cause.CAUSE_QUOTA

    def test_wrapped_openrouter_rate_limit(self):
        # llm_config wraps ProviderError text in a plain Exception
        out = classify_exception(Exception("OpenRouter API error: 429 rate limit exceeded"))
        assert out["cause"] == failure_cause.CAUSE_RATE_LIMIT

    def test_auth_error(self):
        out = classify_exception(Exception("401 Unauthorized: invalid api key"))
        assert out["cause"] == failure_cause.CAUSE_AUTH

    def test_outage(self):
        out = classify_exception(Exception("503 Service Unavailable: overloaded"))
        assert out["cause"] == failure_cause.CAUSE_OUTAGE

    def test_internal_bug_maps_to_engine_error(self):
        out = classify_exception(ValueError("Code generation returned no usable files."))
        assert out["cause"] == failure_cause.CAUSE_ENGINE

    def test_budget_exceeded_maps_to_quota(self):
        out = classify_exception(Exception("Run request budget exceeded: this build already made 10 model requests"))
        assert out["cause"] == failure_cause.CAUSE_QUOTA


class TestMessages:
    def test_every_cause_has_specific_message(self):
        for cause in (failure_cause.CAUSE_RATE_LIMIT, failure_cause.CAUSE_QUOTA,
                      failure_cause.CAUSE_AUTH, failure_cause.CAUSE_OUTAGE,
                      failure_cause.CAUSE_ENGINE):
            assert failure_cause.USER_MESSAGES[cause]
            assert cause != failure_cause.CAUSE_ENGINE or "unexpected" in failure_cause.USER_MESSAGES[cause]

    def test_message_never_contains_secrets_or_raw_exception(self):
        raw = Exception("429 at https://api.openrouter.ai with key sk-or-v1-SUPERSECRET")
        out = classify_exception(raw)
        assert "SUPERSECRET" not in out["message"]
        assert "sk-" not in out["message"]
