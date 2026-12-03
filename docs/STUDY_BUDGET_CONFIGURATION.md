# Configure the v3.8.1 study spending ceiling

The study's **reported USD ceiling is configurable per approved run**. USD 30 in `docs/STUDY_V381.md` is a planning example, not a hard-coded product limit or default authorization. The 900-attempt maximum is separate and remains fixed for this pilot.

Set the total ceiling and the portion reserved for the independent audit in the retained approval JSON. For example, this approves a total of USD 40 and reserves USD 5 for audit, leaving USD 35 for core execution:

```json
{
  "approved": true,
  "approval_id": "<new canonical UUID4 for this authorization>",
  "manifest_sha256": "<from prepared.json>",
  "approved_usd": 40,
  "audit_reserved_usd": 5,
  "estimated_max_calls": 900,
  "estimated_cost_usd": 32,
  "pricing_source": "<dated pricing and token assumptions>",
  "approved_by": "<actual user>",
  "approved_at": "<actual approval timestamp>",
  "evidence": "<retained approval reference>",
  "spending_control_evidence": "<verified combined provider limit or documented overage controls>"
}
```

Use the actual reviewed estimate, approval, and evidence for the run; this example is not permission to spend. `approved_usd` must be positive, the audit reserve must be positive and smaller than the total, and the estimated cost must fit within the approved total. The run binds approval to the prepared manifest and reserves the approval ID for one execution. The core runner receives `approved_usd - audit_reserved_usd`; imported audit telemetry is reconciled against the same combined total. The reserve is an allocation within the total, not extra spend on top of it.

The runtime forwards the remaining core allowance to Claude Code's `--max-budget-usd`, checks reported charges after each call, and stops dispatching when the known remaining amount is exhausted. This CLI option is **best-effort, not a guaranteed provider-side hard billing limit**: a request already in flight can overshoot, and a call with unknown cost prevents later dispatch but may itself have incurred charges. Include independent audit charges in the same reported total and record the chosen controls and known limitations in `spending_control_evidence`. If the operator requires a guaranteed billing ceiling rather than a reported-spend limit, establish an independently enforced provider-side control before execution; the CLI flag cannot supply that guarantee.

For the protocol, approval workflow, and evidence requirements, see [the v3.8.1 study](STUDY_V381.md).
