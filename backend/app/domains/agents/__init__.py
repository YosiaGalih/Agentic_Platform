"""AI agents (Phase 1): registry, tools, runs, approvals, budget and the worker-side services.

Claude only *proposes* tool calls; every proposal is validated and authorized here, and executed by
deterministic application code (docs/phase-1/DESIGN.md, ADR-008).
"""
