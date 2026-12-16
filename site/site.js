"use strict";

const english = {
    skip: "Skip to main content",
    eyebrow: "NVDA add-on",
    lead: "Browse offers on OLX, Vinted, Allegro Lokalnie and AliExpress. Open Pepper.pl categories, deals, coupons and discussions with the keyboard.",
    badgesLabel: "Key information",
    badgeLanguage: "Polish interface",



    information: "About the add-on",
    offers: "OLX and Vinted",
    offerList: "Level 4 headings let you browse listing titles, including search results in OLX seller storefronts. Profile names are headings in people views such as the OLX watchlist and Vinted member search. NVDA can announce heading levels when reading with the arrow keys.",
    vintedSections: "On a Vinted listing, jump to photos, price, item details, description, purchase and contact, and seller information.",
    filters: "Allegro Lokalnie filters",
    filterList: "Choose the listing type, category, price, location and attributes available for the current results.",
    filterSearch: "Type part of an option name to find it in the current filter group. Searching preserves your selections.",
    filterRemove: "Remove an individual active filter or clear all filters.",
    filterFallback: "If the request fails, the add-on can try to read the current tab's source in Chrome and Firefox. You can also load filters from a saved HTML page.",
    shortcuts: "Essential shortcuts",
    portalSettings: "Open Tools → Zakupocholik → Ustawienia portali (Portal settings) to choose headings and card details separately for each site.",
    guideMenu: "For the full Polish guide, choose Tools → Zakupocholik → Instrukcja i skróty in NVDA.",
    shortcutOffers: "Listing titles and profiles on OLX and Vinted. Deals, coupons, discussions, comments and replies on Pepper.pl.",
    shortcutSections: "Title and sections of a Vinted listing.",
    shortcutFilters: "Set filters for the current OLX, Vinted or Allegro Lokalnie results. On Pepper.pl, jump to sorting or list tabs.",
    shortcutFavorites: "Save and open favorite results with their filters, even when the browser is closed. Press F2 to rename the selected favorite or Delete to remove it after confirmation.",
    shortcutResultList: "Browse loaded results, including AliExpress and Pepper.pl. In the Pepper.pl coupon catalogue, press Enter to jump to the selected card.",
    shortcutSearch: "Search field.",
    shortcutRead: "Read a card summary or open the description of a listing, AliExpress product or Pepper.pl post in a window with a Copy button.",
    shortcutAliAccount: "On AliExpress, choose My Orders or Account Settings.",
    shortcutPepperCategories: "Search and open a Pepper.pl category or subcategory.",
    shortcutBack: "Return to the last opened listing title on the same results page.",
    shortcutCount: "Read the result count. On Pepper.pl, count the posts loaded on the current page.",
    install: "Installation",
    installOne: "Download and open the .nvda-addon file.",
    installTwo: "Confirm installation and restart NVDA.",
    installThree: "Find the commands under NVDA → Tools → Zakupocholik.",
    renumber: "Version 1.0 starts the numbering for releases with the updater. To switch from an earlier release, open the downloaded package manually.",
    updates: "Requirements, privacy and secure updates",
    updateSchedule: "Zakupocholik checks after NVDA starts and every 60 minutes by default. Change the interval or check manually from the Zakupocholik submenu.",
    updatePrompt: "The update dialog shows the release notes. Choose Yes to download the package from proszczok.pl over HTTPS, verify its SHA-256 checksum and install it in NVDA. NVDA will then ask whether to restart.",
    feedback: "The report option in the Zakupocholik menu asks for a nickname and a description. When you choose Send, the server forwards your nickname, description and add-on version to the author.",
    support: "The menu also links to the author's website and lets you support the author via PayPal or Revolut.",

};

const toggle = document.getElementById("language-toggle");
const translations = [...document.querySelectorAll("[data-i18n], [data-i18n-aria]")].map(element => {
    const attribute = element.dataset.i18nAria ? "aria-label" : null;
    const key = element.dataset.i18nAria || element.dataset.i18n;
    const polish = attribute ? element.getAttribute(attribute) : element.textContent;
    return { element, attribute, polish, english: english[key] };
});
const note = document.getElementById("release-note");
const initialNotes = { pl: note.textContent, en: "%%NOTES_EN_JS%%" };
let language = "pl";
let release;

function renderRelease() {
    note.textContent = release
        ? (language === "en" ? release.notes_en : release.notes)
        : initialNotes[language];
    if (!release) return;
    document.getElementById("release-version").textContent = release.version;
    document.getElementById("release-checksum").textContent = release.sha256;
    const size = new Intl.NumberFormat(language, { maximumFractionDigits: 1 }).format(release.size / 1024);
    document.getElementById("release-size").textContent = size + " KB";
    document.getElementById("download-link").href = release.url;
}

const pageDescription = document.querySelector('meta[name="description"]');
const polishDescription = pageDescription.content;
const polishTitle = document.title;

function setLanguage(nextLanguage) {
    language = nextLanguage;
    document.documentElement.lang = language;
    pageDescription.content = language === "en"
        ? "Zakupocholik is an NVDA add-on for OLX, Vinted, Allegro Lokalnie, AliExpress, and Pepper.pl categories, coupons and discussions."
        : polishDescription;
    document.title = language === "en" ? "Zakupocholik for NVDA" : polishTitle;
    for (const entry of translations) {
        const value = language === "en" ? entry.english : entry.polish;
        if (entry.attribute) entry.element.setAttribute(entry.attribute, value);
        else entry.element.textContent = value;
    }
    toggle.textContent = language === "pl" ? "EN" : "PL";
    toggle.setAttribute("aria-label", language === "pl" ? "Switch to English" : "Przełącz na język polski");
    renderRelease();
    window.siteLanguagePreference.remember(language);
}

toggle.addEventListener("click", () => setLanguage(language === "pl" ? "en" : "pl"));

setLanguage(window.siteLanguagePreference.initial());

fetch("update.json", { cache: "no-store" })
    .then(response => {
        if (!response.ok) throw new Error("Update metadata unavailable");
        return response.json();
    })
    .then(metadata => {
        if (metadata.schema !== 1 || metadata.addon !== "zakupocholik"
            || !/^[0-9]+(?:\.[0-9]+){1,3}$/.test(metadata.version)
            || metadata.url !== "https://proszczok.pl/zakupocholik/Zakupocholik-" + metadata.version + ".nvda-addon"
            || !/^[0-9a-f]{64}$/.test(metadata.sha256)
            || !Number.isSafeInteger(metadata.size) || metadata.size <= 0
            || typeof metadata.notes !== "string" || typeof metadata.notes_en !== "string") {
            return;
        }
        release = metadata;
        renderRelease();
    })
    .catch(() => {
        // The release information in the HTML remains available offline.
    });
