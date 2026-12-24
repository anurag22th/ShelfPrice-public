"""One function per store platform.

Each takes (client, base_url, isbn) and returns an offer dict, or None when the
store does not list that ISBN.
"""
import html
import json
import re
from urllib.parse import quote


def offer(url, title, price, *, mrp=None, binding=None, in_stock=None,
          delivery_fee=None, condition="new"):
    return {
        "url": url,
        "title": title,
        "price": float(price),
        "mrp": float(mrp) if mrp else None,
        "binding": normalise_binding(binding),
        "in_stock": in_stock,
        "delivery_fee": None if delivery_fee is None else float(delivery_fee),
        "condition": condition,
    }


def normalise_binding(value):
    text = (value or "").lower().replace(" ", "")
    if "paper" in text or "soft" in text:
        return "paperback"
    if "hard" in text:
        return "hardcover"
    return None


def visible_text(page):
    page = re.sub(r"(?is)<(script|style|svg)[^>]*>.*?</\1>", " ", page)
    parts = html.unescape(re.sub(r"(?s)<[^>]+>", "\n", page)).split("\n")
    return "|".join(p.strip() for p in parts if p.strip())


def product_json_ld(page):
    for block in re.findall(r"(?is)<script[^>]*ld\+json[^>]*>(.*?)</script>", page):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        for entry in data if isinstance(data, list) else [data]:
            if isinstance(entry, dict) and entry.get("@type") == "Product":
                return entry
    return None


def json_ld(page):
    """Every JSON-LD object on the page, including those nested in lists and graphs."""
    stack = []
    for block in re.findall(r"(?is)<script[^>]*ld\+json[^>]*>(.*?)</script>", page):
        try:
            stack.append(json.loads(block, strict=False))
        except ValueError:
            continue
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            yield item
            stack.extend(item.values())


def best_listed_offer(page, isbn, currency):
    """Cheapest copy of exactly this ISBN: in stock before sold out, new before used."""
    found = []
    for item in json_ld(page):
        if item.get("@type") != "Offer" or item.get("gtin13") != isbn:
            continue
        price = float(item.get("price") or 0)
        if price > 0 and item.get("priceCurrency") == currency:
            in_stock = item.get("availability", "").endswith("InStock")
            new = item.get("itemCondition", "").endswith("NewCondition")
            found.append((not in_stock, not new, price, in_stock, new))
    if not found:
        return None
    _, _, price, in_stock, new = min(found)
    return {"price": price, "in_stock": in_stock, "condition": "new" if new else "used"}


def thriftbooks(client, base_url, isbn):
    url = f"{base_url}/browse/?b.search={isbn}"
    page = client.get(url)
    best = best_listed_offer(page, isbn, "USD") if page else None
    if not best:
        return None
    title = next((i.get("name") for i in json_ld(page) if "Book" in str(i.get("@type"))), None)
    return offer(url, title, best.pop("price"), **best)


def worldofbooks(client, base_url, isbn):
    found = client.get(f"{base_url}/en-gb/search/suggest.json?q={isbn}&resources[type]=product")
    if not found:
        return None
    for item in json.loads(found)["resources"]["results"]["products"]:
        if isbn not in item.get("handle", ""):
            continue
        url = f"{base_url}{item['url'].split('?')[0]}"
        page = client.get(url)
        best = best_listed_offer(page, isbn, "GBP") if page else None
        return offer(url, item["title"], best.pop("price"), **best) if best else None
    return None


def barnesandnoble(client, base_url, isbn):
    url = f"{base_url}/s/{isbn}"  # redirects to the book's page
    page = client.get(url)
    for item in json_ld(page) if page else ():
        # One page lists every edition; only the variant with this ISBN counts.
        listed = item.get("offers")
        if item.get("sku") == isbn and isinstance(listed, dict) and listed.get("price"):
            if listed.get("priceCurrency") != "USD":
                raise ValueError("price is not in US dollars")
            return offer(
                url, item.get("name"), listed["price"],
                binding=item.get("bookFormat"),
                in_stock=listed.get("availability", "").endswith("InStock"))
    return None


def shopify_isbn(client, base_url, isbn):
    """A Shopify store whose product addresses contain the ISBN.

    Stricter than `shopify`: a boxed set that merely mentions the ISBN is not the book.
    """
    page = client.get(f"{base_url}/search/suggest.json?q={isbn}&resources[type]=product")
    if not page:
        return None
    for item in json.loads(page)["resources"]["results"]["products"]:
        if isbn in item.get("handle", ""):
            return offer(
                f"{base_url}{item['url'].split('?')[0]}", item["title"], item["price"],
                mrp=float(item.get("compare_at_price_max") or 0) or None,
                in_stock=item.get("available"))
    return None


def bookswagon(client, base_url, isbn):
    url = f"{base_url}/book/x/{isbn}"  # the store ignores the slug
    page = client.get(url)
    product = product_json_ld(page) if page else None
    if not product or product.get("gtin13") != isbn:
        return None
    offers = product.get("offers") or {}
    offers = offers[0] if isinstance(offers, list) else offers
    if not offers.get("price"):
        return None
    text = visible_text(page)
    mrp = re.search(rf"₹\s*{int(float(offers['price']))}\|₹\s*([\d,]+)", text)
    binding = re.search(r"\(\|(Paperback|Hardback|Hardcover)\|\)", text)
    return offer(
        url, product.get("name"), offers["price"],
        mrp=mrp.group(1).replace(",", "") if mrp else None,
        binding=binding.group(1) if binding else None,
        in_stock="InStock" in offers.get("availability", ""),
        delivery_fee=0 if "Free Shipping in India" in text else None,
    )


def bookchor(client, base_url, isbn):
    url = f"{base_url}/book/{isbn}/x"
    page = client.get(url)
    product = product_json_ld(page) if page else None
    if not product or product.get("isbn") != isbn or not product.get("offers"):
        return None
    offers = product["offers"][0]
    return offer(
        url, product.get("name"), offers["price"],
        mrp=offers.get("highPrice"),
        binding=product.get("bookFormat"),
        in_stock="InStock" in offers.get("availability", ""),
        # The store sells used and new copies and the page data does not say which.
        condition="unverified",
    )


def sapnaonline(client, base_url, isbn):
    page = client.get(f"{base_url}/search?keyword={isbn}")
    if not page:
        return None
    match = re.search(r'(?s)id="__NEXT_DATA__"[^>]*>(.*?)</script>', page)
    if not match:
        raise ValueError("search data missing from page")
    state = json.loads(match.group(1))["props"]["pageProps"].get("apolloState", {})
    for key, item in state.items():
        if key.startswith("CatalogEsEntity") and item.get("product_sku") == isbn:
            return offer(
                f"{base_url}/shop/{item['product_seo_url']}",
                item["product_name"], item["product_unit_price"],
                mrp=item.get("product_msrp"),
                binding=item.get("product_binding"),
                in_stock=(item.get("product_stock") or 0) > 0,
                delivery_fee=item.get("product_shipping_charges"),
            )
    return None


def shopify(client, base_url, isbn):
    page = client.get(f"{base_url}/search/suggest.json?q={quote(isbn)}&resources[type]=product")
    if not page:
        return None
    for item in json.loads(page)["resources"]["results"]["products"]:
        searchable = [item.get("handle", ""), item.get("title", ""),
                      item.get("body", ""), *item.get("tags", [])]
        if any(isbn in value for value in searchable):
            mrp = float(item.get("compare_at_price_max") or 0)
            return offer(
                f"{base_url}{item['url'].split('?')[0]}",
                item["title"], item["price"],
                mrp=mrp or None,
                in_stock=item.get("available"),
            )
    return None


def woocommerce(client, base_url, isbn):
    page = client.get(f"{base_url}/wp-json/wc/store/v1/products?search={quote(isbn)}")
    if not page:
        return None
    for item in json.loads(page.strip()):
        if isbn not in json.dumps(item):
            continue
        prices = item["prices"]
        unit = 10 ** prices.get("currency_minor_unit", 2)
        return offer(
            item["permalink"], html.unescape(item["name"]),
            int(prices["price"]) / unit,
            mrp=int(prices.get("regular_price") or 0) / unit or None,
            in_stock=item.get("is_in_stock"),
        )
    return None


def isbn10(isbn13):
    """Amazon addresses a book by its ISBN-10. Only 978 ISBNs have one."""
    if not isbn13.startswith("978"):
        return None
    core = isbn13[3:12]
    check = -sum((10 - i) * int(d) for i, d in enumerate(core)) % 11
    return core + ("X" if check == 10 else str(check))


def amazon(client, base_url, isbn):
    asin = isbn10(isbn)
    if not asin:
        return None
    url = f"{base_url}/dp/{asin}"
    page = client.get(url)
    # Without a cart button, the first price on the page may belong to another product.
    if not page or 'id="add-to-cart-button"' not in page:
        return None
    text = visible_text(page)
    listed = re.search(r"ISBN-13\D{0,20}(\d{3})-?(\d{10})", text)
    if not listed or "".join(listed.groups()) != isbn:
        return None  # a different edition
    title = re.search(r'id="productTitle"[^>]*>([^<]+)', page)
    price = re.search(r'"priceAmount":([\d.]+)', page)
    if not title or not price:
        raise ValueError("title or price missing from product page")
    mrp = re.search(r'apex-basisprice-value"[^>]*><span class="a-offscreen">\D*([\d,.]+)', page)
    binding = re.search(r"Format:\|(Paperback|Hardcover)", text)
    return offer(
        url, html.unescape(title.group(1)).strip(), price.group(1),
        mrp=mrp.group(1).replace(",", "") if mrp else None,
        binding=binding.group(1) if binding else None,
        in_stock=True,
    )


def flipkart(client, base_url, isbn):
    url = f"{base_url}/book/p/itme?pid={isbn}"  # a book's product id is its ISBN
    page = client.get(url)
    if not page:
        return None
    product = product_json_ld(page)
    if not product:
        if "Something went wrong" in page:
            raise ValueError("Flipkart returned its error page")
        return None
    offers = product.get("offers") or {}
    if product.get("sku") != isbn or not offers.get("price"):
        return None
    text = visible_text(page)
    mrp = re.search(rf"\d+%\|([\d,]+)\|₹{int(float(offers['price']))}\b", text)
    binding = re.search(r"Product Form\|(Paperback|Hardcover)", text)
    shipping = (offers.get("shippingDetails") or {}).get("shippingRate") or {}
    return offer(
        url, product.get("name"), offers["price"],
        mrp=mrp.group(1).replace(",", "") if mrp else None,
        binding=binding.group(1) if binding else None,
        in_stock="InStock" in offers.get("availability", ""),
        delivery_fee=shipping.get("value"),
        condition="new" if "NewCondition" in offers.get("itemCondition", "") else "unverified",
    )


ADAPTERS = {
    "amazon": amazon,
    "barnesandnoble": barnesandnoble,
    "thriftbooks": thriftbooks,
    "worldofbooks": worldofbooks,
    "shopify_isbn": shopify_isbn,
    "flipkart": flipkart,
    "bookswagon": bookswagon,
    "bookchor": bookchor,
    "sapnaonline": sapnaonline,
    "shopify": shopify,
    "woocommerce": woocommerce,
}
