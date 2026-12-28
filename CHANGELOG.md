<!-- path-declared -->
> **File path:** `CHANGELOG.md`

# Changelog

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
