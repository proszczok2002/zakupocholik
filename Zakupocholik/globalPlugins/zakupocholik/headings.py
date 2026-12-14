from functools import cache
import re
from time import monotonic
from typing import NamedTuple
from urllib.parse import urlsplit

import api
import browseMode
from comtypes import COMError
import controlTypes
import core
from exceptions import CallCancelled
from NVDAObjects import NVDAObject
import speech
import textInfos
from textInfos.offsets import Offsets
import ui
from virtualBuffers import VBufStorage_findMatch_word, VirtualBuffer

from .portal_settings import enabled_portal_options
from .sites import (
    OLX_HOSTS, OLX_OFFER_PATHS, PEPPER_HOSTS, PEPPER_POST_SECTIONS, VINTED_HOSTS, is_offer_link, olx_page,
    pepper_post, site_url,
)


LEVEL = 4
DESCRIPTION_LEVEL = 2
HEADING_LEVELS = {f"heading{level}": level for level in range(1, 7)}
DESCRIPTION_CLASS = "u-overflow-hidden"
VINTED_ACTIONS = frozenset({"Kup teraz", "Zaproponuj cenę", "Zapytaj", "Wyślij wiadomość"})
VINTED_MEMBER = re.compile(r"^https://(?:www\.)?vinted\.pl/member/[0-9]+(?:[/?#-]|$)")
OLX_PROFILE_PATH = re.compile(r"/(?:d/)?oferty/uzytkownik/([a-zA-Z0-9_-]+)/?")
OLX_WATCHLIST_PATH = re.compile(r"/(?:d/)?obserwowane(?:/|$)")
VINTED_PROFILE_PATH = re.compile(r"/member/([0-9]+)(?:-[^/]+)?/?")
VINTED_PROFILE_VIEW_PATH = re.compile(r"/member/(?:general/search|following|followers|[0-9]+(?:-[^/]+)?)(?:/|$)")
VINTED_ITEM_PATH = re.compile(r"/items/([0-9]+)(?:-[^/]+)?/?")
PEPPER_COMMENT_ID = re.compile(r"(comment|reply)-([0-9]+)")
PEPPER_COMMENT_AUTHOR = "overflow--ellipsis"
PEPPER_COMMENT_BODY = "userHtml-content"
PEPPER_COMMENTS_LEVEL = 2
PEPPER_RELATED_LEVEL = 3
PEPPER_COMMENTS_TITLE = re.compile(r"(?:[0-9][0-9 ]* )?komentarz(?:e|y)?", re.IGNORECASE)
PEPPER_COMMENTS_IDS = ("comments", "thread-comments")
PEPPER_RELATED_WIDGET = "exploreMoreRelatedWidget"
PEPPER_RELATED_TITLES = {
    "sprawdź również": "Podobne oferty",
    "podobne oferty": "Podobne oferty",
    "podobne okazje": "Podobne oferty",
    "powiązane oferty": "Podobne oferty",
    "powiązane okazje": "Podobne oferty",
    "podobne kupony": "Podobne kupony",
    "podobne dyskusje": "Podobne dyskusje",
    "powiązane dyskusje": "Podobne dyskusje",
}
PEPPER_CARD_CLAMP = frozenset({"overflow--clamp-s-2", "overflow--clamp-s-3"})
PEPPER_MORE_REPLIES = re.compile(r"(?:Zobacz więcej|Pokaż(?: więcej)?) odpowiedzi(?: \([0-9]+\))?", re.IGNORECASE)
VINTED_DETAILS = re.compile(
    r",\s+(?:(?:marka|stan|rozmiar):\s*|(?=\d[\d\s.,]*\s*zł(?:\s*,\s*\d|\s+(?:łącznie|zawiera))))",
    re.IGNORECASE,
)
SELLER_PREFIX = re.compile(
    r"^(?:seller profile of|profil sprzedającego|profil sprzedającej|profil użytkownika|profil użytkowniczki)\s+",
    re.IGNORECASE,
)
VINTED_SPOTLIGHT = re.compile(
    r"^(?:Promocja\s+)?Ekspozycja użytkowniczki lub użytkownika\s+(.+?)(?:\.\s+(?:Ocena|Liczba opinii):|\.?$)",
    re.IGNORECASE,
)
PLACEHOLDER_NAMES = frozenset({
    "awatar", "avatar", "logo", "obraz", "zdjęcie", "zdjęcie profilowe", "profil", "moje konto", "twoje konto",
    "mój profil", "profil sprzedającego", "profil sprzedającej", "profil użytkownika", "profil użytkowniczki",
    "seller profile", "zobacz profil", "wyświetl profil", "zobacz ogłoszenia", "zobacz wszystkie ogłoszenia",
    "wszystkie ogłoszenia", "przejdź do treści", "obserwuj", "przestań obserwować", "więcej", "pokaż więcej",
})
NAVIGATION_LANDMARKS = frozenset({"navigation", "banner", "contentinfo"})
NON_TITLE_CONTENT = frozenset({controlTypes.Role.GRAPHIC, controlTypes.Role.BUTTON})
VINTED_RATING_CLASS = "web_ui__Rating__rating"
VINTED_PROFILE_CELL = "web_ui__Cell__link"
VINTED_NO_REVIEWS = re.compile(r"[\s,]*(?:brak opinii|no reviews(?: yet)?)\.?\s*$", re.IGNORECASE)
VINTED_SECTION_OPTIONS = {
    "Zdjęcia": "photos",
    "Cena": "priceSection",
    "Parametry przedmiotu": "details",
    "Opis oferty": "description",
    "Zakup i kontakt": "contact",
    "Sprzedający": "seller",
}


class _OfferHeading(browseMode.TextInfoQuickNavItem):
    def __init__(self, document, text_info, identifier, title, level=LEVEL, description=None):
        super().__init__("heading", document, text_info)
        self.title = title
        self.level = level
        self.description = description
        self.vbufFieldIdentifier = identifier

    @property
    def label(self):
        return self.title

    @property
    def obj(self):
        return self.document.getNVDAObjectFromIdentifier(*self.vbufFieldIdentifier)

    def isChild(self, parent):
        if isinstance(parent, _OfferHeading):
            return self.level > parent.level
        try:
            fields = parent.textInfo._getControlFieldAttribs(*parent.vbufFieldIdentifier)
            return self.level > int(fields["level"])
        except (AttributeError, LookupError, TypeError, ValueError):
            return super().isChild(parent)

    def report(self, readUnit=None):
        sequence = speech.getPropertiesSpeech(
            reason=controlTypes.OutputReason.QUICKNAV,
            name=self.title,
            role=controlTypes.Role.HEADING,
            roleText=_("heading level %d") % self.level,
        )
        if self.description:
            sequence.append(self.description)
        speech.speak(sequence)


class _PepperCommentHeading(_OfferHeading):
    def __init__(
        self, document, info, identifier, label, comment_id, parent_id, is_reply, native_heading, *, body_info,
    ):
        super().__init__(document, info, identifier, label)
        self.comment_id = comment_id
        self.parent_id = parent_id
        self.is_reply = is_reply
        self.native_heading = native_heading
        self.body_info = body_info


class _HeadingCache(NamedTuple):
    key: tuple[str, int, frozenset[str]]
    sections: tuple[_OfferHeading, ...]
    entries: tuple[_OfferHeading, ...]
    entry_ids: set[tuple[str, str]]
    hidden_native: set[tuple[int, int]]
    pepper_comments: tuple[_PepperCommentHeading, ...]


def _heading_site(url):
    if site_url(url, VINTED_HOSTS):
        return "Vinted"
    if site_url(url, PEPPER_HOSTS):
        return "Pepper"
    # Seller storefronts use their own subdomains. The links in the page
    # identify cards independently of search, category and pagination routes.
    if olx_page(url):
        return "OLX"
    return None


def _heading_destination(url, site):
    if site == "Pepper":
        return pepper_post(url)
    parts = site_url(url, OLX_HOSTS if site == "OLX" else VINTED_HOSTS)
    if parts is None:
        return None
    if site == "OLX":
        if profile := OLX_PROFILE_PATH.fullmatch(parts.path):
            return "profile", profile[1]
        if any(parts.path.startswith(prefix) and parts.path != prefix for prefix in OLX_OFFER_PATHS):
            path = parts.path.removeprefix("/d")
            return "offer", path.rstrip("/")
    else:
        if profile := VINTED_PROFILE_PATH.fullmatch(parts.path):
            return "profile", profile[1]
        if item := VINTED_ITEM_PATH.fullmatch(parts.path):
            return "offer", item[1]
    return None


def _field_classes(field):
    return (field.get("IAccessible2::attribute_class") or "").split()


def _link_content(parts, *, suppressed_roles=NON_TITLE_CONTENT):
    fields = []
    text = []
    plain_text = []
    suppressed = []
    for part in parts:
        if isinstance(part, str):
            text.append(part)
            if not suppressed or not suppressed[-1]:
                plain_text.append(part)
        elif isinstance(part, textInfos.FieldCommand):
            if part.command == "controlStart":
                fields.append(part.field)
                classes = _field_classes(part.field)
                suppressed.append(
                    bool(suppressed and suppressed[-1]) or part.field.get("role") in suppressed_roles
                    or VINTED_RATING_CLASS in classes
                )
            elif part.command == "controlEnd" and suppressed:
                suppressed.pop()
    return fields, plain_text, "".join(text)


def _first_title(text, site, kind):
    for line in text.splitlines():
        label = " ".join(line.split()).strip(" \u200b\ufffc")
        if kind == "profile":
            label = SELLER_PREFIX.sub("", label)
        elif site == "Vinted":
            label = VINTED_DETAILS.split(label, maxsplit=1)[0].strip()
        if (label and label.casefold() not in PLACEHOLDER_NAMES
                and not label.startswith(("/", "https://", "http://", "Aby uzyskać brakujące opisy obrazów"))
                and not re.fullmatch(r"[\d\s.,]+\s*zł", label, re.IGNORECASE)):
            return label
    return None


def _link_heading(item, site, current, options):
    fields, plain_parts, text = _link_content(item.textInfo.getTextWithFields())
    document_id, node_id = map(str, item.vbufFieldIdentifier)
    link = next((field for field in fields if field.get("controlIdentifier_docHandle") == document_id
                 and field.get("controlIdentifier_ID") == node_id), None)
    if not link or link.get("role") != controlTypes.Role.LINK:
        return None
    destination = _heading_destination(link.get("IAccessible::value"), site)
    if not destination or destination == current:
        return None
    kind, _ = destination
    if any(field.get("landmark") in NAVIGATION_LANDMARKS for field in fields):
        return None
    if any(field.get("role") == controlTypes.Role.HEADING for field in fields):
        return destination, 4, None
    if site == "Pepper":
        return _pepper_post_heading(item, destination, link, fields, plain_parts, current, options)
    if ("profiles" if kind == "profile" else "posts") not in options:
        return None
    classes = (link.get("IAccessible2::attribute_class") or "").split()
    if site == "Vinted" and kind == "profile" and VINTED_PROFILE_CELL in classes:
        # The member name precedes the review summary. NVDA can combine the
        # name and the ungrouped "No reviews" label in one text run.
        title = next((name for run in plain_parts
                      if (name := _first_title(VINTED_NO_REVIEWS.sub("", run), site, kind))), None)
    else:
        title = _first_title("".join(plain_parts), site, kind)
    if title:
        # A separate photo link can contain a badge, such as free delivery.
        # Prefer the title link while retaining image-only links as a fallback.
        if site == "OLX" and kind == "offer" and any(field.get("role") == controlTypes.Role.GRAPHIC for field in fields):
            return destination, 1, title
        priority = 2 if link.get("IAccessible2::attribute_explicit-name") == "true" else 3
        return destination, priority, title
    if kind == "profile" and site == "Vinted":
        for field in reversed(fields):
            if spotlight := VINTED_SPOTLIGHT.match(field.get("name") or ""):
                return destination, 2, spotlight[1]
    title = _first_title(link.get("name") or text, site, kind)
    return (destination, 1, title) if title else None


def _include_profile_headings(url, site):
    # Offer feeds can contain links to recommended sellers. Reserve profile
    # headings for people views and preserve the seller on an OLX offer page.
    if site == "OLX":
        parts = site_url(url, OLX_HOSTS)
        return bool(parts and (OLX_WATCHLIST_PATH.match(parts.path) or is_offer_link(url, site)))
    return VINTED_PROFILE_VIEW_PATH.match(urlsplit(url).path) is not None


def _repeated_olx_seller_heading_ids(headings):
    seen = set()
    repeated = set()
    for heading in headings:
        try:
            fields, _, _ = _link_content(heading.textInfo.getTextWithFields())
            profiles = set()
            for field in fields:
                if field.get("role") == controlTypes.Role.LINK:
                    destination = _heading_destination(field.get("IAccessible::value"), "OLX")
                    if destination and destination[0] == "profile":
                        profiles.add(destination[1])
            if len(profiles) != 1:
                continue
            key = profiles.pop(), " ".join(heading.label.split()).casefold()
        except (CallCancelled, COMError, LookupError, OSError):
            continue
        if key in seen:
            repeated.add(heading.vbufFieldIdentifier)
        seen.add(key)
    return repeated


def _entry_headings(document, site, url, occupied, options):
    current = _heading_destination(url, site)
    include_profiles = site != "Pepper" and "profiles" in options and _include_profile_headings(url, site)
    if site == "Pepper":
        paths = PEPPER_POST_SECTIONS
    else:
        paths = ("oferta", "uzytkownik") if site == "OLX" else ("items", "member")
        if not include_profiles:
            paths = paths[:1]
    links = document._iterNodesByAttribs({
        "IAccessible::value": [VBufStorage_findMatch_word(path) for path in paths],
    }, nodeType="shopHeadingLink")
    selected = {}
    for link in links:
        if link.vbufFieldIdentifier in occupied:
            continue
        try:
            candidate = _link_heading(link, site, current, options)
        except (CallCancelled, COMError, LookupError, OSError):
            continue
        if candidate:
            destination, priority, title = candidate
            if destination[0] == "profile" and not include_profiles:
                continue
            if destination not in selected or priority > selected[destination][0]:
                selected[destination] = (priority, title, link)
    return [
        _OfferHeading(document, link.textInfo, link.vbufFieldIdentifier, title)
        for _, title, link in selected.values() if title
    ]


def _pepper_post_heading(item, destination, link, fields, plain_parts, current, options):
    classes = _field_classes(link)
    recommended = current is not None or "thread-title" not in classes or any(
        field.get("landmark") == "complementary"
        or field.get("IAccessible2::attribute_tag") == "aside"
        or field.get("IAccessible2::attribute_id") == PEPPER_RELATED_WIDGET
        for field in fields
    )
    if ("recommended" if recommended else "posts") not in options:
        return None
    if "thread-title" in classes:
        priority = 3
        # This is the site's title link. A real title can start with a slash.
        title = " ".join("".join(plain_parts).split()).strip(" \u200b\ufffc")
    elif "discussion-card" in classes:
        priority = 2
        title = next((name for run in plain_parts if (name := _first_title(run, "Pepper", "offer"))), None)
    elif "carousel-list-item-height" in classes or (
        "linkPlain" in classes and any("card--type-horizontal" in _field_classes(field) for field in fields)
    ):
        priority = 1
        title_field = next((field for field in fields if PEPPER_CARD_CLAMP.intersection(_field_classes(field))), None)
        title = _first_title(_field_text_info(item.document, item, title_field).text, "Pepper", "offer") if title_field else None
        if not title:
            # Chrome can flatten the title span. The carousel puts a vote
            # score or a discount before the title, then prices after it.
            title = next((name for run in plain_parts
                          if (name := _first_title(run, "Pepper", "offer"))
                          and not re.fullmatch(r"[+−\-0-9\s.,°%]+", name)), None)
    else:
        return None
    return (destination, priority, title) if title else None


def _pepper_comment_ids(fields):
    return [match for field in fields
            if (match := PEPPER_COMMENT_ID.fullmatch(field.get("IAccessible2::attribute_id") or ""))]


def _pepper_parent_at(info):
    fields, _, _ = _link_content(info.getTextWithFields())
    return next((match[2] for match in reversed(_pepper_comment_ids(fields)) if match[1] == "comment"), None)


def _pepper_related_heading(document, cards, label):
    for card in sorted(cards):
        fields, _, _ = _link_content(card.textInfo.getTextWithFields())
        group = next(
            (field for field in fields
             if field.get("IAccessible2::attribute_id") == PEPPER_RELATED_WIDGET
             or "card--type-horizontal" in _field_classes(field)),
            None,
        )
        if group is not None:
            info = _field_text_info(document, card, group)
            info.collapse()
            if info.compareEndPoints(card.textInfo, "startToStart") == 0:
                # Leave the first card reachable with the next H.
                info.move(textInfos.UNIT_CHARACTER, -1)
            return _OfferHeading(document, info, _field_identifier(group), label, PEPPER_RELATED_LEVEL)
    return None


def _pepper_sections(document, post, native, cards, comments):
    sections = []
    hidden_native = set()
    has_comments = False
    has_related = False
    for item in native:
        title = " ".join(item.label.split())
        related = PEPPER_RELATED_TITLES.get(title.casefold())
        is_comments = PEPPER_COMMENTS_TITLE.fullmatch(title)
        if not (is_comments or related):
            continue
        fields, _, _ = _link_content(item.textInfo.getTextWithFields())
        if _pepper_comment_ids(fields) or any(
            field.get("landmark") in NAVIGATION_LANDMARKS or PEPPER_COMMENT_BODY in _field_classes(field)
            for field in fields
        ):
            continue
        if is_comments:
            has_comments = True
            level = PEPPER_COMMENTS_LEVEL
            label = title
        else:
            has_related = True
            level = PEPPER_RELATED_LEVEL
            label = related
        identifier = item.vbufFieldIdentifier
        attrs = item.textInfo._getControlFieldAttribs(*identifier)
        if label != title or str(attrs.get("level")) != str(level):
            hidden_native.add(identifier)
            sections.append(_OfferHeading(document, item.textInfo, identifier, label, level))

    if not has_related:
        label = "Podobne dyskusje" if post[0] == "dyskusji" else "Podobne oferty"
        if related_heading := _pepper_related_heading(document, cards, label):
            sections.append(related_heading)
    if not has_comments:
        anchor = next(document._iterNodesByAttribs({
            "IAccessible2::attribute_id": list(PEPPER_COMMENTS_IDS),
        }, nodeType="pepperCommentsSection"), None)
        if anchor is not None:
            info = anchor.textInfo.copy()
            info.collapse()
            if comments and info.compareEndPoints(comments[0].textInfo, "startToStart") == 0:
                info.move(textInfos.UNIT_CHARACTER, -1)
            sections.append(_OfferHeading(
                document, info, anchor.vbufFieldIdentifier, "Komentarze", PEPPER_COMMENTS_LEVEL,
            ))
    return tuple(sorted(sections)), hidden_native


def _short_excerpt(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + "…"


def _pepper_comment_headings(document, excerpts):
    items = document._iterNodesByAttribs({
        "IAccessible2::attribute_class": [VBufStorage_findMatch_word("comment")],
        "IAccessible2::attribute_tag": ["article"],
    }, nodeType="pepperComment")
    seen = set()
    parents = {}
    for item in items:
        try:
            fields, _, _ = _link_content(item.textInfo.getTextWithFields())
            article_id = tuple(map(str, item.vbufFieldIdentifier))
            article = next(index for index, field in enumerate(fields)
                           if (field.get("controlIdentifier_docHandle"), field.get("controlIdentifier_ID"))
                           == article_id)
            identities = _pepper_comment_ids(fields[:article])
            if not identities or identities[-1][2] in seen:
                continue
            identity = identities[-1]
            parent_id = next((match[2] for match in reversed(identities[:-1]) if match[1] == "comment"), None)
            header = []
            body = None
            for field in fields[article:]:
                if {PEPPER_COMMENT_BODY, "comment-body"}.intersection(_field_classes(field)):
                    body = field
                    break
                header.append(field)
            author = next((field for field in header if field.get("role") in {controlTypes.Role.BUTTON, controlTypes.Role.LINK}
                           and PEPPER_COMMENT_AUTHOR in _field_classes(field)), None)
            if body is None and author is not None:
                # Chrome can expose the paragraphs without their enclosing body.
                body = next((field for field in header[header.index(author) + 1:]
                             if field.get("IAccessible2::attribute_tag") in {"p", "blockquote", "ul", "ol"}), None)
                if body is not None:
                    header = header[:header.index(body)]
            author_info = _field_text_info(document, item, author) if author else None
            name = " ".join(author_info.text.split()) if author_info else ""
            body_info = _field_text_info(document, item, body) if body else None
            preview = " ".join(body_info.text.split()).strip(" \u200b\ufffc") if body_info and excerpts else ""
            # Move to the same part of the comment that quick navigation announces.
            if name:
                identifier = _field_identifier(author)
                info = author_info
            elif preview:
                identifier = _field_identifier(body)
                info = body_info
            else:
                identifier = item.vbufFieldIdentifier
                info = item.textInfo
            label = name
            is_reply = identity[1] == "reply"
            if not is_reply:
                snippet = f"„{_short_excerpt(preview, 38)}”" if preview else ""
                parents[identity[2]] = " ".join(filter(None, (name, snippet)))
            else:
                context = f"odpowiedź do {parent}" if (parent := parents.get(parent_id)) else "odpowiedź"
                label = f"{name}, {context}" if name else context[0].upper() + context[1:]
            if preview:
                label = ". ".join(filter(None, (label, _short_excerpt(preview, 100))))
        except (CallCancelled, COMError, LookupError, OSError, StopIteration, ValueError):
            continue
        seen.add(identity[2])
        native_heading = any(field.get("role") == controlTypes.Role.HEADING for field in header)
        yield _PepperCommentHeading(
            document, info, identifier, label, identity[2], parent_id, is_reply, native_heading,
            body_info=body_info if name else None,
        )


def _description_field(item):
    stack = []
    wrapper_id = str(item.vbufFieldIdentifier[1])
    in_sidebar = False
    seen_title = False
    seen_details = False
    for part in item.textInfo.getTextWithFields():
        if not isinstance(part, textInfos.FieldCommand):
            continue
        if part.command == "controlEnd":
            if stack:
                stack.pop()
            continue
        if part.command != "controlStart":
            continue
        field = part.field
        tag = field.get("IAccessible2::attribute_tag")
        classes = (field.get("IAccessible2::attribute_class") or "").split()
        in_sidebar = in_sidebar or field.get("IAccessible2::attribute_id") == "sidebar"
        if in_sidebar and tag == "h1":
            seen_title = True
        elif seen_title and field.get("role") == controlTypes.Role.HEADING:
            break
        if seen_title:
            if "details-list__item-value" in classes:
                seen_details = True
            # Firefox retains the formatted span. Chrome exposes only the
            # anonymous div following the specification rows.
            if "web_ui__Text__format" in classes or (
                seen_details and stack and stack[-1] == wrapper_id and tag == "div" and not classes
            ):
                return int(field["controlIdentifier_docHandle"]), int(field["controlIdentifier_ID"])
        stack.append(field.get("controlIdentifier_ID"))
    return None


def _description_item(document):
    candidates = document._iterNodesByAttribs({
        "IAccessible2::attribute_class": [VBufStorage_findMatch_word(DESCRIPTION_CLASS)],
        "IAccessible2::attribute_tag": ["div"],
    }, nodeType="vintedDescription")
    for item in candidates:
        try:
            identifier = _description_field(item)
            if identifier is None:
                continue
            offsets = item.textInfo._getOffsetsFromFieldIdentifier(*identifier)
            text_info = document.makeTextInfo(Offsets(*offsets))
            description = text_info.text.strip()
            if description:
                return _OfferHeading(
                    document, text_info, identifier, "Opis oferty", DESCRIPTION_LEVEL, description,
                )
        except (CallCancelled, COMError, LookupError, OSError):
            continue
    return None


def vinted_description(document):
    item = _description_item(document)
    return item.description if item else None


def _vinted_sections(document, options):
    result = {}
    main = next(document._iterNodesByAttribs({
        "IAccessible2::attribute_class": [VBufStorage_findMatch_word("item-information")],
        "IAccessible2::attribute_tag": ["main"],
    }, nodeType="vintedOffer"), None)
    if main is not None:
        stack = []
        seen_title = False
        seen_details = False
        for part in main.textInfo.getTextWithFields():
            if not isinstance(part, textInfos.FieldCommand):
                continue
            if part.command == "controlEnd":
                if stack:
                    stack.pop()
                continue
            if part.command != "controlStart":
                continue
            field = part.field
            classes = (field.get("IAccessible2::attribute_class") or "").split()
            tag = field.get("IAccessible2::attribute_tag")
            role = field.get("role")
            sidebar = field.get("IAccessible2::attribute_id") == "sidebar" or (stack and stack[-1])
            stack.append(bool(sidebar))
            label = None
            info = None
            if sidebar:
                if tag == "h1":
                    seen_title = True
                if "details-list__item-value" in classes:
                    seen_details = True
                    label = "Parametry przedmiotu"
                if (seen_title and not seen_details and tag == "p"
                        and "web_ui__Text__subtitle" in classes and "Cena" not in result):
                    label = "Cena"
                    info = _field_text_info(document, main, field)
                    if not re.fullmatch(r"[0-9\s]+(?:[.,][0-9]{2})?\s*zł", info.text.strip()):
                        label = None
                if role in {controlTypes.Role.BUTTON, controlTypes.Role.LINK} and "Zakup i kontakt" not in result:
                    info = _field_text_info(document, main, field)
                    if info.text.strip() in VINTED_ACTIONS:
                        label = "Zakup i kontakt"
                if role == controlTypes.Role.LINK and VINTED_MEMBER.match(field.get("IAccessible::value") or ""):
                    label = "Sprzedający"
            elif any(name.endswith("_item-thumbnail") for name in classes):
                label = "Zdjęcia"
            if label and label not in result and VINTED_SECTION_OPTIONS[label] in options:
                identifier = _field_identifier(field)
                info = info if info is not None else _field_text_info(document, main, field)
                result[label] = _OfferHeading(document, info, identifier, label, DESCRIPTION_LEVEL)
    if "description" in options and (description := _description_item(document)):
        result[description.label] = description
    return tuple(sorted(result.values()))


def _field_identifier(field):
    return int(field["controlIdentifier_docHandle"]), int(field["controlIdentifier_ID"])


def _field_text_info(document, owner, field):
    offsets = owner.textInfo._getOffsetsFromFieldIdentifier(*_field_identifier(field))
    return document.makeTextInfo(Offsets(*offsets))


@cache
def _buffer_class(base):
    class OfferTextInfo(base.TextInfo):
        def getControlFieldSpeech(
            self, attrs, ancestorAttrs, fieldType, formatConfig=None, extraDetail=False, reason=None,
        ):
            native = super().getControlFieldSpeech(attrs, ancestorAttrs, fieldType, formatConfig, extraDetail, reason)
            if reason not in {controlTypes.OutputReason.CARET, controlTypes.OutputReason.SAYALL}:
                return native
            is_pepper_comment = (
                {"comment", PEPPER_COMMENT_AUTHOR, PEPPER_COMMENT_BODY}.intersection(_field_classes(attrs))
                and site_url(self.obj.documentURL, PEPPER_HOSTS)
            )
            if not is_pepper_comment:
                if attrs.get("role") != controlTypes.Role.LINK:
                    return native
                url = attrs.get("IAccessible::value")
                if not any(_heading_destination(url, site) for site in ("OLX", "Vinted", "Pepper")):
                    return native
            data = self.obj._shopping_headings()
            identifier = attrs.get("controlIdentifier_docHandle"), attrs.get("controlIdentifier_ID")
            if data is None or identifier not in data.entry_ids:
                return native
            # The heading belongs to its anchor. Keep the original control available.
            field = textInfos.ControlField(
                role=controlTypes.Role.HEADING,
                level=LEVEL,
                _startOfNode=attrs.get("_startOfNode", False),
                _endOfNode=attrs.get("_endOfNode", False),
            )
            heading = super().getControlFieldSpeech(field, ancestorAttrs, fieldType, formatConfig, extraDetail, reason)
            return heading + native

    class OfferBuffer(base):
        TextInfo = OfferTextInfo

        def _pepper_comment_line_target(self, direction):
            caret = self.selection
            if not caret.isCollapsed:
                return None
            headings = self._shopping_headings()
            if headings is None:
                return None
            offset = caret._startOffset
            for entry in headings.entries:
                if not isinstance(entry, _PepperCommentHeading) or entry.body_info is None:
                    continue
                author, body = entry.textInfo, entry.body_info
                if author._endOffset > body._startOffset or body.isCollapsed:
                    continue
                if direction > 0 and author._startOffset <= offset < author._endOffset:
                    return Offsets(body._startOffset, body._startOffset)
                if direction < 0 and body._startOffset <= offset < body._endOffset:
                    first_line = body.copy()
                    first_line.collapse()
                    first_line.expand(textInfos.UNIT_LINE)
                    if offset < first_line._endOffset:
                        return Offsets(author._startOffset, author._startOffset)
            return None

        def _caretMovementScriptHelper(self, gesture, unit, direction=None, *args, **kwargs):
            if unit == textInfos.UNIT_LINE and direction in (-1, 1) and not args and not kwargs and self.isReady:
                try:
                    target = self._pepper_comment_line_target(direction) if pepper_post(self.documentURL) else None
                except (CallCancelled, COMError, LookupError, OSError):
                    target = None
                if target is not None:
                    # The site can put the date and badges on separate buffer lines.
                    return super()._caretMovementScriptHelper(gesture, unit, posConstant=target)
            return super()._caretMovementScriptHelper(gesture, unit, direction, *args, **kwargs)

        def _set_selection(self, info, reason=controlTypes.OutputReason.CARET):
            if (getattr(self, "_pepper_reply_request", None) is not None
                    and reason in {controlTypes.OutputReason.CARET, controlTypes.OutputReason.QUICKNAV}):
                self._pepper_reply_request = None
            return super()._set_selection(info, reason=reason)

        def _activatePosition(self, obj=None, info=None):
            navigation = getattr(self.rootNVDAObject, "_shopping_navigation", None)
            if self.isReady:
                try:
                    position = info if info is not None else self.makeTextInfo(obj) if obj else self.selection
                    if _heading_destination(self.documentURL, "Pepper"):
                        self._remember_pepper_replies(position)
                    if navigation is not None:
                        navigation.remember_activation(self, position)
                except (CallCancelled, COMError, LookupError, OSError):
                    pass
            return super()._activatePosition(obj=obj, info=info)

        def _remember_pepper_replies(self, position):
            self._pepper_reply_request = None
            button = next(self._iterNodesByType("button", "up", position), None)
            if not button or not PEPPER_MORE_REPLIES.fullmatch(button.label.strip()):
                return
            parent_id = _pepper_parent_at(button.textInfo)
            cache = self._shopping_headings()
            if not parent_id or cache is None:
                return
            previous = {item.comment_id for item in cache.pepper_comments if item.parent_id == parent_id}
            request = self.documentURL, parent_id, previous, monotonic() + 5
            self._pepper_reply_request = request
            core.callLater(150, self._focus_pepper_reply, request)

        def _focus_pepper_reply(self, request):
            if self._pepper_reply_request is not request:
                return
            self._pepper_reply_request = None
            url, parent_id, previous, deadline = request
            try:
                if (monotonic() >= deadline or not self.isReady or not self.isAlive or self.passThrough
                        or self.documentURL != url or getattr(api.getFocusObject(), "treeInterceptor", None) is not self):
                    return
                cache = self._shopping_headings()
                reply = next((item for item in cache.pepper_comments
                              if item.parent_id == parent_id and item.comment_id not in previous), None) if cache else None
                if reply is None:
                    self._pepper_reply_request = request
                    core.callLater(150, self._focus_pepper_reply, request)
                    return
                parent = next(self._iterNodesByAttribs({
                    "IAccessible2::attribute_id": [f"comment-{parent_id}"],
                }, nodeType="pepperReplyParent"), None)
                caret = self.selection
                # When the button disappears, NVDA can land at the end of the
                # parent, which is also the start of the next comment.
                if caret._startOffset and (parent is None
                        or caret.compareEndPoints(parent.textInfo, "startToStart") < 0
                        or caret.compareEndPoints(parent.textInfo, "startToEnd") > 0):
                    return
                speech.cancelSpeech()
                if tuple(map(str, reply.vbufFieldIdentifier)) in cache.entry_ids:
                    reply.moveTo()
                    reply.report()
                else:
                    info = (reply.body_info if reply.body_info is not None else reply.textInfo).copy()
                    info.collapse()
                    self._set_selection(info, reason=controlTypes.OutputReason.QUICKNAV)
                    ui.message(reply.label)
            except (CallCancelled, COMError, LookupError, OSError):
                return

        def event_treeInterceptor_gainFocus(self):
            super().event_treeInterceptor_gainFocus()
            navigation = getattr(self.rootNVDAObject, "_shopping_navigation", None)
            if navigation is not None:
                navigation.schedule(self)

        def _handleUpdate(self):
            self._shopping_heading_cache = None
            super()._handleUpdate()
            navigation = getattr(self.rootNVDAObject, "_shopping_navigation", None)
            if navigation is not None:
                navigation.schedule(self)

        def _shopping_headings(self, *, level=None):
            if not self.isReady:
                return None
            try:
                url = self.documentURL
                site = _heading_site(url)
                if site is None:
                    return None
                vinted_offer = site == "Vinted" and is_offer_link(url, site)
                options = enabled_portal_options("Pepper.pl" if site == "Pepper" else site)
                post = pepper_post(url) if site == "Pepper" else None
                pepper_sections = post is not None and "sections" in options
                if level not in (None, LEVEL) and not (vinted_offer and level == DESCRIPTION_LEVEL or pepper_sections):
                    return None
                # Newly loaded cards can be visible in the buffer before its update callback.
                cache_key = url, self.makeTextInfo(textInfos.POSITION_ALL)._endOffset, options
                cached = getattr(self, "_shopping_heading_cache", None)
                if cached and cached.key == cache_key:
                    return cached
                try:
                    sections = _vinted_sections(self, options) if vinted_offer else ()
                except (CallCancelled, COMError, LookupError, OSError):
                    sections = ()
                occupied = {section.vbufFieldIdentifier for section in sections}
                entry_options = options | {"recommended"} if pepper_sections else options
                entries = _entry_headings(self, site, url, occupied, entry_options)
                hidden_native = set()
                pepper_comments = ()
                if post is not None:
                    pepper_comments = tuple(_pepper_comment_headings(self, excerpts="excerpts" in options))
                    if pepper_sections:
                        try:
                            sections, hidden_native = _pepper_sections(
                                self, post, super()._iterNodesByType("heading"), entries, pepper_comments,
                            )
                        except (CallCancelled, COMError, LookupError, OSError):
                            pass
                        if "recommended" not in options:
                            entries.clear()
                    entries.extend(item for item in pepper_comments
                                   if item.label and not item.native_heading
                                   and ("replies" if item.is_reply else "comments") in options)
                entry_ids = {tuple(map(str, entry.vbufFieldIdentifier)) for entry in entries}
                if site == "OLX" and is_offer_link(url, site):
                    # OLX can render two copies of the same native seller heading.
                    hidden_native = _repeated_olx_seller_heading_ids(super()._iterNodesByType(f"heading{LEVEL}"))
                self._shopping_heading_cache = _HeadingCache(
                    cache_key, sections, tuple(sorted(entries)), entry_ids, hidden_native, pepper_comments,
                )
                return self._shopping_heading_cache
            except (CallCancelled, COMError, LookupError, OSError):
                return None

        def _iterNodesByType(self, itemType, direction="next", pos=None):
            native = super()._iterNodesByType(itemType, direction, pos)
            level = HEADING_LEVELS.get(itemType)
            if (itemType != "heading" and level is None) or direction not in {"next", "previous"}:
                return native
            cached = self._shopping_headings(level=level)
            if cached is None:
                return native
            if cached.hidden_native:
                native = (heading for heading in native if heading.vbufFieldIdentifier not in cached.hidden_native)
            step = 1 if direction == "next" else -1
            items = [
                (heading for heading in group[::step]
                 if (level is None or heading.level == level)
                 and (pos is None or heading.textInfo.compareEndPoints(pos, "startToStart") * step > 0))
                for group in (cached.sections, cached.entries)
            ]
            return browseMode.mergeQuickNavItemIterators((native, *items), direction)

    return OfferBuffer


class ShopDocument(NVDAObject):
    """Use NVDA's own heading commands and Elements List on shopping pages."""

    def _get_treeInterceptorClass(self):
        base = super().treeInterceptorClass
        if not isinstance(base, type) or not issubclass(base, VirtualBuffer):
            return base
        return _buffer_class(base)
