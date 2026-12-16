import config
from gui import guiHelper
import wx

from .sites import ALIEXPRESS_HOSTS, LOCAL_HOSTS, PEPPER_HOSTS, VINTED_HOSTS, olx_page, site_url


SECTION = "zakupocholikPortale"
TITLE = "Ustawienia portali — Zakupocholik"
PRICE_LABEL = "Podawaj cenę w odczycie karty"

# Headings created by the add-on and information it reads from cards.
OPTIONS = {
    "OLX": (
        ("Nagłówki", {
            "posts": "Dodawaj nagłówki tytułów ofert",
            "profiles": "Dodawaj nagłówki nazw profili",
        }),
        ("Odczyt karty", {
            "price": PRICE_LABEL,
            "condition": "Podawaj stan przedmiotu",
            "location": "Podawaj miejscowość",
        }),
    ),
    "Vinted": (
        ("Nagłówki", {
            "posts": "Dodawaj nagłówki tytułów ofert",
            "profiles": "Dodawaj nagłówki nazw profili",
        }),
        ("Nagłówki w otwartej ofercie", {
            "photos": "Zdjęcia",
            "priceSection": "Cena",
            "details": "Parametry przedmiotu",
            "description": "Opis oferty",
            "contact": "Zakup i kontakt",
            "seller": "Sprzedający",
        }),
        ("Odczyt karty", {
            "price": "Podawaj cenę przedmiotu",
            "totalPrice": "Podawaj cenę z opłatą Vinted",
        }),
    ),
    "Allegro Lokalnie": (
        ("Odczyt karty", {
            "offerType": "Podawaj rodzaj ogłoszenia",
            "price": PRICE_LABEL,
            "condition": "Podawaj stan przedmiotu",
            "location": "Podawaj miejscowość",
        }),
    ),
    "AliExpress": (
        ("Odczyt produktu", {
            "price": PRICE_LABEL,
            "expandDescription": "Rozwijaj opis na stronie produktu po NVDA+Alt+O",
        }),
    ),
    "Pepper.pl": (
        ("Nagłówki", {
            "posts": "Dodawaj nagłówki wpisów na głównej liście",
            "sections": "Dodawaj nagłówki sekcji Podobne oferty i Komentarze",
            "recommended": "Dodawaj nagłówki polecanych i powiązanych wpisów",
            "comments": "Dodawaj nagłówki komentarzy",
            "replies": "Dodawaj nagłówki odpowiedzi",
            "excerpts": "Dołączaj fragment wypowiedzi do nagłówka",
        }),
        ("Odczyt karty", {
            "price": "Podawaj cenę okazji w odczycie karty",
        }),
    ),
}

config.conf.spec[SECTION] = {
    site: {name: "boolean(default=True)" for _, options in groups for name in options}
    for site, groups in OPTIONS.items()
}


def portal_option(site, name):
    return config.conf[SECTION][site][name]


def enabled_portal_options(site):
    settings = config.conf[SECTION][site]
    return frozenset(
        name for _, options in OPTIONS[site] for name in options if settings[name]
    )


def _portal_at(url):
    if olx_page(url):
        return "OLX"
    return next((site for site, hosts in (
        ("Vinted", VINTED_HOSTS), ("Allegro Lokalnie", LOCAL_HOSTS),
        ("AliExpress", ALIEXPRESS_HOSTS), ("Pepper.pl", PEPPER_HOSTS),
    ) if site_url(url, hosts)), None)


class PortalSettingsDialog(wx.Dialog):
    def __init__(self, parent, url):
        super().__init__(parent, title=TITLE)
        helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
        self.tabs = helper.addItem(wx.Notebook(self, name="Portal"), proportion=1, flag=wx.EXPAND)
        self.tabs.SetMinSize(self.FromDIP((490, 340)))
        self.controls = {}
        for site, groups in OPTIONS.items():
            panel = wx.ScrolledWindow(self.tabs, style=wx.TAB_TRAVERSAL | wx.VSCROLL)
            panel.SetScrollRate(0, self.FromDIP(12))
            layout = guiHelper.BoxSizerHelper(panel, orientation=wx.VERTICAL)
            controls = self.controls[site] = {}
            for title, options in groups:
                box = wx.StaticBoxSizer(wx.VERTICAL, panel, title)
                for name, label in options.items():
                    checkbox = wx.CheckBox(box.GetStaticBox(), label=label)
                    checkbox.SetValue(portal_option(site, name))
                    box.Add(checkbox, flag=wx.ALL, border=self.FromDIP(4))
                    controls[name] = checkbox
                layout.addItem(box, flag=wx.EXPAND)
            panel.SetSizer(layout.sizer)
            panel.FitInside()
            self.tabs.AddPage(panel, site)
        if site := _portal_at(url):
            self.tabs.SetSelection(tuple(OPTIONS).index(site))
        buttons = self.CreateButtonSizer(wx.OK | wx.CANCEL)
        self.FindWindow(wx.ID_OK).SetLabel("&Zapisz")
        helper.addDialogDismissButtons(buttons)
        self.SetSizerAndFit(helper.sizer)
        self.CentreOnParent()
        self.tabs.SetFocus()

    def save(self):
        settings = config.conf[SECTION]
        for site, controls in self.controls.items():
            for name, checkbox in controls.items():
                value = checkbox.GetValue()
                if value != settings[site][name]:
                    settings[site][name] = value
