import io
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import ascii_mine
from ascii_mine import Game, ScoreStore, menu_lines, render, score_screen
from mine_english import ENGLISH
from mine_locale import LOCALES, Language, LanguageMenu, clip, display_width


class LocaleTests(unittest.TestCase):
    def test_standard_catalogs(self):
        language = Language(LOCALES)
        self.assertEqual(tuple(language.catalogs), ('en', 'ja'))
        external = json.loads((LOCALES / 'en.json').read_text(encoding='utf-8'))
        self.assertEqual(external['messages'], ENGLISH)
        self.assertEqual(language.catalogs['ja'][1].keys(), ENGLISH.keys())

    def test_third_language_fallback_invalid_catalogs_and_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            locales = root / 'locales'
            locales.mkdir()
            settings = root / 'preferences.json'
            (locales / 'es.json').write_text(json.dumps({
                'name': 'Español', 'messages': {'sold': '¡Mineral vendido por {amount} G!'}
            }), encoding='utf-8')
            (locales / 'en.json').write_text('{', encoding='utf-8')
            invalid = {
                'fr': ('sold', '{amount.__class__}'),
                'de': ('sold', '{amount:9999999}'),
                'it': ('sold', 'Manca la cifra'),
                'pt': ('ready', '\x1b[2J'),
                'nl': ('ready', 15),
                'ru': ('unknown', 'Unknown key'),
            }
            for code, (key, value) in invalid.items():
                (locales / f'{code}.json').write_text(json.dumps({
                    'name': code, 'messages': {key: value}
                }), encoding='utf-8')
            (locales / 'ko.json').write_bytes(b'\xff')
            language = Language(locales, settings)
            self.assertEqual(tuple(language.catalogs), ('en', 'es'))
            menu = LanguageMenu(language)
            self.assertFalse(menu.handle('D'))
            self.assertIn('Español', menu.render())
            self.assertTrue(menu.handle('l'))
            self.assertEqual(language.code, 'en')
            self.assertTrue(menu.handle('\r'))
            self.assertEqual(Language(locales, settings).code, 'es')
            game = Game(42, language=language)
            self.assertIn('SPACE to start', game.message)
            game.bag['$'] = 1
            game.arrive(1)
            self.assertEqual(game.message, '¡Mineral vendido por 65 G!')
            (locales / 'es.json').unlink()
            self.assertEqual(Language(locales, settings).code, 'en')
            settings.write_text('[]', encoding='utf-8')
            self.assertEqual(Language(locales, settings).code, 'en')

    def test_japanese_giveup_and_score_columns(self):
        language = Language(LOCALES)
        language.select('ja')
        game = Game(42, language=language)
        self.assertIn('L: 言語', render(game, 0, color=False))
        game.start(0)
        game.y, game.depth, game.hp = 10, 12, 80
        game.bag['R'] = 1
        game.action('b', 1)
        self.assertTrue(game.giveup_pending)
        menu = '\n'.join(menu_lines(game))
        self.assertIn('12.0秒', menu)
        self.assertIn('320G', menu)
        game.action('n', 1)
        self.assertIn('取り消し', game.message)
        self.assertEqual(game.bag['R'], 1)
        game.action('b', 2)
        game.action('y', 2)
        self.assertEqual((game.y, game.depth, game.hp, game.deaths, game.cash),
                         (0, 12, 80, 0, 100))
        self.assertEqual((game.cargo, game.bag['H'], game.elapsed(2)), (0, 12, 14))
        self.assertEqual(game.world.remains.get((game.x, 10)), None)
        self.assertIn('12.0秒', game.message)
        game.update_time(288)
        self.assertIn('得点 100G', render(game, 288, color=False))
        with tempfile.TemporaryDirectory() as folder:
            store = ScoreStore(Path(folder) / 'scores.db')
            self.assertIn('完走記録がありません', score_screen(store, game.mode, language))
            self.assertTrue(store.record(game))
            self.assertIn('スコアを保存しました', render(game, 288, color=False))
            lines = score_screen(store, game.mode, language).splitlines()
            self.assertIn('ランキング', lines[0])
            self.assertIn('未売却', lines[2])
            self.assertEqual(display_width(lines[2]), display_width(lines[4]))

    def test_wide_text_and_map(self):
        self.assertEqual(clip('A日本B', 4), 'A日')
        self.assertEqual(display_width('A日本B'), 6)
        self.assertEqual(clip('e\u0301本', 1), 'e\u0301')
        language = Language(LOCALES)
        language.select('ja')
        game = Game(42, language=language)
        plain = render(game, 0, cols=16, rows=15, color=False).splitlines()
        self.assertTrue(all(display_width(line) <= 15 for line in plain))
        colored = render(game, 0, cols=16, rows=15, color=True)
        self.assertIn('\x1b[0m', colored)

    def test_real_main_loop_input_transitions(self):
        keys = ['l', 'D', ' ', 'm', 'n', 'r', ' ', 'l', None, 'l', 'U', '\r', 'p', None, 'q']
        ticks = [0] * 8 + [601] * 7
        stdout = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / 'language.json'
            scores = Path(folder) / 'scores.db'
            with patch.object(ascii_mine, 'SETTINGS', settings), \
                    patch.object(ascii_mine, 'terminal', return_value=nullcontext()), \
                    patch.object(ascii_mine.Keyboard, 'read', side_effect=keys), \
                    patch.object(ascii_mine.time, 'monotonic', side_effect=ticks), \
                    patch.object(ascii_mine.time, 'sleep'), \
                    patch('sys.stdin.isatty', return_value=True), \
                    patch('sys.stdout', stdout), patch.object(stdout, 'isatty', return_value=True), \
                    patch('sys.argv', ['ascii_mine.py', '--no-color', '--score-file', str(scores)]):
                ascii_mine.main()
            self.assertEqual(Language(LOCALES, settings).code, 'en')
            self.assertEqual(len(ScoreStore(scores).top('long')), 1)
        output = stdout.getvalue()
        # Each opening draws two frames: the current choice and the moved selection.
        self.assertEqual(output.count('LANGUAGE / 言語'), 2)
        self.assertEqual(output.count('言語 / LANGUAGE'), 2)
        self.assertIn('タイムアタック 10分', output)
        self.assertIn('時間切れ！ 得点', output)
        self.assertIn('HIGH SCORES | ATTACK 10m', output)


if __name__ == '__main__':
    unittest.main()
