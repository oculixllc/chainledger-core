"""
chainledger_core.client
========================

Neutral, read-only on-chain data over Ethereum, built on Google's public
BigQuery dataset (bigquery-public-data.crypto_ethereum).

GUARDRAIL: every method here returns *metrics*, never a risk score,
compliance flag, or AML/sanctions judgment. See guardrails.py for the
code-level enforcement of that rule on natural-language text.

SCHEMA NOTE: the test suite uses a fake client, so it does not detect
schema changes. Public dataset schemas can drift: run
`bq show --schema bigquery-public-data:crypto_ethereum.transactions`
(and .token_transfers, .contracts) before relying on this in production.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class BigQueryLike(Protocol):
    """The minimal surface of google.cloud.bigquery.Client this module
    depends on -- defined as a Protocol so tests can inject a fake
    without needing real BigQuery credentials or network access."""

    def query(self, sql: str, job_config: QueryJobConfigLike) -> QueryJobLike: ...


class QueryJobConfigLike(Protocol):
    pass


class QueryJobLike(Protocol):
    def result(self) -> list: ...


class MaxBytesBilledExceeded(Exception):
    """Raised when a query would scan more data than the caller's
    max_bytes_billed ceiling allows. BigQuery itself enforces this at
    the job level (the query fails server-side) -- this exception wraps
    that failure so callers get a clear, typed error instead of a raw
    BigQuery client exception."""


@dataclass
class AddressFlowMetrics:
    address: str
    tx_count_in: int
    tx_count_out: int
    total_value_in_wei: int
    total_value_out_wei: int
    unique_counterparties: int
    first_seen: datetime | None
    last_seen: datetime | None
    lookback_days: int


@dataclass
class TokenTransfer:
    token_address: str
    from_address: str
    to_address: str
    value: str  # kept as string -- ERC-20 values can exceed float precision; base units (e.g. wei)
    transaction_hash: str
    block_timestamp: datetime
    block_number: int
    log_index: int


@dataclass
class ContractInfo:
    address: str
    is_contract: bool
    is_erc20: bool | None
    is_erc721: bool | None
    first_deployed: datetime | None


# Default ceiling on bytes billed per query. Callers can override it per
# call, but it cannot be disabled: see _validate_positive_int().
#
# address_flow_metrics() with its default 30-day lookback measured ~8.27 GB
# (bq --dry_run, 2026-07-20). Filtering by address does not reduce the scan,
# so cost grows with lookback_days. 10 GB leaves ~20% headroom.
DEFAULT_MAX_BYTES_BILLED = 10_000_000_000  # 10 GB

MAX_TOKEN_TRANSFERS = 500

_ADDRESS_RE = re.compile(r"^0x[0-9a-f]{40}$")
_DATASET_RE = re.compile(r"^[a-zA-Z0-9_\-]+(\.[a-zA-Z0-9_\-]+)+$")


class ChainLedgerClient:
    def __init__(self, bq_client: BigQueryLike, *, dataset: str = "bigquery-public-data.crypto_ethereum"):
        self._bq = bq_client
        self._dataset = _validate_dataset(dataset)

    def _run(self, sql: str, params: dict, max_bytes_billed: int, *, timeout: float | None = None):
        """Every query in this class goes through here, so
        max_bytes_billed is enforced in exactly one place, not
        re-implemented per method."""
        _validate_positive_int("max_bytes_billed", max_bytes_billed)

        # Deferred import with duck-typed fallback keeps protocol-based fakes
        # fully functional in test environments without GCP packages installed.
        try:
            from google.cloud import bigquery

            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter(k, _bq_param_type(v), v) for k, v in params.items()
                ],
                maximum_bytes_billed=max_bytes_billed,
            )
        except ImportError:
            class _FallbackScalarParam:
                def __init__(self, name: str, param_type: str, value):
                    self.name = name
                    self.type_ = param_type
                    self.value = value

            class _FallbackJobConfig:
                def __init__(self, query_parameters: list, maximum_bytes_billed: int):
                    self.query_parameters = query_parameters
                    self.maximum_bytes_billed = maximum_bytes_billed

            job_config = _FallbackJobConfig(
                query_parameters=[
                    _FallbackScalarParam(k, _bq_param_type(v), v) for k, v in params.items()
                ],
                maximum_bytes_billed=max_bytes_billed,
            )

        try:
            job = self._bq.query(sql, job_config=job_config)
            if timeout is not None:
                return list(job.result(timeout=timeout))
            return list(job.result())
        except Exception as err:
            # Structured BigQuery error check (e.g. GoogleAPI / BigQuery backend error reasons)
            errors = getattr(err, "errors", None)
            if isinstance(errors, list):
                for e in errors:
                    if isinstance(e, dict) and e.get("reason") == "bytesBilledLimitExceeded":
                        raise MaxBytesBilledExceeded(
                            f"Query would exceed the {max_bytes_billed}-byte cap. "
                            "Narrow the lookback window or raise max_bytes_billed explicitly."
                        ) from err

            err_msg = str(err).lower()
            if any(k in err_msg for k in ("bytes billed", "bytesbilled", "maximumbytesbilled", "exceeded limit for bytes billed")):
                raise MaxBytesBilledExceeded(
                    f"Query would exceed the {max_bytes_billed}-byte cap. "
                    "Narrow the lookback window or raise max_bytes_billed explicitly."
                ) from err
            raise

    def address_flow_metrics(
        self,
        address: str,
        *,
        lookback_days: int = 30,
        max_bytes_billed: int = DEFAULT_MAX_BYTES_BILLED,
        timeout: float | None = None,
    ) -> AddressFlowMetrics:
        address = _normalize_address(address)
        _validate_positive_int("lookback_days", lookback_days)
        sql = f"""
            SELECT
              COUNTIF(to_address = @address AND receipt_status = 1) AS tx_count_in,
              COUNTIF(from_address = @address AND receipt_status = 1) AS tx_count_out,
              COALESCE(SUM(IF(to_address = @address AND receipt_status = 1, value, 0)), 0) AS total_value_in,
              COALESCE(SUM(IF(from_address = @address AND receipt_status = 1, value, 0)), 0) AS total_value_out,
              COUNT(DISTINCT IF(to_address = @address, IF(from_address != @address, from_address, NULL), IF(to_address != @address, to_address, NULL))) AS unique_counterparties,
              MIN(block_timestamp) AS first_seen,
              MAX(block_timestamp) AS last_seen
            FROM `{self._dataset}.transactions`
            WHERE (to_address = @address OR from_address = @address)
              AND block_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @lookback_days DAY)
        """
        rows = self._run(
            sql,
            {"address": address, "lookback_days": lookback_days},
            max_bytes_billed,
            timeout=timeout,
        )
        row = rows[0] if rows else _empty_flow_row()
        return AddressFlowMetrics(
            address=address,
            tx_count_in=int(row["tx_count_in"] or 0),
            tx_count_out=int(row["tx_count_out"] or 0),
            total_value_in_wei=int(row["total_value_in"] or 0),
            total_value_out_wei=int(row["total_value_out"] or 0),
            unique_counterparties=int(row["unique_counterparties"] or 0),
            first_seen=row["first_seen"],
            last_seen=row["last_seen"],
            lookback_days=lookback_days,
        )

    def token_transfers(
        self,
        address: str,
        *,
        lookback_days: int = 30,
        limit: int = 50,
        max_bytes_billed: int = DEFAULT_MAX_BYTES_BILLED,
        timeout: float | None = None,
    ) -> list[TokenTransfer]:
        address = _normalize_address(address)
        _validate_positive_int("limit", limit)
        _validate_positive_int("lookback_days", lookback_days)
        limit = min(limit, MAX_TOKEN_TRANSFERS)
        sql = f"""
            SELECT token_address, from_address, to_address, value, transaction_hash, block_timestamp, block_number, log_index
            FROM `{self._dataset}.token_transfers`
            WHERE block_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @lookback_days DAY)
              AND (from_address = @address OR to_address = @address)
            ORDER BY block_timestamp DESC, block_number DESC, log_index DESC, transaction_hash
            LIMIT @limit
        """
        rows = self._run(
            sql,
            {"address": address, "lookback_days": lookback_days, "limit": limit},
            max_bytes_billed,
            timeout=timeout,
        )
        return [
            TokenTransfer(
                token_address=r["token_address"],
                from_address=r["from_address"],
                to_address=r["to_address"],
                value=str(r["value"]),
                transaction_hash=r["transaction_hash"],
                block_timestamp=r["block_timestamp"],
                block_number=int(r.get("block_number", 0)),
                log_index=int(r.get("log_index", 0)),
            )
            for r in rows
        ]

    def contract_info(
        self,
        address: str,
        *,
        max_bytes_billed: int = DEFAULT_MAX_BYTES_BILLED,
        timeout: float | None = None,
    ) -> ContractInfo:
        address = _normalize_address(address)
        sql = f"""
            SELECT address, is_erc20, is_erc721, block_timestamp
            FROM `{self._dataset}.contracts`
            WHERE address = @address
            ORDER BY block_timestamp ASC
            LIMIT 1
        """
        rows = self._run(sql, {"address": address}, max_bytes_billed, timeout=timeout)
        if not rows:
            return ContractInfo(
                address=address,
                is_contract=False,
                is_erc20=False,
                is_erc721=False,
                first_deployed=None,
            )
        row = rows[0]
        is_erc20 = bool(row["is_erc20"]) if row.get("is_erc20") is not None else None
        is_erc721 = bool(row["is_erc721"]) if row.get("is_erc721") is not None else None
        return ContractInfo(
            address=address,
            is_contract=True,
            is_erc20=is_erc20,
            is_erc721=is_erc721,
            first_deployed=row.get("block_timestamp"),
        )

    def wallet_label(self, metrics: AddressFlowMetrics) -> str:
        """A neutral, descriptive bucket -- activity volume only.
        Deliberately NOT a risk/compliance label. See guardrails.py;
        this method's output is exactly the kind of text that should
        pass assert_neutral_language()."""
        if metrics.tx_count_in < 0 or metrics.tx_count_out < 0:
            raise ValueError(
                f"Transaction counts cannot be negative (got in={metrics.tx_count_in}, out={metrics.tx_count_out})"
            )
        total_tx = metrics.tx_count_in + metrics.tx_count_out
        if total_tx == 0:
            return "no activity in window"
        if total_tx < 10:
            return "low-frequency"
        if total_tx < 200:
            return "moderate-frequency"
        return "high-frequency"


def _normalize_address(address: str) -> str:
    if not isinstance(address, str):
        raise ValueError(f"address must be a string, got {type(address).__name__}")
    address = address.strip().lower()
    if not _ADDRESS_RE.fullmatch(address):
        raise ValueError(f"'{address}' doesn't look like a valid Ethereum address (expected 0x + 40 hex chars)")
    return address


def _validate_positive_int(name: str, value: int) -> None:
    # bool is a subclass of int, so it needs an explicit check.
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")


def _validate_dataset(dataset: str) -> str:
    if not isinstance(dataset, str) or not _DATASET_RE.fullmatch(dataset.strip()):
        raise ValueError(f"Invalid dataset identifier {dataset!r}; expected 'project.dataset' format.")
    return dataset.strip()


def _empty_flow_row() -> dict:
    return {
        "tx_count_in": 0, "tx_count_out": 0, "total_value_in": 0, "total_value_out": 0,
        "unique_counterparties": 0, "first_seen": None, "last_seen": None,
    }


def _bq_param_type(value) -> str:
    if isinstance(value, int):
        return "INT64"
    return "STRING"
