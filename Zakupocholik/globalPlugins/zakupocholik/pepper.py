from functools import cache
from pathlib import Path
import unicodedata

from gui import guiHelper
import wx


def _search_key(value):
    value = unicodedata.normalize("NFKD", value.casefold().replace("ł", "l"))
    return "".join(character for character in value if not unicodedata.combining(character))


@cache
def _categories():
    source = Path(__file__).with_name("pepper_categories.txt")
    entries = []
    for line in source.read_text(encoding="utf-8").splitlines():
        path, label, *aliases = line.split("\t")
        entries.append((label, "https://www.pepper.pl" + path, _search_key(" ".join((label, *aliases)))))
    return tuple(entries)


class PepperCategoriesDialog(wx.Dialog):
    def __init__(self, parent):
        entries = _categories()
        super().__init__(parent, title="Kategorie Pepper.pl")
        self.entries = entries
        self.result_url = None
        helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
        self.search = helper.addLabeledControl("Szukaj kategorii", wx.TextCtrl)
        self.categories = helper.addLabeledControl("Kategorie", wx.ListBox, size=self.FromDIP((490, 250)))
        self.count = wx.StaticText(self)
        helper.addItem(self.count)
        self.open_button = wx.Button(self, wx.ID_OK, label="&Otwórz kategorię")
        helper.addItem(self.open_button)
        helper.addDialogDismissButtons(wx.Button(self, wx.ID_CANCEL, label="Anuluj"))
        self.search.Bind(wx.EVT_TEXT, self._filter)
        self.categories.Bind(wx.EVT_LISTBOX_DCLICK, self._open)
        self.open_button.Bind(wx.EVT_BUTTON, self._open)
        self.open_button.SetDefault()
        self.SetSizerAndFit(helper.sizer)
        self._filter()
        self.CentreOnParent()
        self.search.SetFocus()

    def _filter(self, event=None):
        words = _search_key(self.search.GetValue()).split()
        self.filtered = [entry for entry in self.entries if all(word in entry[2] for word in words)]
        self.categories.Set([entry[0] for entry in self.filtered])
        self.count.SetLabel(f"Liczba kategorii: {len(self.filtered)}")
        self.open_button.Enable(bool(self.filtered))
        if self.filtered:
            self.categories.SetSelection(0)

    def _open(self, event):
        selected = self.categories.GetSelection()
        if selected != wx.NOT_FOUND:
            self.result_url = self.filtered[selected][1]
            self.EndModal(wx.ID_OK)
