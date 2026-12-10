from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter


class MissingEvidence(Exception):
    """A required fact could not be established from the available records."""


def money(value):
    if value is None:
        raise MissingEvidence("AMOUNT_MISSING")
    return Decimal(str(value)).quantize(Decimal("0.01"))


def stamp(value):
    if not value:
        raise MissingEvidence("TIMESTAMP_MISSING")
    return datetime.fromisoformat(value)


class Investigation:
    def __init__(self, case, gateway, trace):
        self.case = case
        self.cid = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.refs = []
        self.refund_ids = set()
        self.order_id = None
        self.result = insufficient_evidence_output(self.cid, reason="MISSING_EVIDENCE")
        self.entities = self.result["affected_entities"]

    def event(self, event_type, actor, **fields):
        self.trace.emit(case_id=self.cid, event_type=event_type, actor=actor, **fields)

    async def read(self, actor, tool, **args):
        self.event("task_assigned", "coordinator", target=actor, decision_code=tool.upper())
        evidence = await self.gateway.call(tool, case_id=self.cid, **args)
        ref = evidence["evidence_ref"]
        self.refs.append(ref)
        self.event("tool_result_consumed", actor, tool_name=tool, evidence_refs=[ref])
        data = evidence["data"]
        present = data.get("found", True)
        self.event("handoff", actor, target="coordinator", evidence_refs=[ref],
                   decision_code="RECORD_FOUND" if present else "RECORD_NOT_FOUND")
        if not present:
            raise MissingEvidence(tool.upper() + "_NOT_FOUND")
        for field in ("order_id", "seller_id", "topic"):
            if field in args and data.get(field) != args[field]:
                raise MissingEvidence("ENTITY_MISMATCH")
        return data

    async def policy(self, topic, rule):
        data = await self.read("policy-agent", "get_policy", topic=topic)
        if not data.get(rule):
            raise MissingEvidence("POLICY_RULE_MISSING")
        self.event("policy_decided", "policy-agent", decision_code=rule.upper(),
                   evidence_refs=self.refs[-1:])
        return data

    async def items(self):
        data = await self.read("order-agent", "get_order_items", order_id=self.order_id)
        items = data["items"]
        self.entities["item_ids"] = list(dict.fromkeys(i["item_id"] for i in items))
        self.entities["seller_ids"] = list(dict.fromkeys(i["seller_id"] for i in items))
        return items

    def conclude(self, issue, action, party=None, party_id=None, lines=(),
                 status="action_required"):
        self.result["assessment"] = {
            "primary_issue": issue, "confidence": 0.97, "case_status": status,
        }
        self.result["resolution_actions"] = [action]
        self.result["root_cause_analysis"] = {
            "ranked_causes": [{"rank": 1, "cause_code": issue.upper()}],
            "responsible_parties": [{"party_type": party, "party_id": party_id}] if party else [],
        }
        self.result["financial_resolution"] = {
            "currency": "BRL", "recommended_refund_brl": float(sum(x[1] for x in lines)),
            "refund_lines": [{"reason_code": reason, "amount_brl": float(amount), "entity_id": eid}
                             for reason, amount, eid in lines],
        }

    async def investigate(self):
        ids = self.case["referenced_order_ids"]
        if len(ids) != 1:
            raise MissingEvidence("ORDER_UNRESOLVED")
        self.order_id = ids[0]
        order = await self.read("order-agent", "get_order", order_id=self.order_id)
        if order["customer_id"] != self.case["customer_id"]:
            raise MissingEvidence("CUSTOMER_MISMATCH")
        self.entities["order_ids"] = [self.order_id]
        message = self.case["customer_message"].lower()
        if any(s in message for s in ("arrived", "package", "late", "never received")):
            await self.delivery(order)
        else:
            await self.payment(order)

    async def delivery(self, order):
        ship = await self.read("shipment-agent", "get_shipment", order_id=self.order_id)
        self.entities["shipment_ids"] = [ship["shipment_id"]]
        delivered = stamp(ship.get("delivered_at"))
        recorded = order.get("order_delivered_customer_date")
        if recorded and stamp(recorded) != delivered:
            sources = await self.policy("data_sources", "delivery_date")
            if "shipment" not in sources["delivery_date"].lower():
                raise MissingEvidence("DELIVERY_SOURCE_UNRESOLVED")
            self.result["data_conflicts"].append({
                "field": "delivery_date", "sources": ["order", "shipment"],
                "selected_source": "shipment", "resolution_code": "PREFER_CARRIER_TRACKING",
            })
        policy = await self.policy("late_delivery", "definition")
        if delivered.date() <= stamp(order.get("order_estimated_delivery_date")).date():
            self.conclude("unsupported_claim", "EXPLAIN_DELIVERY_TIMELINE", status="no_action")
            return
        items = await self.items()
        if not items or not all(policy.get(key) for key in ("compensation", "responsibility")):
            raise MissingEvidence("DELIVERY_TERMS_MISSING")
        handoff = stamp(ship.get("handed_to_carrier_at"))
        deadlines = [stamp(i.get("shipping_limit_date")) for i in items]
        freight = sum(money(i["freight_value"]) for i in items)
        lines = [("LATE_DELIVERY_FREIGHT", freight, self.order_id)]
        if handoff > max(deadlines):
            sellers = self.entities["seller_ids"]
            self.conclude("late_delivery_seller", "REFUND_FREIGHT", "seller", sellers[0], lines)
            self.result["root_cause_analysis"]["responsible_parties"] = [
                {"party_type": "seller", "party_id": seller} for seller in sellers
            ]
        else:
            self.conclude("late_delivery_logistics", "REFUND_FREIGHT", "logistics_provider",
                          ship["carrier_id"], lines)

    async def payment(self, order):
        data = await self.read("payment-agent", "get_payments", order_id=self.order_id)
        captures = [p for p in data["payments"] if p["status"] == "captured"]
        if not captures:
            raise MissingEvidence("NO_CAPTURE")
        self.entities["payment_references"] = [p["payment_reference"] for p in captures]
        total = sum(money(p["payment_value"]) for p in captures)
        state = order["order_status"]
        if state in ("canceled", "unavailable"):
            refunds = await self.read("refund-agent", "get_refunds", order_id=self.order_id)
            if refunds["refunds"]:
                await self.refund(refunds["refunds"], total)
                return
            party, party_id = "platform", None
            if state == "unavailable":
                await self.items()
                sellers = self.entities["seller_ids"]
                if len(sellers) == 1:
                    seller = await self.read("order-agent", "get_seller", seller_id=sellers[0])
                    party, party_id = "seller", seller["seller_id"]
            await self.policy("refund", "canceled_or_unavailable_after_payment")
            self.conclude(state + "_order_paid", "ISSUE_FULL_REFUND", party, party_id,
                          [(state.upper() + "_ORDER", total, self.order_id)])
            return
        seen = set()
        duplicates = []
        for p in sorted(captures, key=lambda entry: entry["payment_sequential"]):
            key = (p["authorization_id"], money(p["payment_value"]))
            if key[0] and key in seen:
                duplicates.append(("DUPLICATE_CAPTURE", key[1], p["payment_reference"]))
            seen.add(key)
        if duplicates:
            await self.policy("payments", "duplicate_capture")
            self.conclude("duplicate_charge", "REFUND_DUPLICATE_CAPTURE", "payment_provider",
                          lines=duplicates)
            return
        items = await self.items()
        if not items:
            raise MissingEvidence("ORDER_TOTAL_MISSING")
        expected = sum(money(i["price"]) + money(i["freight_value"]) for i in items)
        if total > expected:
            await self.policy("payments", "overcharge")
            self.conclude("payment_mismatch", "REFUND_OVERCHARGE", "platform",
                          lines=[("OVERCHARGE", total - expected, self.order_id)])
        elif total == expected and len(captures) > 1:
            await self.policy("payments", "split_payment")
            self.conclude("valid_split_payment", "EXPLAIN_SPLIT_PAYMENT", status="no_action")
        elif total == expected:
            await self.policy("payments", "overcharge")
            self.conclude("unsupported_claim", "EXPLAIN_PAYMENT", status="no_action")
        else:
            raise MissingEvidence("PAYMENT_UNRESOLVED")

    async def refund(self, refunds, total):
        if len(refunds) != 1:
            raise MissingEvidence("REFUND_HISTORY_UNRESOLVED")
        refund = refunds[0]
        self.refund_ids.add(refund["refund_id"])
        amount = money(refund["amount"])
        if (refund["payment_reference"] not in self.entities["payment_references"]
                or not 0 < amount <= total):
            raise MissingEvidence("REFUND_UNRECONCILED")
        if refund["status"] == "failed":
            await self.policy("refund_sla", "failed_refund")
            self.conclude("refund_failed", "REISSUE_REFUND", "payment_provider",
                          lines=[("FAILED_REFUND", amount, refund["refund_id"])])
        elif refund["status"] in {"pending", "processing", "requested"}:
            policy = await self.policy("refund_sla", "pending_within_sla")
            received = stamp(self.case["received_at"]).date()
            requested = stamp(refund["requested_at"]).date()
            if (not 0 <= (received - requested).days <= policy["processing_days"]
                    or received > stamp(refund["expected_by"]).date()):
                raise MissingEvidence("REFUND_OUTSIDE_SLA")
            self.conclude("refund_pending", "INFORM_REFUND_TIMELINE", status="no_action")
        else:
            raise MissingEvidence("REFUND_STATUS_UNRESOLVED")

    def verify(self):
        result = self.result
        assessment = result["assessment"]
        finance = result["financial_resolution"]
        known_entities = {eid for ids in self.entities.values() for eid in ids} | self.refund_ids
        actions = result["resolution_actions"]
        for line in finance["refund_lines"]:
            if line["entity_id"] not in known_entities or money(line["amount_brl"]) < 0:
                raise MissingEvidence("REFUND_LINE_UNVERIFIED")
        calculated = sum(money(line["amount_brl"]) for line in finance["refund_lines"])
        if (not self.refs or len(self.refs) != len(set(self.refs))
                or calculated != money(finance["recommended_refund_brl"])
                or (assessment["case_status"] == "no_action" and calculated)
                or (assessment["case_status"] == "action_required" and not actions)
                or len(actions) != len(set(actions))
                or not 0 <= assessment["confidence"] <= 1):
            raise MissingEvidence("VERIFICATION_FAILED")
        for party in result["root_cause_analysis"]["responsible_parties"]:
            if (party["party_type"] == "seller"
                    and party["party_id"] not in self.entities["seller_ids"]):
                raise MissingEvidence("SELLER_UNVERIFIED")


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Implement the L3A coordinator and specialist-agent workflow here.

    The starter kit intentionally does not generate a fallback answer: submitting an
    invented answer or evidence reference would violate the evidence contract.

    ``gateway`` is idempotent and retries transient failures (see resilience.py):
    - ``await gateway.call(...)`` raises ``GatewayError`` when a source stays unreachable;
      the CLI then writes an ``insufficient_evidence`` fallback for the case.
    - ``await gateway.try_call(...)`` returns a ``ToolOutcome`` instead, so an agent can
      degrade (e.g. ``needs_investigation``) while keeping the evidence it did receive.
    An optional LLM goes through ``llm_gateway.build_llm_gateway_from_env()`` and must always
    be given a rule-based ``fallback``.
    """
    investigation = Investigation(case, gateway, trace)
    try:
        await investigation.investigate()
        investigation.verify()
        result = investigation.result
        result["evidence_refs"] = investigation.refs
        decision = "PASS"
    except MissingEvidence as exc:
        decision = str(exc)
        result = insufficient_evidence_output(case["case_id"], reason=decision,
                                              evidence_refs=investigation.refs)
        result["affected_entities"] = investigation.entities
        result["data_conflicts"] = investigation.result["data_conflicts"]
    investigation.event("verification_completed", "verifier", decision_code=decision,
                        evidence_refs=result["evidence_refs"])
    return result
