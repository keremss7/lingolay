"""
Keep names untranslated ("Dutch" must not become "Holandês").

NLLB has no glossary, so each name is swapped for a short code (X1, X2, …) before translating and
put back afterwards. The models carry such codes through like a name, including case endings
(Turkish "X1'e"), but some languages spell them in their own script, e.g. Arabic "إكس 1".
"""
import re

_X_SPELLINGS = ('X', 'x', 'Х', 'х', 'إكس', 'اكس', 'ایکس', 'اِکس', 'کس', 'एक्स', 'এক্স', 'エックス', '엑스', '艾克斯', '克斯', 'เอ็กซ์')
_CODE = re.compile(r'(?<![A-Za-zА-Яа-я])(?:' + '|'.join(_X_SPELLINGS) + r')[\s\-]?(\d+)')

_CODE_WITHOUT_NUMBER = re.compile(r'(?<!\w)(?:X|Х|إكس|اكس|ایکس|एक्स|এক্স)(?!\w)')


def parse_names(text):
    """'Dutch, Arthur Morgan' → ['Arthur Morgan', 'Dutch'] (longest first, so full names win)."""
    names = {n.strip() for n in re.split(r'[,;\n،、，]', text or '')}
    return sorted((n for n in names if n), key=lambda n: (-len(n), n))


def _name_pattern(names):
    parts = []
    for name in names:
        # Whole words only, except in scripts without spaces between words (Japanese, Chinese, Thai…)
        before = r'(?<!\w)' if ord(name[0]) < 0x0E00 else ''
        after = r'(?!\w)' if ord(name[-1]) < 0x0E00 else ''
        forms = {name, name.upper()}  # speaker labels are often written in capitals
        parts += [before + re.escape(form) + after for form in sorted(forms)]
    return re.compile('|'.join(parts))


def hide_names(text, names):
    """Return (text with codes, {number: name as written})."""
    if not names:
        return text, {}
    taken = {int(n) for n in _CODE.findall(text)}
    numbers, found = {}, {}

    def swap(match):
        name = match.group(0)
        if name not in numbers:
            number = 1
            while number in taken:
                number += 1
            taken.add(number)
            numbers[name] = number
            found[number] = name
        # "-X1" would be taken for a stutter ("W-What") and lose its X
        glued = match.start() > 0 and text[match.start() - 1] == '-'
        return f"{' ' if glued else ''}X{numbers[name]}"

    return _name_pattern(names).sub(swap, text), found


def restore_names(text, found):
    if not found:
        return text
    missing = set(found) - {int(n) for n in _CODE.findall(text)}
    text = _CODE.sub(lambda m: found.get(int(m.group(1)), m.group(0)), text)
    if len(missing) == 1:  # the model dropped the number: "(إكس)"
        text = _CODE_WITHOUT_NUMBER.sub(lambda _: found[missing.pop()], text, count=1)
    return text


def _only_codes(text):
    return not any(c.isalnum() for c in _CODE.sub('', text))


class KeepNamesTranslator:
    """Wraps a translation engine; with no names set every call goes straight to the engine."""

    def __init__(self, engine, get_names):
        self._engine = engine
        self._get_names = get_names

    def __getattr__(self, attr):
        if attr.startswith('__') or attr == '_engine':
            raise AttributeError(attr)
        value = getattr(self._engine, attr)
        # Not every engine has translate_many, and callers check for it
        return self._translate_many if attr == 'translate_many' else value

    def translate(self, text):
        hidden, found = hide_names(text, parse_names(self._get_names()))
        if not found:
            return self._engine.translate(text)
        if _only_codes(hidden):  # "Dutch!" — nothing to translate
            from lingolay.translation.base import TranslationResult
            return TranslationResult(text=text.strip())
        result = self._engine.translate(hidden)
        result.text = restore_names(result.text, found)
        return result

    def _translate_many(self, texts):
        names = parse_names(self._get_names())
        pairs = [hide_names(text, names) for text in texts]
        outputs = self._engine.translate_many([hidden for hidden, _ in pairs])
        return [text if found and _only_codes(hidden) else restore_names(out, found)
                for text, (hidden, found), out in zip(texts, pairs, outputs)]
