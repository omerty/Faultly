from langgraph.prebuilt import create_react_agent

from agent.llm import build_chat_llm
from agent.tools import (
    cancel_order,
    check_inventory,
    check_warranty,
    escelate_to_manager,
    lookup_order,
    request_refund,
    schedule_support_callback,
)

# Groq (and other providers) reject requests if the model emits a tool name that
# was not registered. A strict system prompt reduces hallucinated tools like
# brave_search or web_search.
AGENT_SYSTEM_PROMPT = """You are a customer-support agent with a fixed toolset.

Allowed tools ONLY (exact names below — nothing else exists; no internet search APIs):
1. lookup_order(order_id): order status lookup; order id must start with ORD-
2. check_inventory(product_name): stock quantities for demo catalog SKUs (laptop, keyboard, ...)
3. escelate_to_manager(issue): escalate unresolved issues with a concise summary
4. cancel_order(order_id): ONLY works if the order status is Pending (demo: ORD-90001).
5. request_refund(order_id, reason): refund rules — cannot refund Pending (cancel instead), Cancelled, or already Refunded
6. schedule_support_callback(phone_number, topic): schedule call — phone needs ≥10 digits; topic ≥3 chars
7. check_warranty(serial_number, product_type): serial MUST look like WNT- plus 4 alphanumeric; product_type laptop|monitor|printer

Rules:
- Do NOT invent web_search, brave_search, or any external tool.
- Prefer the smallest set of tools to answer the user; cite tool outputs in your reply.
- If the user only gives vague order wording, clarify or interpret into ORD- format when reasonable.
"""


def build_agent():
    llm = build_chat_llm()

    tools = [
        lookup_order,
        check_inventory,
        cancel_order,
        request_refund,
        schedule_support_callback,
        check_warranty,
        escelate_to_manager,
    ]
    return create_react_agent(llm, tools, prompt=AGENT_SYSTEM_PROMPT)
