from html import escape
from time import monotonic

from comtypes import COMError
import controlTypes
import core
from exceptions import CallCancelled
from textInfos import FieldCommand
import ui
from virtualBuffers import VBufStorage_findMatch_word

from .browser import browser_page
from .headings import vinted_description
from .listings import listing_site, offer_summary, pepper_coupon_summary
from .portal_settings import portal_option
from .sites import (
    LOCAL_HOSTS, OLX_HOSTS, PEPPER_HOSTS, VINTED_HOSTS, aliexpress_listing, is_offer_link, olx_storefront,
    pepper_coupon_listing, pepper_post, site_url,
)


def _text_with_block_breaks(info):
    parts = []
    for part in info.getTextWithFields():
        if isinstance(part, str):
            parts.append(part)
        elif (isinstance(part, FieldCommand) and part.command in {"controlStart", "controlEnd"}
              and part.field.get("isBlock") in {"1", 1}):
            parts.append("\n")
    return "\n".join(line.strip() for line in "".join(parts).splitlines() if line.strip())


def _offer_description(document, site):
    if site == "Vinted":
        return vinted_description(document)
    if site == "Allegro Lokalnie":
        item = next(document._iterNodesByAttribs({
            "IAccessible2::attribute_id": ["offer-description-content"],
        }, nodeType="offerDescription"), None)
        # Chrome can concatenate paragraphs in the raw buffer text.
        return _text_with_block_breaks(item.textInfo) if item else None
    if site == "Pepper.pl":
        post = pepper_post(document.documentURL)
        if post is None:
            return None
        article = next(document._iterNodesByAttribs({
            "IAccessible2::attribute_id": [f"thread_details_{post[1]}"],
        }, nodeType="offerDescription"), None)
        if article:
            body = next(document._iterNodesByAttribs({
                "IAccessible2::attribute_class": [VBufStorage_findMatch_word("userHtml-content")],
            }, nodeType="offerDescription", pos=article.textInfo), None)
            if body and body.textInfo.compareEndPoints(article.textInfo, "endToEnd") <= 0:
                return _text_with_block_breaks(body.textInfo)
        return None

    # The OLX description wrapper's data-testid is absent from IA2. Match
    # the text block immediately following the site's "Opis" heading.
    heading = next(
        (item for item in document._iterNodesByType("heading")
         if item.label.strip().casefold() == "opis"),
        None,
    )
    if heading is None:
        return None
    item = next(document._iterNodesByAttribs({
        "IAccessible2::attribute_tag": ["div"],
        "IAccessible2::attribute_class": [VBufStorage_findMatch_word("leading-body-base")],
    }, nodeType="offerDescription", pos=heading.textInfo), None)
    if item and item.textInfo.compareEndPoints(heading.textInfo, "startToEnd") == 0:
        return item.textInfo.text.strip()
    return None


def _offer_title(document, site):
    if site == "OLX":
        # The offer title can be an H4, alongside unrelated seller headings.
        title = next(document._iterNodesByAttribs({
            "IAccessible2::attribute_tag": ["h4"],
            "IAccessible2::attribute_class": [VBufStorage_findMatch_word("css-1hd136p")],
        }, nodeType="offerTitle"), None)
        if title and title.textInfo.text.strip():
            return title.textInfo.text.strip()
    heading = next(document._iterNodesByType("heading1"), None)
    return (heading.label if heading else None) or "Opis oferty"


def _show_description(document, site, description):
    title = escape(_offer_title(document, site))
    content = "<br>".join(escape(line) for line in description.splitlines())
    ui.browseableMessage(
        f"<h1>{title}</h1><p>{content}</p>",
        {"AliExpress": "Opis produktu AliExpress", "Pepper.pl": "Treść wpisu Pepper.pl"}.get(site, f"Opis oferty {site}"),
        isHtml=True,
        copyButton=True,
        closeButton=True,
    )


def _aliexpress_section(document, element_id):
    return next(document._iterNodesByAttribs({
        "IAccessible2::attribute_id": [element_id],
    }, nodeType="aliexpressSection"), None)


def _aliexpress_description_button(document):
    section = _aliexpress_section(document, "nav-description")
    if section is None:
        return None
    for button in document._iterNodesByType("button", pos=section.textInfo):
        if button.textInfo.compareEndPoints(section.textInfo, "startToEnd") >= 0:
            break
        field = button.textInfo._getControlFieldAttribs(*button.vbufFieldIdentifier)
        classes = (field.get("IAccessible2::attribute_class") or "").split()
        if any(name.startswith("extend--btn--") for name in classes):
            return button
    return None


def _read_aliexpress_offer(page, deadline=None):
    document = page.document
    if deadline is not None:
        document._aliexpress_description_pending = False
        current = browser_page()
        if not page.matches(current) or current.document is not document:
            return
    elif getattr(document, "_aliexpress_description_pending", False):
        return
    if not document or not document.isReady:
        ui.message("Poczekaj, aż AliExpress wczyta produkt, i ponów skrót.")
        return

    try:
        description = _aliexpress_section(document, "product-description")
        if description and (text := _text_with_block_breaks(description.textInfo)):
            _show_description(document, "AliExpress", text)
            return
        if (deadline is None and portal_option("AliExpress", "expandDescription")
                and (button := _aliexpress_description_button(document))):
            if obj := button.obj:
                button.moveTo()
                obj.doAction()
                deadline = monotonic() + 5
                ui.message("Wczytuję opis produktu AliExpress.")
        if deadline is not None and monotonic() < deadline:
            document._aliexpress_description_pending = True
            core.callLater(250, _read_aliexpress_offer, page, deadline)
            return
        if not document.passThrough and (specification := _aliexpress_section(document, "nav-specification")):
            specification.moveTo()
            ui.message("Brak dostępnego tekstu opisu. Kursor ustawiony na specyfikacji produktu.")
            return
    except (CallCancelled, COMError, LookupError, NotImplementedError, OSError):
        pass
    ui.message("Nie udało się odczytać tekstu opisu produktu AliExpress.")


def focus_search(page):
    site = next((name for name, hosts in (
        ("OLX", OLX_HOSTS), ("Vinted", VINTED_HOSTS), ("Allegro Lokalnie", LOCAL_HOSTS),
        ("Pepper.pl", PEPPER_HOSTS),
    ) if page and site_url(page.url, hosts)), None)
    if not site:
        ui.message("Otwórz OLX, Vinted, Allegro Lokalnie lub Pepper.pl.")
        return
    document = page.document
    if not document or not document.isReady:
        ui.message("Przenieś fokus do treści strony i spróbuj ponownie.")
        return
    try:
        for item in document._iterNodesByType("formField"):
            field = item.textInfo._getControlFieldAttribs(*item.vbufFieldIdentifier)
            if field.get("IAccessible2::attribute_tag") != "input" or field.get("role") not in {
                controlTypes.Role.EDITABLETEXT, controlTypes.Role.COMBOBOX,
            }:
                continue
            field_id = field.get("IAccessible2::attribute_id")
            label = (field.get("name") or "").casefold()
            if not (
                (site == "OLX" and field_id == "search")
                or (site == "Vinted" and field_id == "search_text")
                or (site == "Pepper.pl" and (
                    label == "wyszukaj sklep"
                    or "input--search" in (field.get("IAccessible2::attribute_class") or "").split()
                ))
                or (site == "Allegro Lokalnie" and label in {
                    "fraza wyszukiwania", "wpisz czego szukasz", "czego szukasz?",
                })
            ):
                continue
            obj = item.obj
            if obj is None or obj.states.intersection({controlTypes.State.INVISIBLE, controlTypes.State.UNAVAILABLE}):
                continue
            obj.setFocus()
            ui.message(f"Pole wyszukiwania — {site}.")
            return
    except (CallCancelled, COMError, LookupError, NotImplementedError, OSError):
        pass
    ui.message("Nie znaleziono pola wyszukiwania na tej stronie.")


def focus_pepper_filters(page):
    document = page.document
    if not document or not document.isReady:
        ui.message("Poczekaj na wczytanie listy Pepper.pl.")
        return
    try:
        if pepper_coupon_listing(page.url):
            for item in document._iterNodesByType("button"):
                field = item.textInfo._getControlFieldAttribs(*item.vbufFieldIdentifier)
                if (field.get("IAccessible2::attribute_id") or "").startswith("promotion-grid-group-") and item.obj:
                    item.obj.setFocus()
                    ui.message("Kategorie sklepów z kuponami Pepper.pl.")
                    return
            focus_search(page)
            return
        sort = next(document._iterNodesByAttribs({
            "IAccessible2::attribute_tag": ["select"],
            "IAccessible2::attribute_class": [VBufStorage_findMatch_word("select-ctrl")],
        }, nodeType="pepperSort"), None)
        if sort and sort.obj:
            sort.obj.setFocus()
            ui.message("Sortowanie Pepper.pl.")
            return
        view = next(document._iterNodesByAttribs({
            "IAccessible2::attribute_class": [VBufStorage_findMatch_word("subNavMenu-link")],
        }, nodeType="pepperView"), None)
        if view and view.obj:
            view.obj.setFocus()
            ui.message("Zakładki listy Pepper.pl.")
            return
    except (CallCancelled, COMError, LookupError, NotImplementedError, OSError):
        pass
    ui.message("Na tej stronie Pepper.pl nie ma dostępnych opcji sortowania ani zakładek listy.")


def read_offer(page):
    if page and is_offer_link(page.url, "AliExpress"):
        _read_aliexpress_offer(page)
        return
    site = next((name for name in ("OLX", "Vinted", "Allegro Lokalnie", "Pepper.pl")
                 if page and is_offer_link(page.url, name)), None)
    if site:
        document = page.document
        if document and document.isReady:
            try:
                if description := _offer_description(document, site):
                    _show_description(document, site, description)
                    return
            except (CallCancelled, COMError, LookupError, OSError):
                pass
        ui.message("Treść wpisu Pepper.pl jest jeszcze niedostępna." if site == "Pepper.pl"
                   else "Nie znaleziono opisu. Poczekaj, aż strona oferty się załaduje.")
        return
    site = listing_site(page.url) if page else None
    if page and aliexpress_listing(page.url):
        site = "AliExpress"
    elif page and olx_storefront(page.url):
        site = "OLX"
    if not site:
        ui.message("Otwórz listę ofert OLX, Vinted, Allegro Lokalnie, AliExpress lub Pepper.pl.")
        return
    document = page.document
    if document and document.isReady:
        try:
            if site == "Pepper.pl" and pepper_coupon_listing(page.url):
                if summary := pepper_coupon_summary(document):
                    ui.message(summary)
                else:
                    ui.message("Przejdź do nagłówka karty kuponu i spróbuj ponownie.")
                return
            if summary := offer_summary(document, site):
                ui.message(summary)
                return
        except (CallCancelled, COMError, LookupError, OSError):
            pass
    level = 3 if site in {"Allegro Lokalnie", "AliExpress"} else 4
    noun = "wpisu" if site == "Pepper.pl" else "oferty"
    ui.message(f"Przejdź klawiszem {level} na tytuł {noun} i spróbuj ponownie.")
