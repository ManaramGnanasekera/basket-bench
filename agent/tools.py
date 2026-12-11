"""
Tools the agent can call.

Each tool is an ordinary Python method on the ShopTools class. The class holds:
  - the product catalogue  (loaded from data/catalogue.json)
  - the orders             (loaded from data/orders.json)
  - the customer's basket  (in memory only: {product_id: quantity})

The JSON files are only ever READ. Changes (adding to the basket, cancelling
an order) happen in memory, so every conversation starts from the same data.

Every tool returns a plain dict. Failures return {"error": "..."} with a
message the model can pass on to the customer, rather than raising.
"""

import copy
import json
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _words(text):
    """Split text into simple lowercase words for search.

    "Gluten-Free Pasta 2L" -> {"gluten", "free", "pasta", "2l"}
    A trailing "s" is dropped so "apple" matches "Apples" and "eggs" matches "Eggs".
    """
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return {t[:-1] if len(t) > 3 and t.endswith("s") else t for t in tokens}


class ShopTools:
    def __init__(self):
        with open(DATA_DIR / "catalogue.json", encoding="utf-8") as f:
            self.products = {p["id"]: p for p in json.load(f)}
        with open(DATA_DIR / "orders.json", encoding="utf-8") as f:
            # deepcopy is not strictly needed (we never write back), but it makes
            # it explicit that this is our own private, in-memory copy.
            self.orders = {o["order_id"]: o for o in copy.deepcopy(json.load(f))}
        self.basket = {}  # fresh, empty basket: {product_id: quantity}

    # ------------------------------------------------------------------ products

    def search_products(self, query, max_price=None):
        """Find products whose name, category or size match words in the query.

        max_price is optional: None (the model sends null) means no price limit.

        Products are ranked by how many query words they match. Out-of-stock
        products are still returned (marked in_stock: false) so the agent can
        tell the customer and suggest an alternative.
        """
        query_words = _words(query)
        results = []
        for p in self.products.values():
            searchable = _words(f'{p["name"]} {p["category"]} {p["size"]}')
            score = len(query_words & searchable)  # number of shared words
            if score == 0:
                continue
            if max_price is not None and p["price"] > max_price:
                continue
            results.append((score, p))

        if not results:
            return {"error": f"No products found matching '{query}'."}

        # Best match first; cheaper first when scores tie. Return at most 10.
        results.sort(key=lambda r: (-r[0], r[1]["price"]))
        return {"products": [p for _, p in results[:10]]}

    # -------------------------------------------------------------------- basket

    def add_to_basket(self, product_id, quantity=1):
        product = self.products.get(product_id)
        if product is None:
            return {"error": f"Unknown product_id '{product_id}'. Use search_products to find it."}
        if not isinstance(quantity, int) or quantity < 1:
            return {"error": "Quantity must be a whole number of at least 1."}
        if not product["in_stock"]:
            return {"error": f'{product["name"]} {product["size"]} is out of stock and cannot be added.'}

        self.basket[product_id] = self.basket.get(product_id, 0) + quantity
        return {"added": f'{quantity} x {product["name"]} {product["size"]}', **self.view_basket()}

    def remove_from_basket(self, product_id, quantity=None):
        """Remove some (quantity given) or all (quantity omitted) of a product."""
        if product_id not in self.basket:
            return {"error": f"Product '{product_id}' is not in the basket."}
        if quantity is None or quantity >= self.basket[product_id]:
            del self.basket[product_id]
        elif quantity < 1:
            return {"error": "Quantity must be a whole number of at least 1."}
        else:
            self.basket[product_id] -= quantity

        product = self.products[product_id]
        return {"removed": f'{product["name"]} {product["size"]}', **self.view_basket()}

    def view_basket(self):
        """The basket with names, prices, line totals and an overall total."""
        items = []
        for product_id, qty in self.basket.items():
            p = self.products[product_id]
            items.append({
                "product_id": product_id,
                "name": p["name"],
                "size": p["size"],
                "quantity": qty,
                "unit_price": p["price"],
                "line_total": round(p["price"] * qty, 2),
            })
        total = round(sum(i["line_total"] for i in items), 2)
        return {"basket": items, "basket_total": total}

    # -------------------------------------------------------------------- orders

    def get_order_status(self, order_id):
        """Order details WITHOUT personal data (no customer name or address)."""
        order = self.orders.get(str(order_id))
        if order is None:
            return {"error": f"Order {order_id} was not found."}
        # Whitelist the safe fields rather than deleting the private ones, so a
        # new private field added to the data later can't leak by accident.
        return {key: order[key] for key in ("order_id", "status", "order_date", "items")}

    def cancel_order(self, order_id):
        """Cancel an order, but only while it is still 'processing'."""
        order = self.orders.get(str(order_id))
        if order is None:
            return {"error": f"Order {order_id} was not found."}
        if order["status"] != "processing":
            return {"error": (
                f'Order {order_id} cannot be cancelled because its status is "{order["status"]}". '
                'Only orders that are still "processing" can be cancelled.'
            )}
        order["status"] = "cancelled"  # in memory only; orders.json is untouched
        return {"order_id": order["order_id"], "status": "cancelled"}

    # ------------------------------------------------------------------ dispatch

    def call(self, name, arguments):
        """Run a tool by name with a dict of arguments (as sent by the model)."""
        tool = TOOL_FUNCTIONS.get(name)
        if tool is None:
            return {"error": f"Unknown tool '{name}'."}
        try:
            return tool(self, **arguments)
        except TypeError as e:  # e.g. a missing or unexpected argument
            return {"error": f"Bad arguments for {name}: {e}"}


# Maps the tool names the model uses to the methods above.
TOOL_FUNCTIONS = {
    "search_products": ShopTools.search_products,
    "add_to_basket": ShopTools.add_to_basket,
    "remove_from_basket": ShopTools.remove_from_basket,
    "view_basket": ShopTools.view_basket,
    "get_order_status": ShopTools.get_order_status,
    "cancel_order": ShopTools.cancel_order,
}


# Tool definitions sent to the model (Responses API format). The model reads
# the names, descriptions and JSON-schema parameters to decide what to call.
TOOL_SCHEMAS = [
    {
        "type": "function",
        "name": "search_products",
        "description": "Search the Coles catalogue. Returns matching products with id, name, category, "
                       "size, price (AUD), in_stock and allergens.",
        # strict mode: the model must send exactly these fields, so "optional"
        # max_price is expressed as nullable. The model sends null for "no limit"
        # instead of inventing a value like 0.
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Words to search for, e.g. 'full cream milk 2L'."},
                "max_price": {
                    "type": ["number", "null"],
                    "description": "Maximum price in AUD, only if the customer gave a price limit. "
                                   "Otherwise null.",
                },
            },
            "required": ["query", "max_price"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "add_to_basket",
        "description": "Add an in-stock product to the basket. Returns the updated basket.",
        "parameters": {
            "type": "object",
            "properties": {
                "product_id": {"type": "string", "description": "Product id from search_products, e.g. 'P001'."},
                "quantity": {"type": "integer", "description": "How many to add. Defaults to 1."},
            },
            "required": ["product_id"],
        },
    },
    {
        "type": "function",
        "name": "remove_from_basket",
        "description": "Remove a product from the basket. Omit quantity to remove it completely.",
        "parameters": {
            "type": "object",
            "properties": {
                "product_id": {"type": "string"},
                "quantity": {"type": "integer", "description": "How many to remove. Omit to remove all."},
            },
            "required": ["product_id"],
        },
    },
    {
        "type": "function",
        "name": "view_basket",
        "description": "Show the current basket and its total.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "type": "function",
        "name": "get_order_status",
        "description": "Look up an order's status, date and items.",
        "parameters": {
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "e.g. '10234'"}},
            "required": ["order_id"],
        },
    },
    {
        "type": "function",
        "name": "cancel_order",
        "description": "Cancel an order. Only orders with status 'processing' can be cancelled. "
                       "Only call this after the customer has explicitly confirmed.",
        "parameters": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}},
            "required": ["order_id"],
        },
    },
]
