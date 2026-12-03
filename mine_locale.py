"""Locale discovery, safe interpolation, and terminal display width."""

import json
import re
import unicodedata
from pathlib import Path
from string import Formatter
from tempfile import NamedTemporaryFile

from mine_english import ENGLISH

LOCALES = Path(__file__).with_name('locales')
SETTINGS = Path(__file__).with_name('ascii_mine_language.json')
FORMATTER = Formatter()
LOCALE_CODE = re.compile(r'[a-zA-Z][a-zA-Z0-9_-]{0,31}')
MAX_LOCALE_BYTES = 128 * 1024


def clean_text(value):
    return ''.join(ch for ch in str(value)
                   if unicodedata.category(ch)[0] != 'C' and ch not in '\u2028\u2029')


def cell_width(char):
    if unicodedata.category(char).startswith('M'):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ('F', 'W') else 1


def display_width(value):
    return sum(map(cell_width, value))


def clip(value, width):
    used = 0
    for index, char in enumerate(value):
        used += cell_width(char)
        if used > width:
            return value[:index]
    return value


def _valid_string(value):
    return (isinstance(value, str) and 0 < len(value) <= 1024
            and bool(value.strip()) and clean_text(value) == value)


def _valid_template(value, original):
    if not _valid_string(value):
        return False
    expected = {name: spec for _, name, spec, _ in FORMATTER.parse(original)
                if name is not None}
    fields = [(name, spec, conversion) for _, name, spec, conversion in FORMATTER.parse(value)
              if name is not None]
    return ({name for name, _, _ in fields} == expected.keys()
            and all(conversion is None and spec in ('', expected[name])
                    for name, spec, conversion in fields))


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate locale key')
        result[key] = value
    return result


def _read_locale(path):
    with path.open('rb') as file:
        raw = file.read(MAX_LOCALE_BYTES + 1)
    if len(raw) > MAX_LOCALE_BYTES:
        raise ValueError('Locale file is too large')
    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_keys)
    if not isinstance(data, dict) or not _valid_string(data.get('name')):
        raise ValueError('Invalid locale name')
    messages = data.get('messages')
    if not isinstance(messages, dict) or not messages:
        raise ValueError('Missing locale messages')
    if not all(key in ENGLISH and _valid_template(value, ENGLISH[key])
               for key, value in messages.items()):
        raise ValueError('Invalid locale message')
    return data['name'], messages


class Text:
    """A message and its arguments, resolved using the current language."""

    def __init__(self, key, **values):
        self.key = key
        self.values = values

    def render(self, language):
        return language.translate(self.key, **self.values)


class Language:
    def __init__(self, directory=None, settings=None):
        self.catalogs = {'en': ('English', ENGLISH)}
        self.settings = settings
        if directory is not None:
            for path in sorted(directory.glob('*.json')):
                if path.suffix != '.json' or not LOCALE_CODE.fullmatch(path.stem):
                    continue
                try:
                    name, messages = _read_locale(path)
                except (OSError, ValueError, RecursionError):
                    continue
                self.catalogs[path.stem] = name, messages
        self.code = 'en'
        if self.settings is not None:
            try:
                with self.settings.open(encoding='utf-8') as file:
                    code = json.loads(file.read(256))
                if isinstance(code, str) and code in self.catalogs:
                    self.code = code
            except (OSError, ValueError, RecursionError):
                pass

    def select(self, code):
        self.code = code if code in self.catalogs else 'en'
        if self.settings is not None:
            temp_path = None
            try:
                with NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.settings.parent,
                                        delete=False) as file:
                    temp_path = Path(file.name)
                    json.dump(self.code, file)
                temp_path.replace(self.settings)
            except OSError:
                pass
            finally:
                if temp_path is not None:
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass

    def translate(self, key, **values):
        english = self.catalogs['en'][1].get(key, ENGLISH.get(key, key))
        template = self.catalogs[self.code][1].get(key, english)
        args = {name: value.render(self) if isinstance(value, Text)
                else value if isinstance(value, (int, float)) else clean_text(value)
                for name, value in values.items()}
        return template.format(**args)


class LanguageMenu:
    def __init__(self, language):
        self.language = language
        self.codes = tuple(language.catalogs)
        self.index = self.codes.index(language.code)

    def handle(self, key):
        if key in ('U', 'D'):
            step = -1 if key == 'U' else 1
            self.index = (self.index + step) % len(self.codes)
        elif key in (' ', '\r', '\n'):
            self.language.select(self.codes[self.index])
            return True
        return key in ('l', 'q')

    def render(self):
        tr = self.language.translate
        code = self.codes[self.index]
        name = self.language.catalogs[code][0]
        return '\n'.join((tr('language_title'), '',
                          f'> {name} [{code}] ({self.index + 1}/{len(self.codes)})',
                          '', tr('language_keys')))
