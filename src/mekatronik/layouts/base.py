"""What the layout backends share: the error, the order in which the forms of a character are tried, and
the table text -> keys built from a backend's character()."""
FORMS = ((False, False), (True, False), (False, True), (True, True))  # (shift, altgr)


class LayoutError(Exception):
    pass


def is_keypad(code):
    return code == 55 or 71 <= code <= 83 or code in (96, 98, 117, 121)


class Layout:
    """A layout limited to the given Linux key codes (the keys the keyboard has). A backend gives
    character(code, shift, altgr) -> the character the key makes ('' if none; Enter '\\n', Tab '\\t')
    and calls _build(codes) once it can answer it."""

    name = ""
    MODIFIERS = (42, 100)      # left Shift, right Alt: the keys of the forms, never typed as characters

    def _build(self, codes):
        """A character is typed with the first form found, in this order: alone, Shift, AltGr, AltGr +
        Shift; keys of the main block before the keypad."""
        codes = {c for c in codes if c not in self.MODIFIERS}
        self._table = {}
        for keypad in (False, True):
            for shift, altgr in FORMS:
                for code in sorted(c for c in codes if is_keypad(c) == keypad):
                    char = self.character(code, shift, altgr)
                    if char and char not in self._table:
                        self._table[char] = (code, shift, altgr)

    def character(self, code, shift=False, altgr=False):
        raise NotImplementedError

    def strokes(self, text):
        """Text -> ([(code, shift, altgr), ...], characters that cannot be typed, each once)."""
        out, missing = [], ""
        for char in text.replace("\r\n", "\n"):
            stroke = self._table.get(char)
            if stroke:
                out.append(stroke)
            elif char not in missing:
                missing += char
        return out, missing


def printable(c):
    """A code point the layout gives -> the character a macro can type ('' for none or a control
    character; carriage return is Enter: '\\n')."""
    if c == 0x0D:
        return "\n"
    if c == 0x09:
        return "\t"
    return "" if c < 0x20 or c == 0x7F else chr(c)
