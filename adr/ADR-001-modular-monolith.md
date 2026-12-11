# ADR-001 — Start with a Modular Monolith

- Status: Accepted for MVP
- Date: 2026-11-25

## Context
The product combines creative production, stock asset operations, client projects, coffee commerce, finance, and AI agents. Implementing many microservices from the first day would add deployment, networking, observability, and security complexity before business workflows are proven.

## Decision
Start with a modular monolith: one frontend, one API application, one PostgreSQL database, one Redis-backed job queue, and isolated background worker processes. Enforce strict module boundaries and business-unit scopes. Use adapters for Claude, storage, video providers, marketplaces, social platforms, payment, and shipping integrations.

## Consequences
- Faster local development and simpler deployment.
- Domain modules can be tested independently.
- Background workers can scale separately from the API.
- High-load or high-risk modules can later be extracted behind stable interfaces.
- A shared database requires disciplined migrations, ownership, and access boundaries.

## Revisit when
- A module needs independent scaling or deployment cadence.
- Worker resource needs differ significantly (e.g. video rendering/GPU workloads).
- Availability or isolation requirements justify a separate service.
