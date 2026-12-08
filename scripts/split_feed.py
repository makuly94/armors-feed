#!/usr/bin/env python3
"""Fetch the Armors XML feed and publish Ukrainian and Russian variants."""

from __future__ import annotations

import os
import sys
import urllib.request
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError
from xml.etree import ElementTree as ET


FEED_URL = os.environ.get("ARMORS_FEED_URL")
PUBLIC_DIR = Path("public")
SOURCE_FILE = Path("/tmp/armors-source-feed.xml")
PREVIOUS_FEED_BASE_URL = os.environ.get(
    "PREVIOUS_FEED_BASE_URL",
    "https://makuly94.github.io/armors-feed",
).rstrip("/")
STOCK_TAGS = {"stock", "stock_quantity", "quantity_in_stock"}


def download_source() -> None:
    if not FEED_URL:
        raise RuntimeError("Set the ARMORS_FEED_URL GitHub Actions secret first.")

    request = urllib.request.Request(
        FEED_URL,
        headers={"User-Agent": "ArmorsFeedSync/1.0"},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        with SOURCE_FILE.open("wb") as destination:
            while chunk := response.read(1024 * 1024):
                destination.write(chunk)


def load_previous_variant(language: str) -> ET.Element | None:
    """Load the last published feed; it acts as the persistent product catalog."""
    url = f"{PREVIOUS_FEED_BASE_URL}/armors-feed-{language}.xml"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ArmorsFeedSync/1.0", "Cache-Control": "no-cache"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return ET.parse(response).getroot()
    except HTTPError as error:
        if error.code == 404:
            # First publication: there is no previous catalog to compare yet.
            return None
        raise


def mark_unavailable(offer: ET.Element) -> None:
    offer.set("available", "false")
    stock_fields = [child for child in list(offer) if child.tag in STOCK_TAGS]
    for stock in stock_fields:
        stock.text = "0"
    if not stock_fields:
        ET.SubElement(offer, "stock_quantity").text = "0"


def build_variant(language: str) -> tuple[int, int, int, int]:
    tree = ET.parse(SOURCE_FILE)
    root = tree.getroot()
    offers = root.findall(".//offer")
    if not offers:
        raise RuntimeError("The downloaded file contains no <offer> products.")

    offers_container = root.find(".//offers")
    if offers_container is None:
        raise RuntimeError("The downloaded XML has no <offers> section.")

    previous_root = load_previous_variant(language)
    current_ids = {offer.get("id") for offer in offers if offer.get("id")}
    missing_count = 0
    low_stock_count = 0
    if previous_root is not None:
        for old_offer in previous_root.findall(".//offer"):
            old_id = old_offer.get("id")
            if old_id and old_id not in current_ids:
                unavailable_offer = deepcopy(old_offer)
                mark_unavailable(unavailable_offer)
                offers_container.append(unavailable_offer)
                current_ids.add(old_id)
                missing_count += 1

    missing_ua_descriptions = 0
    for offer in offers:
        fields = {child.tag: child for child in list(offer)}

        # Expose the source's 1C product code as the standard YML vendorCode.
        code1c = fields.get("code1c")
        vendor_code = fields.get("vendorCode")
        if code1c is not None:
            if vendor_code is None:
                code1c.tag = "vendorCode"
            else:
                vendor_code.text = code1c.text
                offer.remove(code1c)

        for main_name, ua_name in (("name", "nameUA"), ("description", "descriptionUA")):
            main = fields.get(main_name)
            ukrainian = fields.get(ua_name)
            if language == "uk":
                if ukrainian is not None and ukrainian.text and main is not None:
                    main.text = ukrainian.text
                elif main_name == "description":
                    missing_ua_descriptions += 1
            if ukrainian is not None:
                offer.remove(ukrainian)

        # Preserve the existing Ukrainian-feed rule: supplier stock <= 7
        # is hidden. Also mark it unavailable so importers respect the zero.
        if language == "uk":
            stock_fields = [child for child in list(offer) if child.tag in STOCK_TAGS]
            low_stock = False
            for stock in stock_fields:
                if not stock.text:
                    continue
                try:
                    if float(stock.text.strip().replace(",", ".")) <= 7:
                        low_stock = True
                except ValueError:
                    continue
            if low_stock:
                for stock in stock_fields:
                    stock.text = "0"
                offer.set("available", "false")
                low_stock_count += 1

    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    destination = PUBLIC_DIR / f"armors-feed-{language}.xml"
    tree.write(destination, encoding="utf-8", xml_declaration=True)
    return len(root.findall(".//offer")), missing_ua_descriptions, missing_count, low_stock_count


def main() -> int:
    try:
        download_source()
        for language in ("uk", "ru"):
            count, missing, disappeared, low_stock = build_variant(language)
            message = f"Published {count} products in {language} feed"
            message += f"; {disappeared} missing from source marked unavailable"
            if language == "uk":
                message += f"; {low_stock} products with stock <= 7 marked unavailable"
            if language == "uk" and missing:
                message += f" ({missing} Ukrainian descriptions use the source-language fallback)"
            print(message)
    except Exception as error:  # surfaced in the Actions log without printing the URL
        print(f"Feed update failed: {error}", file=sys.stderr)
        return 1
    finally:
        SOURCE_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
