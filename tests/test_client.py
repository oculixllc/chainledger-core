import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from chainledger_core.client import (
    AddressFlowMetrics,
    ChainLedgerClient,
    MaxBytesBilledExceeded,
)

VALID_ADDR = "0x" + "a" * 40


class FakeJob:
    def __init__(self, rows):
        self._rows = rows
        self.timeout_called_with = None

    def result(self, timeout=None):
        self.timeout_called_with = timeout
        return self._rows


class FakeBigQueryClient:
    """Fake matching the BigQueryLike protocol. `responder` is a
    function (sql, job_config) -> list[dict] so each test controls
    exactly what comes back without touching real BigQuery."""

    def __init__(self, responder):
        self._responder = responder
        self.calls = []

    def query(self, sql, job_config):
        self.calls.append({"sql": sql, "job_config": job_config})
        return FakeJob(self._responder(sql, job_config))


def test_normalizes_and_validates_address():
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    client = ChainLedgerClient(fake)
    with pytest.raises(ValueError):
        client.address_flow_metrics("not-an-address")


def test_address_flow_metrics_happy_path():
    row = {
        "tx_count_in": 12, "tx_count_out": 4,
        "total_value_in": 5_000_000_000_000_000_000,
        "total_value_out": 1_000_000_000_000_000_000,
        "unique_counterparties": 9,
        "first_seen": datetime(2025, 1, 1, tzinfo=timezone.utc),
        "last_seen": datetime(2026, 1, 1, tzinfo=timezone.utc),
    }
    fake = FakeBigQueryClient(lambda sql, cfg: [row])
    client = ChainLedgerClient(fake)
    metrics = client.address_flow_metrics(VALID_ADDR, lookback_days=90)

    assert isinstance(metrics, AddressFlowMetrics)
    assert metrics.tx_count_in == 12
    assert metrics.tx_count_out == 4
    assert metrics.unique_counterparties == 9
    assert metrics.lookback_days == 90
    assert metrics.address == VALID_ADDR  # already lowercase, unchanged


def test_address_flow_metrics_no_rows_returns_zeroed_result_not_an_error():
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    client = ChainLedgerClient(fake)
    metrics = client.address_flow_metrics(VALID_ADDR)
    assert metrics.tx_count_in == 0
    assert metrics.first_seen is None


def test_max_bytes_billed_is_passed_to_job_config():
    seen_configs = []

    def responder(sql, cfg):
        seen_configs.append(cfg)
        return []

    fake = FakeBigQueryClient(responder)
    client = ChainLedgerClient(fake)
    client.address_flow_metrics(VALID_ADDR, max_bytes_billed=123_456)

    assert len(seen_configs) == 1
    assert seen_configs[0].maximum_bytes_billed == 123_456


def test_exceeding_max_bytes_billed_raises_typed_exception_not_a_raw_client_error():
    def responder(sql, cfg):
        raise Exception("Query exceeded limit for bytes billed: maximumBytesBilled")

    fake = FakeBigQueryClient(responder)
    client = ChainLedgerClient(fake)
    with pytest.raises(MaxBytesBilledExceeded):
        client.address_flow_metrics(VALID_ADDR, max_bytes_billed=1)


def test_token_transfers_limit_is_hard_capped_at_500_regardless_of_caller():
    def responder(sql, cfg):
        limit_param = next(p.value for p in cfg.query_parameters if p.name == "limit")
        assert limit_param == 500  # the cap, not the caller's oversized ask
        return []

    fake = FakeBigQueryClient(responder)
    client = ChainLedgerClient(fake)
    client.token_transfers(VALID_ADDR, limit=999_999)


def test_wallet_label_buckets_are_neutral_activity_only():
    zero = AddressFlowMetrics(VALID_ADDR, 0, 0, 0, 0, 0, None, None, 30)
    low = AddressFlowMetrics(VALID_ADDR, 3, 2, 0, 0, 2, None, None, 30)
    high = AddressFlowMetrics(VALID_ADDR, 150, 100, 0, 0, 40, None, None, 30)

    client = ChainLedgerClient(FakeBigQueryClient(lambda sql, cfg: []))
    assert client.wallet_label(zero) == "no activity in window"
    assert client.wallet_label(low) == "low-frequency"
    assert client.wallet_label(high) == "high-frequency"

    # Guardrail check baked into the test itself: none of these labels
    # should ever contain risk/compliance language.
    from chainledger_core.guardrails import find_violations
    for label in (client.wallet_label(zero), client.wallet_label(low), client.wallet_label(high)):
        assert find_violations(label) == []


@pytest.mark.parametrize(
    "address",
    [
        "0x" + "z" * 40,  # right prefix and length, not hex
        "0x" + "a" * 39,
        "0x" + "a" * 41,
        "a" * 42,
        "",
        12345,
    ],
)
def test_malformed_addresses_are_rejected_before_any_query(address):
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    client = ChainLedgerClient(fake)
    for method in (client.address_flow_metrics, client.token_transfers, client.contract_info):
        with pytest.raises(ValueError):
            method(address)
    assert fake.calls == []


def test_mixed_case_address_is_accepted_and_lowercased():
    fake = FakeBigQueryClient(lambda sql, cfg: [{"address": VALID_ADDR, "is_erc20": False, "is_erc721": False, "block_timestamp": None}])
    client = ChainLedgerClient(fake)
    res = client.contract_info("  0x" + "Ab" * 20 + " ")
    assert res.address == "0x" + "ab" * 20


INVALID_POSITIVE_INTS = [0, -5, None, "30", 1.5, True, False]


@pytest.mark.parametrize("value", INVALID_POSITIVE_INTS)
def test_invalid_limit_is_rejected_before_any_query(value):
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    with pytest.raises(ValueError, match="limit"):
        ChainLedgerClient(fake).token_transfers(VALID_ADDR, limit=value)
    assert fake.calls == []


@pytest.mark.parametrize("value", INVALID_POSITIVE_INTS)
def test_invalid_lookback_days_is_rejected_before_any_query(value):
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    with pytest.raises(ValueError, match="lookback_days"):
        ChainLedgerClient(fake).address_flow_metrics(VALID_ADDR, lookback_days=value)
    assert fake.calls == []


@pytest.mark.parametrize("value", INVALID_POSITIVE_INTS)
@pytest.mark.parametrize("method", ["address_flow_metrics", "token_transfers", "contract_info"])
def test_cost_cap_cannot_be_disabled_or_invalid(method, value):
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    with pytest.raises(ValueError, match="max_bytes_billed"):
        getattr(ChainLedgerClient(fake), method)(VALID_ADDR, max_bytes_billed=value)
    assert fake.calls == []


@pytest.mark.parametrize(
    "dataset",
    [
        "x`.evil UNION SELECT * FROM `y",
        "dataset; DROP TABLE",
        "invalid!dataset",
        "",
        "singleidentifier",
    ],
)
def test_malformed_or_injected_dataset_is_rejected(dataset):
    fake = FakeBigQueryClient(lambda sql, cfg: [])
    with pytest.raises(ValueError, match="dataset"):
        ChainLedgerClient(fake, dataset=dataset)


def test_token_transfers_has_lookback_and_partition_filter():
    seen = []

    def responder(sql, cfg):
        seen.append((sql, cfg))
        return []

    fake = FakeBigQueryClient(responder)
    client = ChainLedgerClient(fake)
    client.token_transfers(VALID_ADDR, lookback_days=45)

    assert len(seen) == 1
    sql, cfg = seen[0]
    assert "block_timestamp >= TIMESTAMP_SUB" in sql
    lookback_param = next(p.value for p in cfg.query_parameters if p.name == "lookback_days")
    assert lookback_param == 45


def test_contract_info_returns_typed_contract_info():
    row = {
        "address": VALID_ADDR,
        "is_erc20": True,
        "is_erc721": False,
        "block_timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc),
    }
    fake = FakeBigQueryClient(lambda sql, cfg: [row])
    client = ChainLedgerClient(fake)
    info = client.contract_info(VALID_ADDR)
    assert info.is_contract is True
    assert info.is_erc20 is True
    assert info.is_erc721 is False
    assert info.first_deployed == datetime(2024, 1, 1, tzinfo=timezone.utc)


def test_contract_info_handles_null_flags_and_not_found():
    # When contract row is not found
    fake_empty = FakeBigQueryClient(lambda sql, cfg: [])
    client_empty = ChainLedgerClient(fake_empty)
    info_empty = client_empty.contract_info(VALID_ADDR)
    assert info_empty.is_contract is False
    assert info_empty.is_erc20 is False
    assert info_empty.is_erc721 is False
    assert info_empty.first_deployed is None

    # When contract exists but boolean flags are NULL in BigQuery
    row_nulls = {
        "address": VALID_ADDR,
        "is_erc20": None,
        "is_erc721": None,
        "block_timestamp": datetime(2023, 6, 1, tzinfo=timezone.utc),
    }
    fake_nulls = FakeBigQueryClient(lambda sql, cfg: [row_nulls])
    client_nulls = ChainLedgerClient(fake_nulls)
    info_nulls = client_nulls.contract_info(VALID_ADDR)
    assert info_nulls.is_contract is True
    assert info_nulls.is_erc20 is None
    assert info_nulls.is_erc721 is None
    assert info_nulls.first_deployed == datetime(2023, 6, 1, tzinfo=timezone.utc)


def test_token_transfers_happy_path_with_block_number_and_log_index():
    rows = [
        {
            "token_address": "0x" + "1" * 40,
            "from_address": VALID_ADDR,
            "to_address": "0x" + "2" * 40,
            "value": "1000000000000000000",
            "transaction_hash": "0x" + "3" * 64,
            "block_timestamp": datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            "block_number": 20000000,
            "log_index": 42,
        },
        {
            "token_address": "0x" + "4" * 40,
            "from_address": "0x" + "5" * 40,
            "to_address": VALID_ADDR,
            "value": "5000000",
            "transaction_hash": "0x" + "6" * 64,
            "block_timestamp": datetime(2026, 1, 1, 11, 0, 0, tzinfo=timezone.utc),
            "block_number": 19999990,
            "log_index": 1,
        },
    ]
    fake = FakeBigQueryClient(lambda sql, cfg: rows)
    client = ChainLedgerClient(fake)
    transfers = client.token_transfers(VALID_ADDR, lookback_days=7, limit=10)

    assert len(transfers) == 2
    assert transfers[0].token_address == "0x" + "1" * 40
    assert transfers[0].value == "1000000000000000000"
    assert transfers[0].block_number == 20000000
    assert transfers[0].log_index == 42
    assert transfers[1].block_number == 19999990
    assert transfers[1].log_index == 1

    # Verify query includes block_number and log_index ordering
    last_sql = fake.calls[-1]["sql"]
    assert "block_number" in last_sql
    assert "log_index" in last_sql
    assert "ORDER BY block_timestamp DESC, block_number DESC, log_index DESC" in last_sql


def test_wallet_label_moderate_frequency_and_negative_rejection():
    client = ChainLedgerClient(FakeBigQueryClient(lambda sql, cfg: []))

    # Moderate frequency bucket (10 to 199 total txs)
    mod1 = AddressFlowMetrics(VALID_ADDR, 5, 5, 0, 0, 2, None, None, 30)
    mod2 = AddressFlowMetrics(VALID_ADDR, 100, 99, 0, 0, 20, None, None, 30)
    assert client.wallet_label(mod1) == "moderate-frequency"
    assert client.wallet_label(mod2) == "moderate-frequency"

    # Reject negative transaction counts
    neg_in = AddressFlowMetrics(VALID_ADDR, -1, 5, 0, 0, 2, None, None, 30)
    neg_out = AddressFlowMetrics(VALID_ADDR, 5, -2, 0, 0, 2, None, None, 30)
    with pytest.raises(ValueError, match="Transaction counts cannot be negative"):
        client.wallet_label(neg_in)
    with pytest.raises(ValueError, match="Transaction counts cannot be negative"):
        client.wallet_label(neg_out)


def test_query_timeout_is_passed_to_job_result():
    last_job = None

    def responder(sql, cfg):
        return [{"tx_count_in": 1, "tx_count_out": 0, "total_value_in": 0, "total_value_out": 0, "unique_counterparties": 1, "first_seen": None, "last_seen": None}]

    class TimeoutTrackingFakeClient(FakeBigQueryClient):
        def query(self, sql, job_config):
            nonlocal last_job
            job = FakeJob(self._responder(sql, job_config))
            last_job = job
            self.calls.append({"sql": sql, "job_config": job_config})
            return job

    fake = TimeoutTrackingFakeClient(responder)
    client = ChainLedgerClient(fake)
    client.address_flow_metrics(VALID_ADDR, timeout=45.0)

    assert last_job is not None
    assert last_job.timeout_called_with == 45.0


def test_structured_error_reason_bytes_billed_limit_exceeded():
    class BigQueryErrorWithStructuredReason(Exception):
        def __init__(self):
            self.errors = [{"reason": "bytesBilledLimitExceeded", "message": "Custom message without matching text"}]
            super().__init__("Some backend error occurred")

    def responder(sql, cfg):
        raise BigQueryErrorWithStructuredReason()

    fake = FakeBigQueryClient(responder)
    client = ChainLedgerClient(fake)
    with pytest.raises(MaxBytesBilledExceeded):
        client.address_flow_metrics(VALID_ADDR)

