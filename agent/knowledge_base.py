import math
import re
from collections import Counter

# Realistic company KB — deliberately has some contradictions
# This is what makes RAG failures happen naturally
KNOWLEDGE_CHUNKS = [
    {
        "id": "KB-001",
        "topic": "returns",
        "text": "Physical products can be returned within 30 days of purchase for a full refund. Items must be unused and in original packaging. Digital products and software licenses are non-refundable once activated.",
    },
    {
        "id": "KB-002",
        "topic": "returns",
        "text": "Premium subscribers are eligible for extended returns up to 60 days. Standard return policy applies to all other customers. Contact support@company.com to initiate a return.",
    },
    {
        "id": "KB-003",
        "topic": "refunds",
        "text": "Refunds are processed within 5-7 business days to the original payment method. Partial refunds may be issued for opened items at the discretion of the support team.",
    },
    {
        "id": "KB-004",
        "topic": "shipping",
        "text": "Standard shipping takes 5-7 business days. Express shipping is available for $15 and delivers within 2 business days. Free shipping on orders over $50.",
    },
    {
        "id": "KB-005",
        "topic": "digital_products",
        "text": "Digital products include software licenses, e-books, and downloadable content. All digital sales are final. No refunds or exchanges are available for digital products under any circumstances.",
    },
    {
        "id": "KB-006",
        "topic": "account",
        "text": "Account cancellations must be requested 30 days before the next billing cycle. Pro-rated refunds are not available for mid-cycle cancellations. Data is retained for 90 days after cancellation.",
    },
    {
        "id": "KB-007",
        "topic": "liability",
        "text": "Enterprise liability caps are governed by the specific service addendum. Data processing services carry a separate liability cap of $50,000 as defined in Section 12.3. General service liability defaults to 12 months fees per Section 8.1. Both caps apply concurrently to their respective service types.",
    },
    {
        "id": "KB-008",
        "topic": "software_license",
        "text": "Software license returns are eligible if the license key has not been activated. Unactivated licenses may be returned within 60 days for premium subscribers and 30 days for standard subscribers. Proof of non-activation required.",
    },
    {
        "id": "KB-009",
        "topic": "insurance_billing",
        "text": "Insurance billing disputes must be submitted within 90 days of the charge date. Patients should provide their insurance explanation of benefits (EOB) document. Disputes are routed to the billing team, not general support. Expected resolution time is 5-10 business days.",
    },
    {
        "id": "KB-010",
        "topic": "enterprise_billing",
        "text": "Enterprise customers with loyalty discounts must have discount terms confirmed in writing by the sales team. Retroactive discounts require VP approval and cannot be applied to charges older than 60 days. Contact enterprise-support@company.com for escalation.",
    },
    {
        "id": "KB-011",
        "topic": "api_limits",
        "text": "Enterprise plan API rate limits are configured at account creation. Limit changes require a support ticket with business justification. Changes take effect within 24 hours. Historical usage data available in the developer dashboard.",
    },
]

_embeddings_cache = None

def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_]+", text.lower())


def _vectorize(text: str) -> Counter:
    return Counter(_tokenize(text))


def _cosine_sim(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    overlap = set(a.keys()) & set(b.keys())
    dot = sum(a[t] * b[t] for t in overlap)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve(query: str, top_k: int = 2) -> list[dict]:
    """Retrieve top_k chunks most relevant to query with local lexical similarity."""
    query_vec = _vectorize(query)
    results = []
    for chunk in KNOWLEDGE_CHUNKS:
        score = _cosine_sim(query_vec, _vectorize(chunk["text"]))
        results.append({**chunk, "relevance_score": round(float(score), 4)})

    results.sort(key=lambda x: x["relevance_score"], reverse=True)
    return results[:top_k]


def clear_cache():
    global _embeddings_cache
    _embeddings_cache = None
