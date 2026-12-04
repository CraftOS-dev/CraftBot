"""Stripe action surface.

Mirrors the Stripe client in
``craftos_integrations/providers/stripe/__init__.py`` 1:1. Sub-sets are
prefixed with ``stripe_`` per the action_set convention; the ``stripe``
umbrella tags the high-value 20% the agent should reach for by default.

Conventions:

- **Amounts are integers in the smallest currency unit.** $10.00 USD → 1000.
  See INTEGRATION.md for the per-currency exponent rules.
- **IDs are strings with stable prefixes.** ``cus_…`` (customer), ``pi_…``
  (payment intent), ``in_…`` (invoice), ``sub_…`` (subscription), etc. See
  INTEGRATION.md for the full prefix table.
- **``expand`` is comma-separated and resolves nested objects in one call**
  (``customer,latest_invoice,default_payment_method``).
- **Search uses Stripe's query language** (``email:'jane@example.com'``,
  ``metadata['order_id']:'42'``, ``status:'succeeded'``), NOT free-text. See
  INTEGRATION.md for the operator table.

Every helper import is inside the function body because the action framework
exec()'s each handler in a fresh namespace.
"""

from agent_core import action


# ==================================================================
# Customers (stripe_customers)
# ==================================================================


@action(
    name="list_stripe_customers",
    description="List Stripe customers. Filter by email, created window. Cursor pagination via 'starting_after' from previous response's data[-1].id.",
    action_sets=["stripe_customers", "stripe"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100, default 10).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor — ID of the last item from the previous page.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor for backwards pagination.",
            "example": "",
        },
        "email": {
            "type": "string",
            "required": False,
            "description": "Exact-match email filter.",
            "example": "jane@example.com",
        },
        "created_gte": {
            "type": "integer",
            "required": False,
            "description": "Created at or after this UNIX timestamp.",
            "example": 1717200000,
        },
        "created_lte": {
            "type": "integer",
            "required": False,
            "description": "Created at or before this UNIX timestamp.",
            "example": 1719792000,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand (e.g. 'default_source,subscriptions').",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="email",
    integration="stripe",
)
async def list_stripe_customers(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_customers",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        email=input_data.get("email") or None,
        created_gte=input_data.get("created_gte"),
        created_lte=input_data.get("created_lte"),
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_customer",
    description="Retrieve a Stripe customer by ID.",
    action_sets=["stripe_customers", "stripe"],
    input_schema={
        "customer_id": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "default_source,invoice_settings.default_payment_method",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer_id",
    integration="stripe",
)
async def get_stripe_customer(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_customer",
        customer_id=input_data["customer_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_customer",
    description="Create a Stripe customer. At minimum pass email or name. Returns the new cus_… ID. Returns only {id, status}.",
    action_sets=["stripe_customers", "stripe"],
    input_schema={
        "email": {
            "type": "string",
            "required": False,
            "description": "Customer email.",
            "example": "jane@example.com",
        },
        "name": {
            "type": "string",
            "required": False,
            "description": "Customer full name.",
            "example": "Jane Doe",
        },
        "phone": {
            "type": "string",
            "required": False,
            "description": "Phone number (E.164 recommended).",
            "example": "+15551234567",
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Internal description / note.",
            "example": "Imported from CSV 2026-06-14",
        },
        "address": {
            "type": "object",
            "required": False,
            "description": "Billing address (line1, line2, city, state, postal_code, country).",
            "example": {"line1": "1 Main St", "city": "Springfield", "country": "US"},
        },
        "shipping": {
            "type": "object",
            "required": False,
            "description": "Shipping object: {name, phone, address}.",
            "example": {
                "name": "Jane Doe",
                "address": {"line1": "1 Main St", "country": "US"},
            },
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary key/value labels.",
            "example": {"crm_id": "12345"},
        },
        "payment_method": {
            "type": "string",
            "required": False,
            "description": "Default payment method to attach.",
            "example": "",
        },
        "invoice_settings": {
            "type": "object",
            "required": False,
            "description": "Defaults applied to future invoices.",
            "example": {"default_payment_method": "pm_xxx"},
        },
        "tax_exempt": {
            "type": "string",
            "required": False,
            "description": "'none' | 'exempt' | 'reverse'.",
            "example": "none",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key — pass the same key on a retry to dedupe.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="email",
    integration="stripe",
)
async def create_stripe_customer(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_customer",
        email=input_data.get("email") or None,
        name=input_data.get("name") or None,
        phone=input_data.get("phone") or None,
        description=input_data.get("description") or None,
        address=input_data.get("address") or None,
        shipping=input_data.get("shipping") or None,
        metadata=input_data.get("metadata") or None,
        payment_method=input_data.get("payment_method") or None,
        invoice_settings=input_data.get("invoice_settings") or None,
        tax_exempt=input_data.get("tax_exempt") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_customer",
    description="Update a Stripe customer. 'properties' is the flat update dict (email, name, phone, address, metadata, …). Returns only {id, status}.",
    action_sets=["stripe_customers", "stripe"],
    input_schema={
        "customer_id": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"email": "new@example.com", "metadata": {"vip": "true"}},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_customer(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_customer",
        customer_id=input_data["customer_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="delete_stripe_customer",
    description="Permanently delete a Stripe customer. Charges and invoices already tied to the customer are preserved. This action is irreversible.",
    action_sets=["stripe_customers"],
    input_schema={
        "customer_id": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_NffrFeUfNV2Hib",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    parallelizable=False,
    display_param="customer_id",
    integration="stripe",
)
async def delete_stripe_customer(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    return await run_client(
        "stripe",
        "delete_customer",
        customer_id=input_data["customer_id"],
    )


@action(
    name="search_stripe_customers",
    description="Search Stripe customers using Stripe's query language. Examples: \"email:'jane@example.com'\", \"name~'jane' AND metadata['vip']:'true'\". NOT free text — every clause names a property.",
    action_sets=["stripe_customers", "stripe"],
    input_schema={
        "query": {
            "type": "string",
            "required": True,
            "description": "Stripe query language clause. Operators: ':' (equal), '~' (contains), AND, OR.",
            "example": "email:'jane@example.com'",
        },
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100, default 10).",
            "example": 10,
        },
        "page": {
            "type": "string",
            "required": False,
            "description": "Pagination page token from previous response.next_page.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="query",
    integration="stripe",
)
async def search_stripe_customers(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "search_customers",
        query=input_data["query"],
        limit=input_data.get("limit", 10),
        page=input_data.get("page") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


# ==================================================================
# Payments — PaymentIntents, Charges, Refunds (stripe_payments)
# ==================================================================


@action(
    name="list_stripe_payment_intents",
    description="List PaymentIntents. Filter by customer, created window. Cursor pagination via 'starting_after'.",
    action_sets=["stripe_payments", "stripe"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100, default 10).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific customer.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "created_gte": {
            "type": "integer",
            "required": False,
            "description": "Created >= UNIX timestamp.",
            "example": 0,
        },
        "created_lte": {
            "type": "integer",
            "required": False,
            "description": "Created <= UNIX timestamp.",
            "example": 0,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "data.customer,data.latest_charge",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_payment_intents(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_payment_intents",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        created_gte=input_data.get("created_gte") or None,
        created_lte=input_data.get("created_lte") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_payment_intent",
    description="Retrieve a PaymentIntent by ID.",
    action_sets=["stripe_payments"],
    input_schema={
        "payment_intent_id": {
            "type": "string",
            "required": True,
            "description": "PaymentIntent ID.",
            "example": "pi_3MtwBwLkdIwHu7ix28a3tqPa",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "customer,latest_charge",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="payment_intent_id",
    integration="stripe",
)
async def get_stripe_payment_intent(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_payment_intent",
        payment_intent_id=input_data["payment_intent_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_payment_intent",
    description="Create a PaymentIntent. 'amount' is in the smallest currency unit ($10 USD = 1000). Defaults to automatic_payment_methods when neither payment_method nor payment_method_types is set. Returns only {id, status}.",
    action_sets=["stripe_payments", "stripe"],
    input_schema={
        "amount": {
            "type": "integer",
            "required": True,
            "description": "Amount in smallest currency unit (cents for USD).",
            "example": 2000,
        },
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase. Defaults to integration 'default_currency'.",
            "example": "usd",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Customer ID for off-session future payments.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "payment_method": {
            "type": "string",
            "required": False,
            "description": "Existing payment method to attach.",
            "example": "",
        },
        "payment_method_types": {
            "type": "array",
            "required": False,
            "description": "Allowed payment method types. Mutually exclusive with automatic_payment_methods.",
            "example": ["card"],
        },
        "automatic_payment_methods": {
            "type": "object",
            "required": False,
            "description": "Enable Stripe's automatic method picker.",
            "example": {"enabled": True},
        },
        "confirm": {
            "type": "boolean",
            "required": False,
            "description": "Confirm immediately. Requires payment_method.",
            "example": False,
        },
        "capture_method": {
            "type": "string",
            "required": False,
            "description": "'automatic' or 'manual' (capture later).",
            "example": "automatic",
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Internal description.",
            "example": "Order #42",
        },
        "receipt_email": {
            "type": "string",
            "required": False,
            "description": "Email to send receipt to on success.",
            "example": "",
        },
        "setup_future_usage": {
            "type": "string",
            "required": False,
            "description": "'on_session' | 'off_session' — save method for later.",
            "example": "",
        },
        "statement_descriptor": {
            "type": "string",
            "required": False,
            "description": "Appears on customer's bank statement.",
            "example": "",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary key/value labels.",
            "example": {"order_id": "42"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="description",
    integration="stripe",
)
async def create_stripe_payment_intent(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_payment_intent",
        amount=input_data["amount"],
        currency=input_data.get("currency") or None,
        customer=input_data.get("customer") or None,
        payment_method=input_data.get("payment_method") or None,
        payment_method_types=input_data.get("payment_method_types") or None,
        automatic_payment_methods=input_data.get("automatic_payment_methods") or None,
        confirm=input_data.get("confirm"),
        capture_method=input_data.get("capture_method") or None,
        description=input_data.get("description") or None,
        receipt_email=input_data.get("receipt_email") or None,
        setup_future_usage=input_data.get("setup_future_usage") or None,
        statement_descriptor=input_data.get("statement_descriptor") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_payment_intent",
    description="Update a PaymentIntent's properties (amount, metadata, description, etc.). Cannot update once succeeded. Returns only {id, status}.",
    action_sets=["stripe_payments"],
    input_schema={
        "payment_intent_id": {
            "type": "string",
            "required": True,
            "description": "PaymentIntent ID.",
            "example": "pi_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"amount": 3000, "metadata": {"updated_by": "agent"}},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_payment_intent(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_payment_intent",
        payment_intent_id=input_data["payment_intent_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="confirm_stripe_payment_intent",
    description="Confirm a PaymentIntent server-side. For off-session repeat charges or completing a flow started client-side. May return 'requires_action' (3DS/SCA). Returns only {id, status}.",
    action_sets=["stripe_payments"],
    input_schema={
        "payment_intent_id": {
            "type": "string",
            "required": True,
            "description": "PaymentIntent ID.",
            "example": "pi_…",
        },
        "payment_method": {
            "type": "string",
            "required": False,
            "description": "Payment method to use.",
            "example": "pm_…",
        },
        "return_url": {
            "type": "string",
            "required": False,
            "description": "URL to redirect to after authentication.",
            "example": "https://example.com/return",
        },
        "off_session": {
            "type": "boolean",
            "required": False,
            "description": "True for charging a saved method without customer present.",
            "example": True,
        },
        "setup_future_usage": {
            "type": "string",
            "required": False,
            "description": "'on_session' | 'off_session'.",
            "example": "",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payment_intent_id",
    integration="stripe",
)
async def confirm_stripe_payment_intent(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "confirm_payment_intent",
        payment_intent_id=input_data["payment_intent_id"],
        payment_method=input_data.get("payment_method") or None,
        return_url=input_data.get("return_url") or None,
        off_session=input_data.get("off_session"),
        setup_future_usage=input_data.get("setup_future_usage") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="capture_stripe_payment_intent",
    description="Capture funds for a PaymentIntent previously authorized with capture_method='manual'. Optional partial capture via amount_to_capture. Returns only {id, status}.",
    action_sets=["stripe_payments", "stripe"],
    input_schema={
        "payment_intent_id": {
            "type": "string",
            "required": True,
            "description": "PaymentIntent ID.",
            "example": "pi_…",
        },
        "amount_to_capture": {
            "type": "integer",
            "required": False,
            "description": "Partial capture amount in smallest unit. Omit to capture the full amount.",
            "example": 0,
        },
        "statement_descriptor": {
            "type": "string",
            "required": False,
            "description": "Override statement descriptor for this capture.",
            "example": "",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payment_intent_id",
    integration="stripe",
)
async def capture_stripe_payment_intent(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "capture_payment_intent",
        payment_intent_id=input_data["payment_intent_id"],
        amount_to_capture=input_data.get("amount_to_capture") or None,
        statement_descriptor=input_data.get("statement_descriptor") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="cancel_stripe_payment_intent",
    description="Cancel a PaymentIntent. Only allowed for PIs in requires_payment_method, requires_capture, requires_confirmation, or requires_action. Returns only {id, status}.",
    action_sets=["stripe_payments"],
    input_schema={
        "payment_intent_id": {
            "type": "string",
            "required": True,
            "description": "PaymentIntent ID.",
            "example": "pi_…",
        },
        "cancellation_reason": {
            "type": "string",
            "required": False,
            "description": "'duplicate' | 'fraudulent' | 'requested_by_customer' | 'abandoned'.",
            "example": "requested_by_customer",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payment_intent_id",
    integration="stripe",
)
async def cancel_stripe_payment_intent(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "cancel_payment_intent",
        payment_intent_id=input_data["payment_intent_id"],
        cancellation_reason=input_data.get("cancellation_reason") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="search_stripe_payment_intents",
    description="Search PaymentIntents with Stripe's query language. Example: \"status:'succeeded' AND amount>1000\".",
    action_sets=["stripe_payments"],
    input_schema={
        "query": {
            "type": "string",
            "required": True,
            "description": "Stripe query clause.",
            "example": "status:'succeeded' AND amount>1000",
        },
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "page": {
            "type": "string",
            "required": False,
            "description": "Pagination page token.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="query",
    integration="stripe",
)
async def search_stripe_payment_intents(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "search_payment_intents",
        query=input_data["query"],
        limit=input_data.get("limit", 10),
        page=input_data.get("page") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="list_stripe_charges",
    description="List Charges (legacy direct-charge view). Filter by customer, payment_intent, or transfer_group.",
    action_sets=["stripe_payments"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific customer.",
            "example": "",
        },
        "payment_intent": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific PaymentIntent.",
            "example": "",
        },
        "transfer_group": {
            "type": "string",
            "required": False,
            "description": "Filter to a transfer_group label.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_charges(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_charges",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        payment_intent=input_data.get("payment_intent") or None,
        transfer_group=input_data.get("transfer_group") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_charge",
    description="Retrieve a Charge by ID.",
    action_sets=["stripe_payments"],
    input_schema={
        "charge_id": {
            "type": "string",
            "required": True,
            "description": "Charge ID.",
            "example": "ch_3MtwBwLkdIwHu7ix28a3tqPa",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "customer,payment_intent",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="charge_id",
    integration="stripe",
)
async def get_stripe_charge(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_charge",
        charge_id=input_data["charge_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_refund",
    description="Refund a PaymentIntent or Charge. Pass exactly ONE of payment_intent / charge. Omit 'amount' for a full refund. Returns only {id, status}.",
    action_sets=["stripe_payments", "stripe"],
    input_schema={
        "payment_intent": {
            "type": "string",
            "required": False,
            "description": "PaymentIntent ID to refund. Mutually exclusive with 'charge'.",
            "example": "pi_…",
        },
        "charge": {
            "type": "string",
            "required": False,
            "description": "Charge ID to refund. Mutually exclusive with 'payment_intent'.",
            "example": "",
        },
        "amount": {
            "type": "integer",
            "required": False,
            "description": "Partial refund amount in smallest currency unit. Omit for full refund.",
            "example": 0,
        },
        "reason": {
            "type": "string",
            "required": False,
            "description": "'duplicate' | 'fraudulent' | 'requested_by_customer'.",
            "example": "requested_by_customer",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {"ticket_id": "T-42"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payment_intent",
    integration="stripe",
)
async def create_stripe_refund(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_refund",
        payment_intent=input_data.get("payment_intent") or None,
        charge=input_data.get("charge") or None,
        amount=input_data.get("amount") or None,
        reason=input_data.get("reason") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="get_stripe_refund",
    description="Retrieve a Refund by ID.",
    action_sets=["stripe_payments"],
    input_schema={
        "refund_id": {
            "type": "string",
            "required": True,
            "description": "Refund ID.",
            "example": "re_3MtwBwLkdIwHu7ix28a3tqPa",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="refund_id",
    integration="stripe",
)
async def get_stripe_refund(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_refund",
        refund_id=input_data["refund_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="list_stripe_refunds",
    description="List Refunds, optionally scoped to a PaymentIntent or Charge.",
    action_sets=["stripe_payments"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "payment_intent": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific PaymentIntent.",
            "example": "",
        },
        "charge": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific Charge.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="payment_intent",
    integration="stripe",
)
async def list_stripe_refunds(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_refunds",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        payment_intent=input_data.get("payment_intent") or None,
        charge=input_data.get("charge") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


# ==================================================================
# Payment methods (stripe_payment_methods)
# ==================================================================


@action(
    name="list_stripe_payment_methods",
    description="List PaymentMethods. If customer is set, lists methods attached to that customer; otherwise lists across the account.",
    action_sets=["stripe_payment_methods"],
    input_schema={
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a customer's attached methods.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "type": {
            "type": "string",
            "required": False,
            "description": "Payment method type ('card', 'us_bank_account', 'sepa_debit', …). Default 'card'.",
            "example": "card",
        },
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_payment_methods(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_payment_methods",
        customer=input_data.get("customer") or None,
        type=input_data.get("type") or "card",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_payment_method",
    description="Retrieve a PaymentMethod by ID.",
    action_sets=["stripe_payment_methods"],
    input_schema={
        "payment_method_id": {
            "type": "string",
            "required": True,
            "description": "PaymentMethod ID.",
            "example": "pm_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="payment_method_id",
    integration="stripe",
)
async def get_stripe_payment_method(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_payment_method",
        payment_method_id=input_data["payment_method_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="attach_stripe_payment_method",
    description="Attach a PaymentMethod to a Customer so it can be used for future off-session charges. Returns only {id, status}.",
    action_sets=["stripe_payment_methods"],
    input_schema={
        "payment_method_id": {
            "type": "string",
            "required": True,
            "description": "PaymentMethod ID.",
            "example": "pm_…",
        },
        "customer": {
            "type": "string",
            "required": True,
            "description": "Customer to attach to.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payment_method_id",
    integration="stripe",
)
async def attach_stripe_payment_method(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "attach_payment_method",
        payment_method_id=input_data["payment_method_id"],
        customer=input_data["customer"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="detach_stripe_payment_method",
    description="Detach a PaymentMethod from its Customer. Future charges against it will fail. Returns only {id, status}.",
    action_sets=["stripe_payment_methods"],
    input_schema={
        "payment_method_id": {
            "type": "string",
            "required": True,
            "description": "PaymentMethod ID.",
            "example": "pm_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payment_method_id",
    integration="stripe",
)
async def detach_stripe_payment_method(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "detach_payment_method",
        payment_method_id=input_data["payment_method_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_payment_method",
    description="Update a PaymentMethod's metadata or billing details. Card brand/number CANNOT be updated. Returns only {id, status}.",
    action_sets=["stripe_payment_methods"],
    input_schema={
        "payment_method_id": {
            "type": "string",
            "required": True,
            "description": "PaymentMethod ID.",
            "example": "pm_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {
                "billing_details": {"email": "new@example.com"},
                "metadata": {"label": "primary"},
            },
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_payment_method(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_payment_method",
        payment_method_id=input_data["payment_method_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Products + prices (stripe_products)
# ==================================================================


@action(
    name="list_stripe_products",
    description="List Products. Filter by active flag or an explicit IDs list.",
    action_sets=["stripe_products", "stripe"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Only active or only inactive.",
            "example": True,
        },
        "ids": {
            "type": "array",
            "required": False,
            "description": "Explicit list of product IDs to fetch.",
            "example": ["prod_…"],
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "data.default_price",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="ids",
    integration="stripe",
)
async def list_stripe_products(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_products",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        active=input_data.get("active"),
        ids=input_data.get("ids") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_product",
    description="Retrieve a Product by ID.",
    action_sets=["stripe_products"],
    input_schema={
        "product_id": {
            "type": "string",
            "required": True,
            "description": "Product ID.",
            "example": "prod_NWjs8kKbJWmuuc",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "default_price",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="product_id",
    integration="stripe",
)
async def get_stripe_product(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_product",
        product_id=input_data["product_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_product",
    description="Create a Product. Pass default_price_data to create the product and its first price atomically. Returns only {id, status}.",
    action_sets=["stripe_products", "stripe"],
    input_schema={
        "name": {
            "type": "string",
            "required": True,
            "description": "Product name (required).",
            "example": "Standard Plan",
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Marketing description.",
            "example": "Up to 5 seats",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Whether the product is active. Default True.",
            "example": True,
        },
        "images": {
            "type": "array",
            "required": False,
            "description": "Image URLs.",
            "example": ["https://example.com/img.png"],
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {"sku": "SP-001"},
        },
        "default_price_data": {
            "type": "object",
            "required": False,
            "description": "Inline price to create alongside the product.",
            "example": {
                "currency": "usd",
                "unit_amount": 1000,
                "recurring": {"interval": "month"},
            },
        },
        "shippable": {
            "type": "boolean",
            "required": False,
            "description": "Whether the product is shippable.",
            "example": False,
        },
        "statement_descriptor": {
            "type": "string",
            "required": False,
            "description": "Appears on bank statements.",
            "example": "",
        },
        "tax_code": {
            "type": "string",
            "required": False,
            "description": "Stripe Tax code (txcd_…).",
            "example": "",
        },
        "unit_label": {
            "type": "string",
            "required": False,
            "description": "Singular noun for a unit (e.g. 'seat').",
            "example": "seat",
        },
        "url": {
            "type": "string",
            "required": False,
            "description": "Public product URL.",
            "example": "",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="name",
    integration="stripe",
)
async def create_stripe_product(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_product",
        name=input_data["name"],
        description=input_data.get("description") or None,
        active=input_data.get("active"),
        images=input_data.get("images") or None,
        metadata=input_data.get("metadata") or None,
        default_price_data=input_data.get("default_price_data") or None,
        shippable=input_data.get("shippable"),
        statement_descriptor=input_data.get("statement_descriptor") or None,
        tax_code=input_data.get("tax_code") or None,
        unit_label=input_data.get("unit_label") or None,
        url=input_data.get("url") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_product",
    description="Update a Product's properties. Returns only {id, status}.",
    action_sets=["stripe_products"],
    input_schema={
        "product_id": {
            "type": "string",
            "required": True,
            "description": "Product ID.",
            "example": "prod_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"name": "Pro Plan", "active": True},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_product(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_product",
        product_id=input_data["product_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="delete_stripe_product",
    description="Delete a Product. Only allowed if it has no associated Prices. Otherwise mark it active=False via update.",
    action_sets=["stripe_products"],
    input_schema={
        "product_id": {
            "type": "string",
            "required": True,
            "description": "Product ID.",
            "example": "prod_…",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    parallelizable=False,
    display_param="product_id",
    integration="stripe",
)
async def delete_stripe_product(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    return await run_client(
        "stripe",
        "delete_product",
        product_id=input_data["product_id"],
    )


@action(
    name="list_stripe_prices",
    description="List Prices, optionally scoped to a product. Filter recurring vs one_time via 'type', cadence via 'recurring_interval'.",
    action_sets=["stripe_products"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Only active or only inactive.",
            "example": True,
        },
        "product": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific product.",
            "example": "prod_…",
        },
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase filter.",
            "example": "usd",
        },
        "type": {
            "type": "string",
            "required": False,
            "description": "'one_time' | 'recurring'.",
            "example": "recurring",
        },
        "recurring_interval": {
            "type": "string",
            "required": False,
            "description": "'day' | 'week' | 'month' | 'year'.",
            "example": "month",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "data.product",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="product",
    integration="stripe",
)
async def list_stripe_prices(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_prices",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        active=input_data.get("active"),
        product=input_data.get("product") or None,
        currency=input_data.get("currency") or None,
        type=input_data.get("type") or None,
        recurring_interval=input_data.get("recurring_interval") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_price",
    description="Retrieve a Price by ID.",
    action_sets=["stripe_products"],
    input_schema={
        "price_id": {
            "type": "string",
            "required": True,
            "description": "Price ID.",
            "example": "price_1MoBy5LkdIwHu7ixZhnattbh",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "product",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="price_id",
    integration="stripe",
)
async def get_stripe_price(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_price",
        price_id=input_data["price_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_price",
    description="Create a Price for an existing Product (or set product_data inline). Pass 'recurring' for subscriptions, omit for one-time. unit_amount is in smallest currency unit. Returns only {id, status}.",
    action_sets=["stripe_products", "stripe"],
    input_schema={
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase. Defaults to integration default_currency.",
            "example": "usd",
        },
        "product": {
            "type": "string",
            "required": False,
            "description": "Existing Product ID. Mutually exclusive with product_data.",
            "example": "prod_…",
        },
        "product_data": {
            "type": "object",
            "required": False,
            "description": "Inline product to create.",
            "example": {"name": "New product"},
        },
        "unit_amount": {
            "type": "integer",
            "required": False,
            "description": "Price in smallest currency unit.",
            "example": 1000,
        },
        "unit_amount_decimal": {
            "type": "string",
            "required": False,
            "description": "Decimal price (e.g. '1000.5'). Use when sub-cent precision is needed.",
            "example": "",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Whether the price is active.",
            "example": True,
        },
        "nickname": {
            "type": "string",
            "required": False,
            "description": "Internal label.",
            "example": "Monthly Standard",
        },
        "recurring": {
            "type": "object",
            "required": False,
            "description": "Recurring config: {interval: 'month', interval_count: 1, usage_type: 'licensed'}.",
            "example": {"interval": "month"},
        },
        "tax_behavior": {
            "type": "string",
            "required": False,
            "description": "'inclusive' | 'exclusive' | 'unspecified'.",
            "example": "unspecified",
        },
        "billing_scheme": {
            "type": "string",
            "required": False,
            "description": "'per_unit' | 'tiered'.",
            "example": "per_unit",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {"plan_id": "monthly_v2"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="unit_amount",
    integration="stripe",
)
async def create_stripe_price(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_price",
        currency=input_data.get("currency") or None,
        product=input_data.get("product") or None,
        product_data=input_data.get("product_data") or None,
        unit_amount=input_data.get("unit_amount") or None,
        unit_amount_decimal=input_data.get("unit_amount_decimal") or None,
        active=input_data.get("active"),
        nickname=input_data.get("nickname") or None,
        recurring=input_data.get("recurring") or None,
        tax_behavior=input_data.get("tax_behavior") or None,
        billing_scheme=input_data.get("billing_scheme") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_price",
    description="Update a Price. Most fields are immutable; nickname, active, metadata, tax_behavior are updatable. Returns only {id, status}.",
    action_sets=["stripe_products"],
    input_schema={
        "price_id": {
            "type": "string",
            "required": True,
            "description": "Price ID.",
            "example": "price_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"active": False, "nickname": "Legacy"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_price(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_price",
        price_id=input_data["price_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Invoices + invoice items (stripe_invoices)
# ==================================================================


@action(
    name="list_stripe_invoices",
    description="List Invoices. Filter by customer, subscription, status (draft/open/paid/void/uncollectible), or created window.",
    action_sets=["stripe_invoices", "stripe"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific customer.",
            "example": "",
        },
        "subscription": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific subscription.",
            "example": "",
        },
        "status": {
            "type": "string",
            "required": False,
            "description": "'draft' | 'open' | 'paid' | 'uncollectible' | 'void'.",
            "example": "open",
        },
        "collection_method": {
            "type": "string",
            "required": False,
            "description": "'charge_automatically' | 'send_invoice'.",
            "example": "",
        },
        "created_gte": {
            "type": "integer",
            "required": False,
            "description": "Created >= UNIX timestamp.",
            "example": 0,
        },
        "created_lte": {
            "type": "integer",
            "required": False,
            "description": "Created <= UNIX timestamp.",
            "example": 0,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "data.customer,data.subscription",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_invoices(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_invoices",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        subscription=input_data.get("subscription") or None,
        status=input_data.get("status") or None,
        collection_method=input_data.get("collection_method") or None,
        created_gte=input_data.get("created_gte") or None,
        created_lte=input_data.get("created_lte") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_invoice",
    description="Retrieve an Invoice by ID.",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID.",
            "example": "in_1MtwBwLkdIwHu7ix28a3tqPa",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "customer,subscription,charge",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="invoice_id",
    integration="stripe",
)
async def get_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_invoice",
        invoice_id=input_data["invoice_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_invoice",
    description="Create a draft Invoice for a customer. Add line items first via create_stripe_invoice_item, then finalize via finalize_stripe_invoice. Returns only {id, status}.",
    action_sets=["stripe_invoices", "stripe"],
    input_schema={
        "customer": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "auto_advance": {
            "type": "boolean",
            "required": False,
            "description": "Stripe finalizes + collects automatically.",
            "example": False,
        },
        "collection_method": {
            "type": "string",
            "required": False,
            "description": "'charge_automatically' | 'send_invoice'.",
            "example": "send_invoice",
        },
        "days_until_due": {
            "type": "integer",
            "required": False,
            "description": "Required if collection_method='send_invoice'.",
            "example": 30,
        },
        "due_date": {
            "type": "integer",
            "required": False,
            "description": "Explicit due date (UNIX timestamp). Alternative to days_until_due.",
            "example": 0,
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Invoice description.",
            "example": "June consulting",
        },
        "footer": {
            "type": "string",
            "required": False,
            "description": "Footer on the rendered invoice.",
            "example": "",
        },
        "default_payment_method": {
            "type": "string",
            "required": False,
            "description": "PaymentMethod to use for charge_automatically.",
            "example": "",
        },
        "statement_descriptor": {
            "type": "string",
            "required": False,
            "description": "Appears on bank statement.",
            "example": "",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {"project_id": "P-42"},
        },
        "pending_invoice_items_behavior": {
            "type": "string",
            "required": False,
            "description": "'include' | 'exclude' pending invoice items.",
            "example": "include",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="description",
    integration="stripe",
)
async def create_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_invoice",
        customer=input_data["customer"],
        auto_advance=input_data.get("auto_advance"),
        collection_method=input_data.get("collection_method") or None,
        days_until_due=input_data.get("days_until_due") or None,
        due_date=input_data.get("due_date") or None,
        description=input_data.get("description") or None,
        footer=input_data.get("footer") or None,
        default_payment_method=input_data.get("default_payment_method") or None,
        statement_descriptor=input_data.get("statement_descriptor") or None,
        metadata=input_data.get("metadata") or None,
        pending_invoice_items_behavior=input_data.get("pending_invoice_items_behavior")
        or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_invoice",
    description="Update an Invoice. Most fields are only mutable while the invoice is in 'draft' status. Returns only {id, status}.",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID.",
            "example": "in_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"description": "Updated", "metadata": {"updated_by": "agent"}},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_invoice",
        invoice_id=input_data["invoice_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="delete_stripe_invoice",
    description="Permanently delete a DRAFT Invoice. Once finalized use void_stripe_invoice instead.",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID.",
            "example": "in_…",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    parallelizable=False,
    display_param="invoice_id",
    integration="stripe",
)
async def delete_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    return await run_client(
        "stripe",
        "delete_invoice",
        invoice_id=input_data["invoice_id"],
    )


@action(
    name="finalize_stripe_invoice",
    description="Finalize a draft Invoice — locks line items and computes totals. Once finalized the invoice is open and can be sent or paid. Returns only {id, status, hosted_invoice_url}.",
    action_sets=["stripe_invoices", "stripe"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID (must be draft).",
            "example": "in_…",
        },
        "auto_advance": {
            "type": "boolean",
            "required": False,
            "description": "After finalize, let Stripe handle collection automatically.",
            "example": True,
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {
            "type": "object",
            "description": "Only {id, status, hosted_invoice_url}.",
        },
    },
    parallelizable=False,
    display_param="invoice_id",
    integration="stripe",
)
async def finalize_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "finalize_invoice",
        invoice_id=input_data["invoice_id"],
        auto_advance=input_data.get("auto_advance"),
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "hosted_invoice_url"])


@action(
    name="send_stripe_invoice",
    description="Email a finalized Invoice to the customer. Only valid for invoices with collection_method='send_invoice'. Returns only {id, status, hosted_invoice_url}.",
    action_sets=["stripe_invoices", "stripe"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID (must be open / finalized).",
            "example": "in_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {
            "type": "object",
            "description": "Only {id, status, hosted_invoice_url}.",
        },
    },
    parallelizable=False,
    display_param="invoice_id",
    integration="stripe",
)
async def send_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "send_invoice",
        invoice_id=input_data["invoice_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "hosted_invoice_url"])


@action(
    name="pay_stripe_invoice",
    description="Attempt payment on an open Invoice. Optionally specify a payment method or mark paid_out_of_band for offline payments. Returns only {id, status}.",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID (must be open).",
            "example": "in_…",
        },
        "payment_method": {
            "type": "string",
            "required": False,
            "description": "Override default payment method.",
            "example": "",
        },
        "off_session": {
            "type": "boolean",
            "required": False,
            "description": "True for charging a saved method without customer present.",
            "example": True,
        },
        "paid_out_of_band": {
            "type": "boolean",
            "required": False,
            "description": "Mark as paid without actually charging (offline payment).",
            "example": False,
        },
        "forgive": {
            "type": "boolean",
            "required": False,
            "description": "Forgive any remaining balance after partial payment.",
            "example": False,
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="invoice_id",
    integration="stripe",
)
async def pay_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "pay_invoice",
        invoice_id=input_data["invoice_id"],
        payment_method=input_data.get("payment_method") or None,
        off_session=input_data.get("off_session"),
        paid_out_of_band=input_data.get("paid_out_of_band"),
        forgive=input_data.get("forgive"),
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="void_stripe_invoice",
    description="Void a finalized open Invoice. Irreversible. Use this to cancel a finalized invoice that should never be paid. Returns only {id, status}.",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID (must be open).",
            "example": "in_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="invoice_id",
    integration="stripe",
)
async def void_stripe_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "void_invoice",
        invoice_id=input_data["invoice_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="mark_stripe_invoice_uncollectible",
    description="Mark an open Invoice as uncollectible (write-off). The modern alternative to void for invoices you've decided not to collect. Returns only {id, status}.",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_id": {
            "type": "string",
            "required": True,
            "description": "Invoice ID (must be open).",
            "example": "in_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="invoice_id",
    integration="stripe",
)
async def mark_stripe_invoice_uncollectible(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "mark_invoice_uncollectible",
        invoice_id=input_data["invoice_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="get_stripe_upcoming_invoice",
    description="Preview the next invoice for a customer or subscription. Does NOT create anything in Stripe. Useful for showing 'what's next' or simulating subscription changes.",
    action_sets=["stripe_invoices"],
    input_schema={
        "customer": {
            "type": "string",
            "required": False,
            "description": "Customer ID.",
            "example": "cus_…",
        },
        "subscription": {
            "type": "string",
            "required": False,
            "description": "Subscription ID (alternative to customer).",
            "example": "",
        },
        "subscription_items": {
            "type": "array",
            "required": False,
            "description": "Hypothetical items to simulate a change.",
            "example": [],
        },
        "coupon": {
            "type": "string",
            "required": False,
            "description": "Coupon to apply to the simulated invoice.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def get_stripe_upcoming_invoice(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_upcoming_invoice",
        customer=input_data.get("customer") or None,
        subscription=input_data.get("subscription") or None,
        subscription_items=input_data.get("subscription_items") or None,
        coupon=input_data.get("coupon") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="list_stripe_invoice_items",
    description="List Invoice Items. Filter to a customer, an invoice, or pending (not yet attached to an invoice).",
    action_sets=["stripe_invoices"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific customer.",
            "example": "",
        },
        "invoice": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific invoice.",
            "example": "",
        },
        "pending": {
            "type": "boolean",
            "required": False,
            "description": "Only items not yet on an invoice.",
            "example": True,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_invoice_items(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_invoice_items",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        invoice=input_data.get("invoice") or None,
        pending=input_data.get("pending"),
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_invoice_item",
    description="Create an Invoice Item for a customer. If 'invoice' is set, attaches to that draft invoice; otherwise it's pending for the next invoice. Returns only {id, status}.",
    action_sets=["stripe_invoices", "stripe"],
    input_schema={
        "customer": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_…",
        },
        "invoice": {
            "type": "string",
            "required": False,
            "description": "Draft invoice to attach to. Omit for pending.",
            "example": "",
        },
        "amount": {
            "type": "integer",
            "required": False,
            "description": "Amount in smallest currency unit. Mutually exclusive with price.",
            "example": 2500,
        },
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase. Required when 'amount' is set.",
            "example": "usd",
        },
        "price": {
            "type": "string",
            "required": False,
            "description": "Price ID. Mutually exclusive with amount.",
            "example": "",
        },
        "quantity": {
            "type": "integer",
            "required": False,
            "description": "Quantity (default 1).",
            "example": 1,
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Line item description.",
            "example": "Consulting hour",
        },
        "discountable": {
            "type": "boolean",
            "required": False,
            "description": "Whether discounts apply.",
            "example": True,
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "tax_rates": {
            "type": "array",
            "required": False,
            "description": "Stripe tax rate IDs to apply.",
            "example": [],
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="description",
    integration="stripe",
)
async def create_stripe_invoice_item(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_invoice_item",
        customer=input_data["customer"],
        invoice=input_data.get("invoice") or None,
        amount=input_data.get("amount") or None,
        currency=input_data.get("currency") or None,
        price=input_data.get("price") or None,
        quantity=input_data.get("quantity") or None,
        description=input_data.get("description") or None,
        discountable=input_data.get("discountable"),
        metadata=input_data.get("metadata") or None,
        tax_rates=input_data.get("tax_rates") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="delete_stripe_invoice_item",
    description="Delete a pending Invoice Item (not yet finalized into an invoice).",
    action_sets=["stripe_invoices"],
    input_schema={
        "invoice_item_id": {
            "type": "string",
            "required": True,
            "description": "Invoice Item ID.",
            "example": "ii_…",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    parallelizable=False,
    display_param="invoice_item_id",
    integration="stripe",
)
async def delete_stripe_invoice_item(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    return await run_client(
        "stripe",
        "delete_invoice_item",
        invoice_item_id=input_data["invoice_item_id"],
    )


# ==================================================================
# Subscriptions (stripe_subscriptions)
# ==================================================================


@action(
    name="list_stripe_subscriptions",
    description="List Subscriptions. Filter by customer, price, status (active/past_due/canceled/etc.).",
    action_sets=["stripe_subscriptions", "stripe"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a customer.",
            "example": "",
        },
        "price": {
            "type": "string",
            "required": False,
            "description": "Filter to subscriptions containing a price.",
            "example": "",
        },
        "status": {
            "type": "string",
            "required": False,
            "description": "'active' | 'past_due' | 'unpaid' | 'canceled' | 'incomplete' | 'incomplete_expired' | 'trialing' | 'paused' | 'all'.",
            "example": "active",
        },
        "collection_method": {
            "type": "string",
            "required": False,
            "description": "'charge_automatically' | 'send_invoice'.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "data.customer,data.default_payment_method",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_subscriptions(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_subscriptions",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        price=input_data.get("price") or None,
        status=input_data.get("status") or None,
        collection_method=input_data.get("collection_method") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_subscription",
    description="Retrieve a Subscription by ID.",
    action_sets=["stripe_subscriptions"],
    input_schema={
        "subscription_id": {
            "type": "string",
            "required": True,
            "description": "Subscription ID.",
            "example": "sub_1MowQVLkdIwHu7ixeRlqHVzs",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "customer,latest_invoice,default_payment_method",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="subscription_id",
    integration="stripe",
)
async def get_stripe_subscription(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_subscription",
        subscription_id=input_data["subscription_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_subscription",
    description="Create a Subscription for a customer. 'items' is a list like [{price: 'price_xxx', quantity: 1}]. Requires the customer to have a default payment method or one provided. Returns only {id, status}.",
    action_sets=["stripe_subscriptions", "stripe"],
    input_schema={
        "customer": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_NffrFeUfNV2Hib",
        },
        "items": {
            "type": "array",
            "required": True,
            "description": "Line items: [{price, quantity}].",
            "example": [{"price": "price_xxx", "quantity": 1}],
        },
        "cancel_at_period_end": {
            "type": "boolean",
            "required": False,
            "description": "Schedule cancellation at end of current period.",
            "example": False,
        },
        "collection_method": {
            "type": "string",
            "required": False,
            "description": "'charge_automatically' | 'send_invoice'.",
            "example": "charge_automatically",
        },
        "days_until_due": {
            "type": "integer",
            "required": False,
            "description": "Required if collection_method='send_invoice'.",
            "example": 0,
        },
        "default_payment_method": {
            "type": "string",
            "required": False,
            "description": "PaymentMethod ID.",
            "example": "",
        },
        "default_tax_rates": {
            "type": "array",
            "required": False,
            "description": "Tax rate IDs applied to all items.",
            "example": [],
        },
        "coupon": {
            "type": "string",
            "required": False,
            "description": "Coupon code to apply.",
            "example": "",
        },
        "promotion_code": {
            "type": "string",
            "required": False,
            "description": "Promotion code ID.",
            "example": "",
        },
        "trial_period_days": {
            "type": "integer",
            "required": False,
            "description": "Trial length in days.",
            "example": 0,
        },
        "trial_end": {
            "type": "integer",
            "required": False,
            "description": "Explicit trial end (UNIX timestamp).",
            "example": 0,
        },
        "payment_behavior": {
            "type": "string",
            "required": False,
            "description": "'default_incomplete' | 'allow_incomplete' | 'error_if_incomplete' | 'pending_if_incomplete'.",
            "example": "default_incomplete",
        },
        "proration_behavior": {
            "type": "string",
            "required": False,
            "description": "'create_prorations' | 'none' | 'always_invoice'.",
            "example": "",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="customer",
    integration="stripe",
)
async def create_stripe_subscription(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_subscription",
        customer=input_data["customer"],
        items=input_data["items"],
        cancel_at_period_end=input_data.get("cancel_at_period_end"),
        collection_method=input_data.get("collection_method") or None,
        days_until_due=input_data.get("days_until_due") or None,
        default_payment_method=input_data.get("default_payment_method") or None,
        default_tax_rates=input_data.get("default_tax_rates") or None,
        coupon=input_data.get("coupon") or None,
        promotion_code=input_data.get("promotion_code") or None,
        trial_period_days=input_data.get("trial_period_days") or None,
        trial_end=input_data.get("trial_end") or None,
        payment_behavior=input_data.get("payment_behavior") or None,
        proration_behavior=input_data.get("proration_behavior") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_subscription",
    description="Update a Subscription. To change items: pass items=[{id: 'si_…', price: 'price_xxx', quantity: 1}]. To schedule cancel at period end: properties={'cancel_at_period_end': true}. Returns only {id, status}.",
    action_sets=["stripe_subscriptions"],
    input_schema={
        "subscription_id": {
            "type": "string",
            "required": True,
            "description": "Subscription ID.",
            "example": "sub_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"cancel_at_period_end": True},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_subscription(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_subscription",
        subscription_id=input_data["subscription_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="cancel_stripe_subscription",
    description="Cancel a Subscription IMMEDIATELY (DELETE). For end-of-period cancellation use update_stripe_subscription({cancel_at_period_end: true}) instead. Returns only {id, status}.",
    action_sets=["stripe_subscriptions", "stripe"],
    input_schema={
        "subscription_id": {
            "type": "string",
            "required": True,
            "description": "Subscription ID.",
            "example": "sub_…",
        },
        "invoice_now": {
            "type": "boolean",
            "required": False,
            "description": "Invoice unbilled metered usage immediately.",
            "example": False,
        },
        "prorate": {
            "type": "boolean",
            "required": False,
            "description": "Generate proration credits.",
            "example": True,
        },
        "cancellation_details": {
            "type": "object",
            "required": False,
            "description": "{comment, feedback}.",
            "example": {"feedback": "too_expensive"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="subscription_id",
    integration="stripe",
)
async def cancel_stripe_subscription(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "cancel_subscription",
        subscription_id=input_data["subscription_id"],
        invoice_now=input_data.get("invoice_now"),
        prorate=input_data.get("prorate"),
        cancellation_details=input_data.get("cancellation_details") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="resume_stripe_subscription",
    description="Resume a paused Subscription. Returns only {id, status}.",
    action_sets=["stripe_subscriptions"],
    input_schema={
        "subscription_id": {
            "type": "string",
            "required": True,
            "description": "Subscription ID.",
            "example": "sub_…",
        },
        "billing_cycle_anchor": {
            "type": "string",
            "required": False,
            "description": "'now' | 'unchanged'.",
            "example": "now",
        },
        "proration_behavior": {
            "type": "string",
            "required": False,
            "description": "'create_prorations' | 'none' | 'always_invoice'.",
            "example": "create_prorations",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="subscription_id",
    integration="stripe",
)
async def resume_stripe_subscription(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "resume_subscription",
        subscription_id=input_data["subscription_id"],
        billing_cycle_anchor=input_data.get("billing_cycle_anchor") or None,
        proration_behavior=input_data.get("proration_behavior") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Checkout sessions (stripe_checkout)
# ==================================================================


@action(
    name="list_stripe_checkout_sessions",
    description="List Checkout Sessions. Filter by customer, payment_intent, subscription, or status.",
    action_sets=["stripe_checkout"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a customer.",
            "example": "",
        },
        "payment_intent": {
            "type": "string",
            "required": False,
            "description": "Filter to a PaymentIntent.",
            "example": "",
        },
        "subscription": {
            "type": "string",
            "required": False,
            "description": "Filter to a subscription.",
            "example": "",
        },
        "status": {
            "type": "string",
            "required": False,
            "description": "'open' | 'complete' | 'expired'.",
            "example": "complete",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_checkout_sessions(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_checkout_sessions",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        payment_intent=input_data.get("payment_intent") or None,
        subscription=input_data.get("subscription") or None,
        status=input_data.get("status") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_checkout_session",
    description="Retrieve a Checkout Session by ID.",
    action_sets=["stripe_checkout"],
    input_schema={
        "session_id": {
            "type": "string",
            "required": True,
            "description": "Checkout Session ID.",
            "example": "cs_test_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "line_items,customer",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="session_id",
    integration="stripe",
)
async def get_stripe_checkout_session(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_checkout_session",
        session_id=input_data["session_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_checkout_session",
    description="Create a hosted Checkout Session. 'mode' is 'payment' (one-time), 'subscription', or 'setup'. Returns the hosted page URL in 'url'. Returns only {id, status, url}.",
    action_sets=["stripe_checkout", "stripe"],
    input_schema={
        "mode": {
            "type": "string",
            "required": True,
            "description": "'payment' | 'subscription' | 'setup'.",
            "example": "payment",
        },
        "line_items": {
            "type": "array",
            "required": False,
            "description": "Line items: [{price: 'price_xxx', quantity: 1}] or [{price_data: {…}, quantity: 1}].",
            "example": [{"price": "price_xxx", "quantity": 1}],
        },
        "success_url": {
            "type": "string",
            "required": False,
            "description": "Redirect on success. Use {CHECKOUT_SESSION_ID} placeholder for the session ID.",
            "example": "https://example.com/success?session_id={CHECKOUT_SESSION_ID}",
        },
        "cancel_url": {
            "type": "string",
            "required": False,
            "description": "Redirect on cancel.",
            "example": "https://example.com/cancel",
        },
        "ui_mode": {
            "type": "string",
            "required": False,
            "description": "'hosted' (default) | 'embedded'.",
            "example": "hosted",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Existing customer to attach the session to.",
            "example": "",
        },
        "customer_email": {
            "type": "string",
            "required": False,
            "description": "Pre-fill the customer's email.",
            "example": "",
        },
        "client_reference_id": {
            "type": "string",
            "required": False,
            "description": "Your internal ID for reconciliation via webhook.",
            "example": "order_42",
        },
        "allow_promotion_codes": {
            "type": "boolean",
            "required": False,
            "description": "Show a 'have a promo code' field.",
            "example": True,
        },
        "automatic_tax": {
            "type": "object",
            "required": False,
            "description": "{enabled: true} to compute Stripe Tax.",
            "example": {"enabled": True},
        },
        "billing_address_collection": {
            "type": "string",
            "required": False,
            "description": "'auto' | 'required'.",
            "example": "auto",
        },
        "payment_method_types": {
            "type": "array",
            "required": False,
            "description": "Allowed payment method types.",
            "example": ["card"],
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status, url}."},
    },
    parallelizable=False,
    display_param="customer_email",
    integration="stripe",
)
async def create_stripe_checkout_session(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_checkout_session",
        mode=input_data["mode"],
        line_items=input_data.get("line_items") or None,
        success_url=input_data.get("success_url") or None,
        cancel_url=input_data.get("cancel_url") or None,
        ui_mode=input_data.get("ui_mode") or None,
        customer=input_data.get("customer") or None,
        customer_email=input_data.get("customer_email") or None,
        client_reference_id=input_data.get("client_reference_id") or None,
        allow_promotion_codes=input_data.get("allow_promotion_codes"),
        automatic_tax=input_data.get("automatic_tax") or None,
        billing_address_collection=input_data.get("billing_address_collection") or None,
        payment_method_types=input_data.get("payment_method_types") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "url"])


@action(
    name="expire_stripe_checkout_session",
    description="Expire an open Checkout Session — the URL becomes invalid for the customer. Returns only {id, status, url}.",
    action_sets=["stripe_checkout"],
    input_schema={
        "session_id": {
            "type": "string",
            "required": True,
            "description": "Checkout Session ID.",
            "example": "cs_test_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status, url}."},
    },
    parallelizable=False,
    display_param="session_id",
    integration="stripe",
)
async def expire_stripe_checkout_session(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "expire_checkout_session",
        session_id=input_data["session_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "url"])


@action(
    name="list_stripe_checkout_line_items",
    description="List line items on a Checkout Session.",
    action_sets=["stripe_checkout"],
    input_schema={
        "session_id": {
            "type": "string",
            "required": True,
            "description": "Checkout Session ID.",
            "example": "cs_test_…",
        },
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="session_id",
    integration="stripe",
)
async def list_stripe_checkout_line_items(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_checkout_line_items",
        session_id=input_data["session_id"],
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


# ==================================================================
# Payment links + billing portal (stripe_payment_links)
# ==================================================================


@action(
    name="list_stripe_payment_links",
    description="List Payment Links.",
    action_sets=["stripe_payment_links"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Only active or only inactive.",
            "example": True,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param=None,
    integration="stripe",
)
async def list_stripe_payment_links(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_payment_links",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        active=input_data.get("active"),
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_payment_link",
    description="Retrieve a Payment Link by ID.",
    action_sets=["stripe_payment_links"],
    input_schema={
        "payment_link_id": {
            "type": "string",
            "required": True,
            "description": "Payment Link ID.",
            "example": "pl_1MoBy5LkdIwHu7ixZhnattbh",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "line_items",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="payment_link_id",
    integration="stripe",
)
async def get_stripe_payment_link(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_payment_link",
        payment_link_id=input_data["payment_link_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_payment_link",
    description="Create a Payment Link — a shareable URL that opens Stripe's hosted checkout. Persists across sessions; useful for invoices, donations, embedded buttons. Returns only {id, status, url}.",
    action_sets=["stripe_payment_links", "stripe"],
    input_schema={
        "line_items": {
            "type": "array",
            "required": True,
            "description": "Line items: [{price: 'price_xxx', quantity: 1}].",
            "example": [{"price": "price_xxx", "quantity": 1}],
        },
        "after_completion": {
            "type": "object",
            "required": False,
            "description": "What happens after success: {type: 'redirect', redirect: {url: '…'}} or {type: 'hosted_confirmation', hosted_confirmation: {custom_message: '…'}}.",
            "example": {"type": "hosted_confirmation"},
        },
        "allow_promotion_codes": {
            "type": "boolean",
            "required": False,
            "description": "Show a 'have a promo code' field.",
            "example": True,
        },
        "automatic_tax": {
            "type": "object",
            "required": False,
            "description": "{enabled: true}.",
            "example": {"enabled": True},
        },
        "billing_address_collection": {
            "type": "string",
            "required": False,
            "description": "'auto' | 'required'.",
            "example": "auto",
        },
        "customer_creation": {
            "type": "string",
            "required": False,
            "description": "'always' | 'if_required'.",
            "example": "always",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "payment_method_types": {
            "type": "array",
            "required": False,
            "description": "Allowed payment method types.",
            "example": [],
        },
        "shipping_address_collection": {
            "type": "object",
            "required": False,
            "description": "{allowed_countries: [...]}.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status, url}."},
    },
    parallelizable=False,
    display_param="line_items",
    integration="stripe",
)
async def create_stripe_payment_link(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_payment_link",
        line_items=input_data["line_items"],
        after_completion=input_data.get("after_completion") or None,
        allow_promotion_codes=input_data.get("allow_promotion_codes"),
        automatic_tax=input_data.get("automatic_tax") or None,
        billing_address_collection=input_data.get("billing_address_collection") or None,
        customer_creation=input_data.get("customer_creation") or None,
        metadata=input_data.get("metadata") or None,
        payment_method_types=input_data.get("payment_method_types") or None,
        shipping_address_collection=input_data.get("shipping_address_collection")
        or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "url"])


@action(
    name="update_stripe_payment_link",
    description="Update a Payment Link. Limited to active flag, line item quantities, after_completion, metadata, etc. Returns only {id, status, url}.",
    action_sets=["stripe_payment_links"],
    input_schema={
        "payment_link_id": {
            "type": "string",
            "required": True,
            "description": "Payment Link ID.",
            "example": "pl_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"active": False},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status, url}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_payment_link(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_payment_link",
        payment_link_id=input_data["payment_link_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "url"])


@action(
    name="create_stripe_billing_portal_session",
    description="Create a Stripe Customer Portal session — short-lived URL where the customer manages their own subscriptions, payment methods, and invoices. Returns only {id, status, url}.",
    action_sets=["stripe_payment_links"],
    input_schema={
        "customer": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_…",
        },
        "return_url": {
            "type": "string",
            "required": False,
            "description": "Where the customer returns when they're done.",
            "example": "https://example.com/account",
        },
        "configuration": {
            "type": "string",
            "required": False,
            "description": "Specific portal configuration ID.",
            "example": "",
        },
        "locale": {
            "type": "string",
            "required": False,
            "description": "BCP-47 locale (e.g. 'en', 'de-DE').",
            "example": "",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status, url}."},
    },
    parallelizable=False,
    display_param="customer",
    integration="stripe",
)
async def create_stripe_billing_portal_session(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_billing_portal_session",
        customer=input_data["customer"],
        return_url=input_data.get("return_url") or None,
        configuration=input_data.get("configuration") or None,
        locale=input_data.get("locale") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "url"])


# ==================================================================
# Coupons + promotion codes (stripe_promotions)
# ==================================================================


@action(
    name="list_stripe_coupons",
    description="List Coupons.",
    action_sets=["stripe_promotions"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param=None,
    integration="stripe",
)
async def list_stripe_coupons(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_coupons",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_coupon",
    description="Retrieve a Coupon by ID.",
    action_sets=["stripe_promotions"],
    input_schema={
        "coupon_id": {
            "type": "string",
            "required": True,
            "description": "Coupon ID (user-chosen, e.g. 'SUMMER25').",
            "example": "SUMMER25",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="coupon_id",
    integration="stripe",
)
async def get_stripe_coupon(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_coupon",
        coupon_id=input_data["coupon_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_coupon",
    description="Create a Coupon. Pass exactly ONE of amount_off (with currency) or percent_off. duration='once' charges discount one period; 'repeating' requires duration_in_months; 'forever' lasts the subscription's lifetime. Returns only {id, status}.",
    action_sets=["stripe_promotions"],
    input_schema={
        "id": {
            "type": "string",
            "required": False,
            "description": "Optional user-chosen ID (e.g. 'SUMMER25'). Auto-generated if omitted.",
            "example": "SUMMER25",
        },
        "name": {
            "type": "string",
            "required": False,
            "description": "Customer-facing label.",
            "example": "Summer 25%",
        },
        "duration": {
            "type": "string",
            "required": False,
            "description": "'once' | 'repeating' | 'forever'.",
            "example": "once",
        },
        "amount_off": {
            "type": "integer",
            "required": False,
            "description": "Amount off in smallest currency unit. Mutually exclusive with percent_off.",
            "example": 0,
        },
        "percent_off": {
            "type": "number",
            "required": False,
            "description": "Percentage off (e.g. 25 = 25%). Mutually exclusive with amount_off.",
            "example": 25,
        },
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase. Required if amount_off is set.",
            "example": "usd",
        },
        "duration_in_months": {
            "type": "integer",
            "required": False,
            "description": "Required if duration='repeating'.",
            "example": 3,
        },
        "max_redemptions": {
            "type": "integer",
            "required": False,
            "description": "Cap on total redemptions across all customers.",
            "example": 0,
        },
        "redeem_by": {
            "type": "integer",
            "required": False,
            "description": "UNIX timestamp after which the coupon can no longer be redeemed.",
            "example": 0,
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="name",
    integration="stripe",
)
async def create_stripe_coupon(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_coupon",
        id=input_data.get("id") or None,
        name=input_data.get("name") or None,
        duration=input_data.get("duration") or "once",
        amount_off=input_data.get("amount_off") or None,
        percent_off=input_data.get("percent_off") or None,
        currency=input_data.get("currency") or None,
        duration_in_months=input_data.get("duration_in_months") or None,
        max_redemptions=input_data.get("max_redemptions") or None,
        redeem_by=input_data.get("redeem_by") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_coupon",
    description="Update a Coupon. Only 'name' and 'metadata' are mutable — duration/amount/percent/currency are write-once. Returns only {id, status}.",
    action_sets=["stripe_promotions"],
    input_schema={
        "coupon_id": {
            "type": "string",
            "required": True,
            "description": "Coupon ID.",
            "example": "SUMMER25",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Mutable properties (name, metadata).",
            "example": {"name": "Summer (extended)"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_coupon(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_coupon",
        coupon_id=input_data["coupon_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="delete_stripe_coupon",
    description="Delete a Coupon. Existing subscriptions and invoices that already used it are unaffected.",
    action_sets=["stripe_promotions"],
    input_schema={
        "coupon_id": {
            "type": "string",
            "required": True,
            "description": "Coupon ID.",
            "example": "SUMMER25",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    parallelizable=False,
    display_param="coupon_id",
    integration="stripe",
)
async def delete_stripe_coupon(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    return await run_client(
        "stripe",
        "delete_coupon",
        coupon_id=input_data["coupon_id"],
    )


@action(
    name="list_stripe_promotion_codes",
    description="List Promotion Codes. Filter by active, exact code string, parent coupon, or customer allowlist.",
    action_sets=["stripe_promotions"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Only active or only inactive.",
            "example": True,
        },
        "code": {
            "type": "string",
            "required": False,
            "description": "Exact code filter.",
            "example": "FRIENDS50",
        },
        "coupon": {
            "type": "string",
            "required": False,
            "description": "Parent coupon ID.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Promotion codes allowlisted to this customer.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="code",
    integration="stripe",
)
async def list_stripe_promotion_codes(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_promotion_codes",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        active=input_data.get("active"),
        code=input_data.get("code") or None,
        coupon=input_data.get("coupon") or None,
        customer=input_data.get("customer") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_promotion_code",
    description="Create a Promotion Code (customer-facing string) for an existing Coupon. Optionally restrict to a customer, first-time-only, expiry, max redemptions. Returns only {id, status}.",
    action_sets=["stripe_promotions"],
    input_schema={
        "coupon": {
            "type": "string",
            "required": True,
            "description": "Parent Coupon ID.",
            "example": "SUMMER25",
        },
        "code": {
            "type": "string",
            "required": False,
            "description": "Code string. Auto-generated if omitted.",
            "example": "FRIENDS50",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Restrict to a specific customer.",
            "example": "",
        },
        "active": {
            "type": "boolean",
            "required": False,
            "description": "Whether the code is redeemable.",
            "example": True,
        },
        "expires_at": {
            "type": "integer",
            "required": False,
            "description": "UNIX timestamp expiry.",
            "example": 0,
        },
        "max_redemptions": {
            "type": "integer",
            "required": False,
            "description": "Total redemption cap.",
            "example": 0,
        },
        "restrictions": {
            "type": "object",
            "required": False,
            "description": "{first_time_transaction: bool, minimum_amount: int, minimum_amount_currency: str}.",
            "example": {"first_time_transaction": True},
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="code",
    integration="stripe",
)
async def create_stripe_promotion_code(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_promotion_code",
        coupon=input_data["coupon"],
        code=input_data.get("code") or None,
        customer=input_data.get("customer") or None,
        active=input_data.get("active"),
        expires_at=input_data.get("expires_at") or None,
        max_redemptions=input_data.get("max_redemptions") or None,
        restrictions=input_data.get("restrictions") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_promotion_code",
    description="Update a Promotion Code. Only active and metadata are mutable. Returns only {id, status}.",
    action_sets=["stripe_promotions"],
    input_schema={
        "promotion_code_id": {
            "type": "string",
            "required": True,
            "description": "Promotion Code ID.",
            "example": "promo_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"active": False},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_promotion_code(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_promotion_code",
        promotion_code_id=input_data["promotion_code_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Disputes (stripe_disputes)
# ==================================================================


@action(
    name="list_stripe_disputes",
    description="List Disputes (chargebacks + inquiries). Filter by charge or payment_intent.",
    action_sets=["stripe_disputes"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "charge": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific charge.",
            "example": "",
        },
        "payment_intent": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific PaymentIntent.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="charge",
    integration="stripe",
)
async def list_stripe_disputes(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_disputes",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        charge=input_data.get("charge") or None,
        payment_intent=input_data.get("payment_intent") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_dispute",
    description="Retrieve a Dispute by ID.",
    action_sets=["stripe_disputes"],
    input_schema={
        "dispute_id": {
            "type": "string",
            "required": True,
            "description": "Dispute ID.",
            "example": "di_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "charge,payment_intent",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="dispute_id",
    integration="stripe",
)
async def get_stripe_dispute(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_dispute",
        dispute_id=input_data["dispute_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="update_stripe_dispute",
    description="Save (or submit) dispute evidence. Pass submit=True to finalize and submit to the card network — IRREVERSIBLE. Without submit, saves as draft for further edits. Returns only {id, status}.",
    action_sets=["stripe_disputes"],
    input_schema={
        "dispute_id": {
            "type": "string",
            "required": True,
            "description": "Dispute ID.",
            "example": "di_…",
        },
        "evidence": {
            "type": "object",
            "required": False,
            "description": "Evidence fields (see Stripe docs for the full schema — receipt, shipping_documentation, customer_email_address, etc.).",
            "example": {
                "customer_email_address": "jane@example.com",
                "uncategorized_text": "Customer was refunded immediately.",
            },
        },
        "submit": {
            "type": "boolean",
            "required": False,
            "description": "True submits to card network. Omit/False saves as draft.",
            "example": False,
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="dispute_id",
    integration="stripe",
)
async def update_stripe_dispute(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_dispute",
        dispute_id=input_data["dispute_id"],
        evidence=input_data.get("evidence") or None,
        submit=input_data.get("submit"),
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="close_stripe_dispute",
    description="Forfeit a dispute — accept the chargeback as final. Once closed, cannot be reopened. Returns only {id, status}.",
    action_sets=["stripe_disputes"],
    input_schema={
        "dispute_id": {
            "type": "string",
            "required": True,
            "description": "Dispute ID.",
            "example": "di_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="dispute_id",
    integration="stripe",
)
async def close_stripe_dispute(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "close_dispute",
        dispute_id=input_data["dispute_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Payouts + balance (stripe_payouts)
# ==================================================================


@action(
    name="list_stripe_payouts",
    description="List Payouts to the merchant's bank account.",
    action_sets=["stripe_payouts", "stripe"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "status": {
            "type": "string",
            "required": False,
            "description": "'pending' | 'in_transit' | 'paid' | 'failed' | 'canceled'.",
            "example": "paid",
        },
        "destination": {
            "type": "string",
            "required": False,
            "description": "Bank account or card ID.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="status",
    integration="stripe",
)
async def list_stripe_payouts(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_payouts",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        status=input_data.get("status") or None,
        destination=input_data.get("destination") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_payout",
    description="Retrieve a Payout by ID.",
    action_sets=["stripe_payouts"],
    input_schema={
        "payout_id": {
            "type": "string",
            "required": True,
            "description": "Payout ID.",
            "example": "po_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "destination,failure_balance_transaction",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="payout_id",
    integration="stripe",
)
async def get_stripe_payout(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_payout",
        payout_id=input_data["payout_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_payout",
    description="Trigger a payout from your Stripe balance to your bank. method='standard' (1-2 day) or 'instant' (fee, requires eligibility). Returns only {id, status}.",
    action_sets=["stripe_payouts"],
    input_schema={
        "amount": {
            "type": "integer",
            "required": True,
            "description": "Amount in smallest currency unit.",
            "example": 10000,
        },
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase. Defaults to integration default_currency.",
            "example": "usd",
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Internal description.",
            "example": "Weekly payout",
        },
        "statement_descriptor": {
            "type": "string",
            "required": False,
            "description": "Appears on bank statement.",
            "example": "",
        },
        "method": {
            "type": "string",
            "required": False,
            "description": "'standard' | 'instant'.",
            "example": "standard",
        },
        "source_type": {
            "type": "string",
            "required": False,
            "description": "'bank_account' | 'card'.",
            "example": "bank_account",
        },
        "destination": {
            "type": "string",
            "required": False,
            "description": "Specific bank account or card ID. Omit to use the default.",
            "example": "",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="amount",
    integration="stripe",
)
async def create_stripe_payout(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_payout",
        amount=input_data["amount"],
        currency=input_data.get("currency") or None,
        description=input_data.get("description") or None,
        statement_descriptor=input_data.get("statement_descriptor") or None,
        method=input_data.get("method") or None,
        source_type=input_data.get("source_type") or None,
        destination=input_data.get("destination") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="cancel_stripe_payout",
    description="Cancel a Payout. Only valid if status is 'pending'. Returns only {id, status}.",
    action_sets=["stripe_payouts"],
    input_schema={
        "payout_id": {
            "type": "string",
            "required": True,
            "description": "Payout ID.",
            "example": "po_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="payout_id",
    integration="stripe",
)
async def cancel_stripe_payout(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "cancel_payout",
        payout_id=input_data["payout_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="get_stripe_balance",
    description="Get the current Stripe balance — available (settled) and pending funds per currency.",
    action_sets=["stripe_payouts", "stripe"],
    input_schema={},
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param=None,
    integration="stripe",
)
async def get_stripe_balance(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    res = await run_client("stripe", "get_balance")
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="list_stripe_balance_transactions",
    description="List Balance Transactions — every money movement (charges, refunds, payouts, fees, etc.). Filter by type, currency, source, or payout.",
    action_sets=["stripe_payouts"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "type": {
            "type": "string",
            "required": False,
            "description": "'charge' | 'refund' | 'adjustment' | 'application_fee' | 'payout' | 'transfer' | 'stripe_fee' | etc.",
            "example": "charge",
        },
        "currency": {
            "type": "string",
            "required": False,
            "description": "ISO 4217 lowercase filter.",
            "example": "",
        },
        "source": {
            "type": "string",
            "required": False,
            "description": "Filter to a specific source ID (charge, refund, etc.).",
            "example": "",
        },
        "payout": {
            "type": "string",
            "required": False,
            "description": "Filter to transactions in a specific payout.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="type",
    integration="stripe",
)
async def list_stripe_balance_transactions(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_balance_transactions",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        type=input_data.get("type") or None,
        currency=input_data.get("currency") or None,
        source=input_data.get("source") or None,
        payout=input_data.get("payout") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


# ==================================================================
# Quotes (stripe_quotes)
# ==================================================================


@action(
    name="list_stripe_quotes",
    description="List Quotes. Filter by customer or status.",
    action_sets=["stripe_quotes"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "customer": {
            "type": "string",
            "required": False,
            "description": "Filter to a customer.",
            "example": "",
        },
        "status": {
            "type": "string",
            "required": False,
            "description": "'draft' | 'open' | 'accepted' | 'canceled'.",
            "example": "open",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="customer",
    integration="stripe",
)
async def list_stripe_quotes(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_quotes",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        customer=input_data.get("customer") or None,
        status=input_data.get("status") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_quote",
    description="Retrieve a Quote by ID.",
    action_sets=["stripe_quotes"],
    input_schema={
        "quote_id": {
            "type": "string",
            "required": True,
            "description": "Quote ID.",
            "example": "qt_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "line_items,customer,invoice",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="quote_id",
    integration="stripe",
)
async def get_stripe_quote(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_quote",
        quote_id=input_data["quote_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_quote",
    description="Create a draft Quote for a customer. After creation, call finalize_stripe_quote to lock it, then send the URL or wait for accept_stripe_quote. Returns only {id, status}.",
    action_sets=["stripe_quotes"],
    input_schema={
        "customer": {
            "type": "string",
            "required": True,
            "description": "Customer ID.",
            "example": "cus_…",
        },
        "line_items": {
            "type": "array",
            "required": True,
            "description": "Line items: [{price: 'price_xxx', quantity: 1}].",
            "example": [{"price": "price_xxx", "quantity": 1}],
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Internal description.",
            "example": "",
        },
        "footer": {
            "type": "string",
            "required": False,
            "description": "Footer on the rendered quote.",
            "example": "",
        },
        "header": {
            "type": "string",
            "required": False,
            "description": "Header on the rendered quote.",
            "example": "",
        },
        "expires_at": {
            "type": "integer",
            "required": False,
            "description": "UNIX timestamp expiry.",
            "example": 0,
        },
        "collection_method": {
            "type": "string",
            "required": False,
            "description": "'charge_automatically' | 'send_invoice'.",
            "example": "",
        },
        "default_tax_rates": {
            "type": "array",
            "required": False,
            "description": "Tax rate IDs applied to all items.",
            "example": [],
        },
        "subscription_data": {
            "type": "object",
            "required": False,
            "description": "Defaults applied to the subscription created on accept.",
            "example": {},
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="description",
    integration="stripe",
)
async def create_stripe_quote(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_quote",
        customer=input_data["customer"],
        line_items=input_data["line_items"],
        description=input_data.get("description") or None,
        footer=input_data.get("footer") or None,
        header=input_data.get("header") or None,
        expires_at=input_data.get("expires_at") or None,
        collection_method=input_data.get("collection_method") or None,
        default_tax_rates=input_data.get("default_tax_rates") or None,
        subscription_data=input_data.get("subscription_data") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="update_stripe_quote",
    description="Update a draft Quote. Once finalized most fields are locked. Returns only {id, status}.",
    action_sets=["stripe_quotes"],
    input_schema={
        "quote_id": {
            "type": "string",
            "required": True,
            "description": "Quote ID.",
            "example": "qt_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"description": "Updated"},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_quote(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_quote",
        quote_id=input_data["quote_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="finalize_stripe_quote",
    description="Finalize a draft Quote — it becomes 'open' and is ready for the customer to accept. Returns only {id, status}.",
    action_sets=["stripe_quotes"],
    input_schema={
        "quote_id": {
            "type": "string",
            "required": True,
            "description": "Quote ID (must be draft).",
            "example": "qt_…",
        },
        "expires_at": {
            "type": "integer",
            "required": False,
            "description": "Override expiry at finalize time.",
            "example": 0,
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="quote_id",
    integration="stripe",
)
async def finalize_stripe_quote(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "finalize_quote",
        quote_id=input_data["quote_id"],
        expires_at=input_data.get("expires_at") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="accept_stripe_quote",
    description="Accept an open Quote on the customer's behalf — creates the invoice / subscription per the quote terms. Returns only {id, status}.",
    action_sets=["stripe_quotes"],
    input_schema={
        "quote_id": {
            "type": "string",
            "required": True,
            "description": "Quote ID (must be open).",
            "example": "qt_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="quote_id",
    integration="stripe",
)
async def accept_stripe_quote(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "accept_quote",
        quote_id=input_data["quote_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="cancel_stripe_quote",
    description="Cancel a draft or open Quote. Cannot cancel an accepted quote. Returns only {id, status}.",
    action_sets=["stripe_quotes"],
    input_schema={
        "quote_id": {
            "type": "string",
            "required": True,
            "description": "Quote ID.",
            "example": "qt_…",
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="quote_id",
    integration="stripe",
)
async def cancel_stripe_quote(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "cancel_quote",
        quote_id=input_data["quote_id"],
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Events + webhook endpoints (stripe_webhooks)
# ==================================================================


@action(
    name="list_stripe_events",
    description="List Events from the Stripe event log. Filter by type ('invoice.paid', 'customer.created', etc.) or multiple types. Returns lean events {id, type, created, data.object.id}; set include_metadata=true for full payloads.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "include_metadata": {
            "type": "boolean",
            "required": False,
            "description": "True returns full event payloads. Default false (lean).",
            "example": False,
        },
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "type": {
            "type": "string",
            "required": False,
            "description": "Single event type filter.",
            "example": "invoice.paid",
        },
        "types": {
            "type": "array",
            "required": False,
            "description": "List of event types.",
            "example": ["invoice.paid", "invoice.finalized"],
        },
        "delivery_success": {
            "type": "boolean",
            "required": False,
            "description": "Only events delivered (or not delivered) successfully to a webhook.",
            "example": True,
        },
        "created_gte": {
            "type": "integer",
            "required": False,
            "description": "Created >= UNIX timestamp.",
            "example": 0,
        },
        "created_lte": {
            "type": "integer",
            "required": False,
            "description": "Created <= UNIX timestamp.",
            "example": 0,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {
            "type": "object",
            "description": "Lean events {id, type, created, data.object.id} + has_more unless include_metadata=true.",
        },
    },
    display_param="type",
    integration="stripe",
)
async def list_stripe_events(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_events",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        type=input_data.get("type") or None,
        types=input_data.get("types") or None,
        delivery_success=input_data.get("delivery_success"),
        created_gte=input_data.get("created_gte") or None,
        created_lte=input_data.get("created_lte") or None,
        expand=_csv(input_data.get("expand")),
    )
    if not input_data.get("include_metadata"):
        r = res.get("result")
        if (
            res.get("status") == "success"
            and isinstance(r, dict)
            and isinstance(r.get("data"), list)
        ):
            lean = []
            for ev in r["data"]:
                if not isinstance(ev, dict):
                    continue
                obj = (ev.get("data") or {}).get("object") or {}
                lean.append(
                    {
                        "id": ev.get("id"),
                        "type": ev.get("type"),
                        "created": ev.get("created"),
                        "data": {"object": {"id": obj.get("id")}},
                    }
                )
            res = {**res, "result": {"data": lean, "has_more": r.get("has_more")}}
    return res


@action(
    name="get_stripe_event",
    description="Retrieve a single Event by ID. Returns lean {id, type, created, data.object.id}; set include_metadata=true for the full payload.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "event_id": {
            "type": "string",
            "required": True,
            "description": "Event ID.",
            "example": "evt_…",
        },
        "include_metadata": {
            "type": "boolean",
            "required": False,
            "description": "True returns the full event payload. Default false (lean).",
            "example": False,
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {
            "type": "object",
            "description": "Lean {id, type, created, data.object.id} unless include_metadata=true.",
        },
    },
    display_param="event_id",
    integration="stripe",
)
async def get_stripe_event(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_event",
        event_id=input_data["event_id"],
        expand=_csv(input_data.get("expand")),
    )
    if not input_data.get("include_metadata"):
        r = res.get("result")
        if res.get("status") == "success" and isinstance(r, dict):
            obj = (r.get("data") or {}).get("object") or {}
            res = {
                **res,
                "result": {
                    "id": r.get("id"),
                    "type": r.get("type"),
                    "created": r.get("created"),
                    "data": {"object": {"id": obj.get("id")}},
                },
            }
    return res


@action(
    name="list_stripe_webhook_endpoints",
    description="List Webhook Endpoints registered on the account.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param=None,
    integration="stripe",
)
async def list_stripe_webhook_endpoints(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_webhook_endpoints",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="get_stripe_webhook_endpoint",
    description="Retrieve a Webhook Endpoint by ID.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "endpoint_id": {
            "type": "string",
            "required": True,
            "description": "Webhook Endpoint ID.",
            "example": "we_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="endpoint_id",
    integration="stripe",
)
async def get_stripe_webhook_endpoint(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_webhook_endpoint",
        endpoint_id=input_data["endpoint_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="create_stripe_webhook_endpoint",
    description="Register a Webhook Endpoint. URL must be publicly reachable HTTPS. 'enabled_events' must explicitly list event types or ['*']. Returns only {id, status, secret}.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "url": {
            "type": "string",
            "required": True,
            "description": "HTTPS URL Stripe will POST events to.",
            "example": "https://example.com/stripe/webhook",
        },
        "enabled_events": {
            "type": "array",
            "required": True,
            "description": "Event types to subscribe to, or ['*'] for all.",
            "example": ["invoice.paid", "customer.created"],
        },
        "description": {
            "type": "string",
            "required": False,
            "description": "Internal description.",
            "example": "",
        },
        "connect": {
            "type": "boolean",
            "required": False,
            "description": "True for Connect events from connected accounts.",
            "example": False,
        },
        "api_version": {
            "type": "string",
            "required": False,
            "description": "Pin the event payload version.",
            "example": "",
        },
        "metadata": {
            "type": "object",
            "required": False,
            "description": "Arbitrary labels.",
            "example": {},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status, secret}."},
    },
    parallelizable=False,
    display_param="url",
    integration="stripe",
)
async def create_stripe_webhook_endpoint(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "create_webhook_endpoint",
        url=input_data["url"],
        enabled_events=input_data["enabled_events"],
        description=input_data.get("description") or None,
        connect=input_data.get("connect"),
        api_version=input_data.get("api_version") or None,
        metadata=input_data.get("metadata") or None,
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status", "secret"])


@action(
    name="update_stripe_webhook_endpoint",
    description="Update a Webhook Endpoint's URL, enabled_events, description, disabled flag, etc. Returns only {id, status}.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "endpoint_id": {
            "type": "string",
            "required": True,
            "description": "Webhook Endpoint ID.",
            "example": "we_…",
        },
        "properties": {
            "type": "object",
            "required": True,
            "description": "Properties to update.",
            "example": {"enabled_events": ["invoice.paid"], "disabled": False},
        },
        "idempotency_key": {
            "type": "string",
            "required": False,
            "description": "Optional idempotency key.",
            "example": "",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="properties",
    integration="stripe",
)
async def update_stripe_webhook_endpoint(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "update_webhook_endpoint",
        endpoint_id=input_data["endpoint_id"],
        properties=input_data.get("properties") or {},
        idempotency_key=input_data.get("idempotency_key") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="delete_stripe_webhook_endpoint",
    description="Delete a Webhook Endpoint. Stripe stops POSTing to its URL immediately. Returns only {id, status}.",
    action_sets=["stripe_webhooks"],
    input_schema={
        "endpoint_id": {
            "type": "string",
            "required": True,
            "description": "Webhook Endpoint ID.",
            "example": "we_…",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="endpoint_id",
    integration="stripe",
)
async def delete_stripe_webhook_endpoint(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "delete_webhook_endpoint",
        endpoint_id=input_data["endpoint_id"],
    )
    return pick_result(res, ["id", "status"])


# ==================================================================
# Files (stripe_files)
# ==================================================================


@action(
    name="upload_stripe_file",
    description="Upload a file to Stripe (multipart). 'purpose' constrains downstream use — most commonly 'dispute_evidence' (then reference the returned file_id in update_stripe_dispute's evidence object). Returns only {id, status}.",
    action_sets=["stripe_files"],
    input_schema={
        "file_path": {
            "type": "string",
            "required": True,
            "description": "Absolute path to a local file.",
            "example": "/tmp/receipt.png",
        },
        "purpose": {
            "type": "string",
            "required": True,
            "description": "'dispute_evidence' | 'identity_document' | 'business_logo' | 'business_icon' | 'tax_document_user_upload' | 'finance_report_run' | 'pci_document' | 'additional_verification' | 'customer_signature'.",
            "example": "dispute_evidence",
        },
        "link_create": {
            "type": "boolean",
            "required": False,
            "description": "Create a public file link alongside the upload.",
            "example": False,
        },
        "link_expires_at": {
            "type": "integer",
            "required": False,
            "description": "UNIX timestamp link expiry.",
            "example": 0,
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "result": {"type": "object", "description": "Only {id, status}."},
    },
    parallelizable=False,
    display_param="file_path",
    integration="stripe",
    file_params=["file_path"],
)
async def upload_stripe_file(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import pick_result, run_client

    res = await run_client(
        "stripe",
        "upload_file",
        file_path=input_data["file_path"],
        purpose=input_data["purpose"],
        link_create=input_data.get("link_create"),
        link_expires_at=input_data.get("link_expires_at") or None,
    )
    return pick_result(res, ["id", "status"])


@action(
    name="get_stripe_file",
    description="Retrieve a File metadata record by ID.",
    action_sets=["stripe_files"],
    input_schema={
        "file_id": {
            "type": "string",
            "required": True,
            "description": "File ID.",
            "example": "file_…",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="file_id",
    integration="stripe",
)
async def get_stripe_file(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "get_file",
        file_id=input_data["file_id"],
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


@action(
    name="list_stripe_files",
    description="List uploaded Files. Filter by purpose.",
    action_sets=["stripe_files"],
    input_schema={
        "limit": {
            "type": "integer",
            "required": False,
            "description": "Max results (1-100).",
            "example": 10,
        },
        "starting_after": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "ending_before": {
            "type": "string",
            "required": False,
            "description": "Cursor.",
            "example": "",
        },
        "purpose": {
            "type": "string",
            "required": False,
            "description": "Filter by file purpose.",
            "example": "dispute_evidence",
        },
        "expand": {
            "type": "string",
            "required": False,
            "description": "Comma-separated fields to expand.",
            "example": "",
        },
    },
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param="purpose",
    integration="stripe",
)
async def list_stripe_files(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    def _csv(v):
        if not v:
            return None
        return [s.strip() for s in str(v).split(",") if s.strip()] or None

    res = await run_client(
        "stripe",
        "list_files",
        limit=input_data.get("limit", 10),
        starting_after=input_data.get("starting_after") or None,
        ending_before=input_data.get("ending_before") or None,
        purpose=input_data.get("purpose") or None,
        expand=_csv(input_data.get("expand")),
    )
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


# ==================================================================
# Account (umbrella-only — single read action, no fine-grained set)
# ==================================================================


@action(
    name="get_stripe_account",
    description="Retrieve the current Stripe account's profile — business name, country, default_currency, capabilities, payouts_enabled, etc.",
    action_sets=["stripe"],
    input_schema={},
    output_schema={"status": {"type": "string", "example": "success"}},
    display_param=None,
    integration="stripe",
)
async def get_stripe_account(input_data: dict) -> dict:
    from app.data.action.integrations._helpers import run_client

    res = await run_client("stripe", "get_account")
    r = res.get("result")
    items = (
        [r] + (r.get("data") if isinstance(r.get("data"), list) else [])
        if isinstance(r, dict)
        else []
    )
    for it in items:
        if isinstance(it, dict):
            it.pop("livemode", None)
            it.pop("object", None)
            if it.get("metadata") == {}:
                it.pop("metadata", None)
    return res


# ==================================================================
# Intentionally NOT exposed as actions (and why)
# ==================================================================
# These Stripe REST categories are admin / niche / non-user-facing or carry
# enough operational risk that they should be a deliberate later addition,
# not a default surface. Add them when a real use case materializes.
#
# - Stripe Connect platform endpoints (accounts, account_links, transfers,
#   topups, application_fees, login_links, persons, capabilities)
#     The integration is intentionally not a Connect platform — see the auth
#     decision in INTEGRATION.md. Per-call `Stripe-Account` on connected
#     accounts is supported in the client for the rare standalone case.
# - Stripe Tax (registrations, transactions, calculations, settings)
#     Tax product is a distinct compliance surface; mis-application creates
#     real regulatory exposure. Tax codes on products/prices ARE supported,
#     which is the common case.
# - Stripe Issuing (cards, cardholders, authorizations, transactions,
#   personalization_designs, physical_bundles)
#     Card-issuing product is for embedded fintechs; specialized workflows.
# - Stripe Terminal (locations, readers, connection_tokens, configurations)
#     POS hardware; sessions span physical devices, not what an agent drives.
# - Stripe Climate (orders, products, suppliers)
#     Carbon-removal commitments; niche.
# - Stripe Apps (secrets, monitor_event)
#     Marketplace app authoring surface; not a customer surface.
# - Reporting (report_runs, report_types, sigma queries)
#     Admin / data-warehouse surface; ask the user to use the dashboard.
# - Setup intents (full CRUD)
#     Server-side SetupIntent creation is rarely useful — the client SDKs
#     handle the SCA flow. The agent has no way to complete a SetupIntent
#     without browser/mobile help. If a use case emerges, add a single
#     `create_stripe_setup_intent` to `stripe_payment_methods`.
# - Sources (legacy payment object), Tokens (browser-side)
#     Both superseded by PaymentMethods; including them encourages the LLM
#     to pick the wrong primitive.
# - Tax rates / shipping rates CRUD, billing portal configurations CRUD
#     Configuration-as-code surface; users overwhelmingly set these once
#     via the dashboard. Re-add if a concrete request comes in.
# - Credit notes
#     Refund-with-paperwork; useful but adds 6+ endpoints. Hold until a
#     user actually asks. Refunds + invoice voiding + uncollectible cover
#     ~95% of the same ground.
# - Customer Sessions (server SDK helper for Elements)
#     Client-SDK plumbing — not actionable server-side.
# - Tax IDs on customers (CRUD)
#     Niche compliance metadata. Most agents don't write these.
