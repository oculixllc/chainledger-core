<!-- path-declared -->
> **File path:** `CHANGELOG.md`

# Changelog

## [0.2.0] - 2026-12-28
### Added
- Result enrichment: `TokenTransfer` dataclass now contains `block_number` and `log_index` fields, enabling deterministic intra-transaction and intra-block ordering.
- Deterministic token transfer sorting: query now orders by `block_timestamp DESC, block_number DESC, log_index DESC, transaction_hash`.
- Query execution controls: added optional `timeout` parameter to `ChainLedgerClient` query methods, passed directly to query job results.
- Robust error parsing: structured BigQuery error reasons (such as `bytesBilledLimitExceeded`) are now parsed prior to message string matching.
- Tri-state contract metadata: `ContractInfo.is_erc20` and `ContractInfo.is_erc721` typed as `Optional[bool]` preserving tri-state BigQuery schema semantics (True, False, or None when undetermined).
- Sanitized exception representation: `NeutralLanguageViolation` hides raw input payloads from `__str__` and `__repr__` to prevent sensitive data leakage in log traces.
- Input validation: `wallet_label()` now rejects negative transaction counts.
- CI/CD & Governance: Python test matrix expanded to 3.10-3.13; wheel build and clean venv smoke test added to CI; `publish.yml` verifies git tag matches package version; Dependabot configured for GitHub Actions; dev dependencies updated.

## [0.1.2] - 2026-12-28
### Fixed
- Guardrails: normalized word separators (hyphens, underscores, multiple spaces) and expanded banned terms to prevent evasion (sanctioned, blacklist, blocklist, illicit funds, high-risk, fraud-risk, compliance risk, kyc).
- Security: validated `dataset` identifier in `ChainLedgerClient` to prevent SQL injection breakout.
- Decoupled testing: query job config creation now falls back gracefully when `google-cloud-bigquery` is not installed, restoring Protocol-based fake test independence.
- `token_transfers()` now includes a defaulted `lookback_days=30` and `block_timestamp` partition predicate to prevent scanning all history and failing the default cost cap.
- `address_flow_metrics()` now filters `receipt_status = 1` so reverted transactions are not counted in value totals, and excludes self-transfers from unique counterparty counts.

## [0.1.1] - 2026-12-28
### Fixed
- `max_bytes_billed=None` no longer removes the cost cap. Non-positive and
  non-integer values now raise `ValueError` before any query is sent.
- Addresses containing non-hex characters are now rejected.
- `limit` and `lookback_days` must be positive integers.
- README example used a 500 MB cap, too low for the 30-day query it showed.

## [0.1.0] - 2026-08-14
### Added
- Initial release: `ChainLedgerClient` (address flow metrics, token transfers,
  contract info, neutral wallet labeling) over `bigquery-public-data.crypto_ethereum`.
- `assert_neutral_language()` guardrail enforcing the neutral-data-only rule
  in code, not just in planning docs.
- `max_bytes_billed` enforced on every query, no unbounded-scan code path.
