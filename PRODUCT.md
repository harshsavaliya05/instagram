# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

The operator (super_admin) runs the console and manages everything. Clients exist as login-only accounts (username + password) whose monitored accounts and reports the operator sets up. Clients do not configure monitoring themselves.

## Product Purpose

Insta CRM is a private Instagram monitoring console: watchlisted accounts are checked on a human-paced schedule, and every follower/post/photo/status change lands as an honest, verified detection in Activity. Success means the operator trusts every row on screen — no alleged statuses, no fake events, no missing data.

## Positioning

Verification over assumption: statuses flip only on proof (login-wall probes, complete list fetches, image-hash photo checks), partial data never alerts, and every detection carries its real date. A neighboring dashboard could not truthfully copy the no-fake guarantees.

## Constraints

- English-only UI; frontend :3000, backend :8000.
- Client accounts are login-only (username + password).
- Sidebar nav icons must never change; redesigns keep links, search, collapse, and roles working.
- Rejected variants are reverted fully, no leftover variant code.

## Voice

Direct, factual, no superlatives. Statuses and events read as plain statements.
