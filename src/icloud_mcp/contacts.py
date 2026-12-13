"""CardDAV operations for iCloud contacts (direct HTTP/WebDAV, RFC 6352)."""

import logging
from typing import Any
from urllib.parse import urljoin

import requests
import vobject
from defusedxml import ElementTree as ET
from requests.auth import HTTPBasicAuth

from .auth import require_auth
from .config import config
from .mail_utils import clean_rich_text
from .urls import ensure_dav_url

logger = logging.getLogger(__name__)

NS = {"d": "DAV:", "card": "urn:ietf:params:xml:ns:carddav"}
TIMEOUT = 30


def _get_carddav_session(email: str, password: str) -> requests.Session:
    session = requests.Session()
    session.auth = HTTPBasicAuth(email, password)
    session.headers.update(
        {"Content-Type": "text/xml; charset=utf-8", "User-Agent": "iCloud-MCP/0.2"}
    )
    return session


def _discover_principal(session: requests.Session, base_url: str) -> str:
    body = """<?xml version="1.0" encoding="UTF-8"?>
    <d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>"""
    response = session.request(
        "PROPFIND", base_url, data=body, headers={"Depth": "0"}, timeout=TIMEOUT
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    elem = root.find(".//d:current-user-principal/d:href", NS)
    if elem is not None and elem.text:
        return urljoin(base_url, elem.text)
    raise ValueError("Could not discover CardDAV principal URL")


def _discover_addressbook_home(session: requests.Session, principal_url: str) -> str:
    body = """<?xml version="1.0" encoding="UTF-8"?>
    <d:propfind xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
        <d:prop><card:addressbook-home-set/></d:prop>
    </d:propfind>"""
    response = session.request(
        "PROPFIND", principal_url, data=body, headers={"Depth": "0"}, timeout=TIMEOUT
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    elem = root.find(".//card:addressbook-home-set/d:href", NS)
    if elem is not None and elem.text:
        return urljoin(principal_url, elem.text)
    raise ValueError("Could not discover addressbook home URL")


def _list_addressbooks(session: requests.Session, home_url: str) -> list[dict[str, str]]:
    body = """<?xml version="1.0" encoding="UTF-8"?>
    <d:propfind xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
        <d:prop><d:displayname/><d:resourcetype/><card:addressbook-description/></d:prop>
    </d:propfind>"""
    response = session.request(
        "PROPFIND", home_url, data=body, headers={"Depth": "1"}, timeout=TIMEOUT
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)

    addressbooks = []
    for resp in root.findall(".//d:response", NS):
        href = resp.find("d:href", NS)
        rtype = resp.find(".//d:resourcetype", NS)
        if rtype is None or rtype.find("card:addressbook", NS) is None:
            continue
        name = resp.find(".//d:displayname", NS)
        addressbooks.append(
            {
                "url": urljoin(home_url, href.text) if href is not None and href.text else "",
                "name": name.text if name is not None and name.text else "Unnamed",
            }
        )
    return addressbooks


def _default_addressbook_url(session: requests.Session) -> str:
    principal_url = _discover_principal(session, config.CARDDAV_SERVER)
    home_url = _discover_addressbook_home(session, principal_url)
    addressbooks = _list_addressbooks(session, home_url)
    if not addressbooks:
        raise ValueError("No addressbooks found for this account")
    url = addressbooks[0]["url"]
    return url if url.endswith("/") else url + "/"


def _fetch_all_vcards(session: requests.Session, addressbook_url: str) -> list[dict[str, Any]]:
    body = """<?xml version="1.0" encoding="UTF-8"?>
    <card:addressbook-query xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
        <d:prop><d:getetag/><card:address-data/></d:prop>
    </card:addressbook-query>"""
    response = session.request(
        "REPORT", addressbook_url, data=body, headers={"Depth": "1"}, timeout=TIMEOUT
    )
    response.raise_for_status()

    vcards = []
    root = ET.fromstring(response.content)
    for resp in root.findall(".//d:response", NS):
        href = resp.find("d:href", NS)
        data = resp.find(".//card:address-data", NS)
        etag = resp.find(".//d:getetag", NS)
        if data is not None and data.text:
            vcards.append(
                {
                    "url": urljoin(addressbook_url, href.text) if href is not None and href.text else "",
                    "data": data.text,
                    "etag": etag.text if etag is not None else "",
                }
            )
    return vcards


def _format_address(adr: Any) -> str:
    value = getattr(adr, "value", None)
    if value is None:
        return ""
    parts = [
        getattr(value, "street", ""),
        getattr(value, "city", ""),
        getattr(value, "region", ""),
        getattr(value, "code", ""),
        getattr(value, "country", ""),
    ]
    joined = ", ".join(str(p).replace("\n", " ").strip() for p in parts if p)
    return joined or str(value).replace("\n", " ").strip()


def _vcard_to_dict(vcard: Any, url: str) -> dict[str, Any]:
    def text(attr: str) -> str:
        prop = getattr(vcard, attr, None)
        return str(prop.value) if prop is not None and prop.value else ""

    contact: dict[str, Any] = {
        "id": url,
        "url": url,
        "name": text("fn"),
        "phones": [],
        "emails": [],
        "addresses": [],
        "organization": "",
        "title": text("title"),
        "notes": clean_rich_text(text("note")),
    }
    org = getattr(vcard, "org", None)
    if org is not None and org.value:
        contact["organization"] = str(org.value[0]) if isinstance(org.value, list) else str(org.value)
    for tel in getattr(vcard, "tel_list", []) or []:
        if getattr(tel, "value", None):
            contact["phones"].append(str(tel.value))
    for em in getattr(vcard, "email_list", []) or []:
        if getattr(em, "value", None):
            contact["emails"].append(str(em.value))
    for adr in getattr(vcard, "adr_list", []) or []:
        try:
            formatted = _format_address(adr)
        except Exception:
            continue
        if formatted:
            contact["addresses"].append(formatted)
    return contact


def list_contacts(limit: int | None = None) -> list[dict[str, Any]]:
    email, password = require_auth()
    session = _get_carddav_session(email, password)
    addressbook_url = _default_addressbook_url(session)

    result = []
    for item in _fetch_all_vcards(session, addressbook_url):
        if limit and len(result) >= limit:
            break
        try:
            vcard = vobject.readOne(item["data"])
        except Exception as e:
            logger.debug("Skipping unparsable vCard %s: %s", item["url"], e)
            continue
        contact = _vcard_to_dict(vcard, item["url"])
        if contact["name"] or contact["phones"] or contact["emails"]:
            result.append(contact)
    return result


def _require_single_vcard(text: str, contact_id: str) -> Any:
    try:
        cards = list(vobject.readComponents(text))
    except Exception as e:
        raise ValueError(f"{contact_id} is not a contact: {e}") from e
    if len(cards) != 1 or cards[0].name.upper() != "VCARD":
        raise ValueError(f"{contact_id} is not a single contact; refusing to modify it")
    return cards[0]


def get_contact(contact_id: str) -> dict[str, Any]:
    contact_id = ensure_dav_url(contact_id, "carddav", "contact", "item")
    email, password = require_auth()
    session = _get_carddav_session(email, password)
    response = session.get(contact_id, timeout=TIMEOUT)
    response.raise_for_status()
    return _vcard_to_dict(vobject.readOne(response.text), contact_id)


def search_contacts(query: str, limit: int | None = None) -> list[dict[str, Any]]:
    needle = query.lower().strip()
    digits = "".join(ch for ch in needle if ch.isdigit())
    matches = []
    for contact in list_contacts():
        haystack = [
            contact.get("name", ""),
            contact.get("organization", ""),
            contact.get("notes", ""),
            *contact.get("emails", []),
        ]
        phone_hit = bool(digits) and any(
            digits in "".join(ch for ch in phone if ch.isdigit()) for phone in contact.get("phones", [])
        )
        if phone_hit or any(needle in value.lower() for value in haystack if value):
            matches.append(contact)
            if limit and len(matches) >= limit:
                break
    return matches
