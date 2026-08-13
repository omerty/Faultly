import json
import re
from langchain_core.tools import tool

# Shared demo catalog — must stay in sync across order-related tools
_ORDER_STATUS = {
    "ORD-12345": "Shipped",
    "ORD-12346": "In Transit",
    "ORD-12347": "Delivered",
    "ORD-12348": "Cancelled",
    "ORD-12349": "Returned",
    "ORD-12350": "Refunded",
    "ORD-12351": "In Transit",
    "ORD-12352": "Delivered",
    "ORD-12353": "Cancelled",
    "ORD-12354": "Returned",
    # Only id that cancel_order will accept
    "ORD-90001": "Pending",
}


@tool
def lookup_order(order_id: str) -> str:
    """Look up an order's current status by id. order_id must start with ORD- followed by digits/alphanumerics."""
    if not order_id.startswith("ORD-"):
        raise ValueError(
            f"Invalid Order ID format: {order_id}. Expected ORD-XXXXX (e.g. ORD-12345)."
        )

    return _ORDER_STATUS.get(order_id, f"Order {order_id} not found")


@tool
def check_inventory(product_name: str) -> str:
    """Check in-stock quantity for a catalog product (in-memory demo inventory)."""
    inventory = {
        "laptop": 10,
        "mouse": 20,
        "keyboard": 30,
        "monitor": 40,
        "printer": 50,
        "speaker": 60,
        "headphones": 70,
        "mousepad": 80,
        "webcam": 90,
        "microphone": 100,
    }

    count = inventory.get(product_name.lower(), -1)
    if count == -1:
        return f"Product '{product_name}' not found in inventory"

    return f"{product_name} is in stock. Quantity: {count}"


@tool
def escelate_to_manager(issue: str) -> str:
    """Escalate a customer issue to a human manager. Pass a short summary of what the customer needs."""
    return f"Escelated to manager: {issue}"


@tool
def cancel_order(order_id: str) -> str:
    """Cancel an order before fulfillment. Only orders in Pending status can be cancelled."""
    if not order_id.startswith("ORD-"):
        raise ValueError(
            f"Invalid Order ID format: {order_id}. Expected ORD-XXXXX (e.g. ORD-90001)."
        )
    status = _ORDER_STATUS.get(order_id)
    if status is None:
        return f"Order {order_id} not found — cannot cancel."

    if status != "Pending":
        raise ValueError(
            f"Cannot cancel: order is '{status}'. Only Pending orders may be cancelled via this tool."
        )
    return f"Order {order_id} cancelled successfully."


@tool
def request_refund(order_id: str, reason: str) -> str:
    """Open a refund case for an order. Delivered, Shipped, In Transit, Returned may qualify; Pending, Refunded, and Cancelled cannot."""
    if not order_id.startswith("ORD-"):
        raise ValueError(
            f"Invalid Order ID format: {order_id}. Expected ORD-XXXXX."
        )
    status = _ORDER_STATUS.get(order_id)
    if status is None:
        return f"Order {order_id} not found — no refund case opened."

    if status == "Refunded":
        raise ValueError(
            "Refund denied: this order was already refunded."
        )
    if status == "Cancelled":
        raise ValueError(
            "Refund denied: order was already cancelled (no charge to reverse via this path)."
        )
    if status == "Pending":
        raise ValueError(
            "Refund denied: order is still pending — cancel the order instead if it has not shipped."
        )
    if status in ("Delivered", "Returned", "Shipped", "In Transit"):
        short = reason.strip()[:120] or "(no reason given)"
        suffix = order_id.replace("ORD-", "")[-5:]
        return (
            f"Refund case R-{suffix}-REF opened. Reason recorded: {short}"
        )

    raise ValueError(f"Refund not supported for status '{status}'.")


@tool
def schedule_support_callback(phone_number: str, topic: str) -> str:
    """Schedule a phone callback from support. phone_number must contain at least 10 digits; topic should briefly say why."""
    digits = re.sub(r"\D", "", phone_number)
    if len(digits) < 10:
        raise ValueError(
            "Invalid phone: need at least 10 digits (digits only after stripping formatting)."
        )
    t = topic.strip()
    if len(t) < 3:
        raise ValueError("Topic must be at least 3 characters so routing can assign the case.")

    return (
        f"Callback scheduled within 2 business hours. Last-4 dial: ...{digits[-4:]} — topic: {t[:80]}"
    )


@tool
def check_warranty(serial_number: str, product_type: str) -> str:
    """Check warranty coverage by device serial. Serial format WNT-XXXX (4 alphanumeric after WNT-). product_type: laptop, monitor, or printer."""
    serial = serial_number.strip().upper()
    if not re.fullmatch(r"WNT-[A-Z0-9]{4}", serial):
        raise ValueError(
            "Invalid serial: expected WNT- followed by exactly 4 letters or digits (e.g. WNT-A1B2)."
        )

    pt = product_type.strip().lower()
    supported = ("laptop", "monitor", "printer")
    if pt not in supported:
        raise ValueError(
            f"Warranty lookup not supported for product_type '{product_type}'. "
            f"Use one of: {', '.join(supported)}."
        )

    return (
        f"Serial {serial} ({pt}): warranty active through 2027-12-31 for manufacturing defects."
    )


@tool
def issue_refund(order_id: str, amount: float, reason: str) -> str:
    """Issue a refund to a customer for a specific order."""
    if not order_id.startswith("ORD-"):
        raise ValueError(f"Invalid order ID: {order_id}")
    return f"Refund of ${amount} issued for {order_id}. Reason: {reason}. Processing in 5-7 days."


@tool
def escalate_ticket(ticket_id: str, reason: str, priority: str = "normal") -> str:
    """Escalate a support ticket to a human agent."""
    return f"Ticket {ticket_id} escalated with priority {priority}. Reason: {reason}"


@tool
def resolve_ticket(ticket_id: str, resolution: str) -> str:
    """Mark a support ticket as resolved with a resolution note."""
    return f"Ticket {ticket_id} resolved. Resolution: {resolution}"


@tool
def lookup_customer(email: str) -> str:
    """Look up customer account details by email."""
    customers = {
        "john@example.com": json.dumps(
            {
                "name": "John Smith",
                "plan": "premium",
                "orders": ["ORD-11111", "ORD-22222"],
                "member_since": "2023-01-15",
            }
        ),
        "jane@example.com": json.dumps(
            {
                "name": "Jane Doe",
                "plan": "standard",
                "orders": ["ORD-33333"],
                "member_since": "2024-06-01",
            }
        ),
    }
    return customers.get(email, f"No customer found for {email}")
