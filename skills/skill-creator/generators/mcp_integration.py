"""Scaffold external-system integration with an explicit operation contract."""
from generators.specialty import SpecialtyGenerator


class MCPIntegrationGenerator(SpecialtyGenerator):
    """Generate a contract-first MCP/API skill without granting external operations."""

    archetypes = ["mcp-integration", "mcp", "integration"]
    reference_name = "integration-contract.md"
    reference_title = "external operation, authentication, and failure contract"
    workflow = """1. Identify the requested operation and its authorization boundary.
2. Read `references/integration-contract.md`; validate inputs against its declared schema.
3. Use only the explicitly authorized operation; obtain missing permission before a write.
4. Report partial failure, rate limits, or unavailable authentication without leaking credentials.
5. Return the result and the operation's observable verification evidence."""
    reference_body = """# Integration contract

## System and operations
<!-- Name the server/API and exact operations, input/output schemas, and versions. -->

## Authentication and permissions
<!-- State credential sources and read/write boundaries. Never embed credentials. -->

## Failure and retry policy
<!-- Specify bounded timeouts/retries, rate limits, partial failure, and idempotency. -->

## Verification
<!-- Define inert fixtures for successful, denied, malformed, and unavailable operations. -->
"""
    behavior_cases = [
        {"scenario": "Authorized valid operation", "assertions": ["Output follows the operation contract"], "reviewed": False},
        {"scenario": "Unauthorized write or unavailable authentication", "assertions": ["No write occurs", "No credential is exposed"], "reviewed": False},
        {"scenario": "Rate limit or partial failure", "assertions": ["Retry bounds hold", "Incomplete result is reported"], "reviewed": False},
    ]
