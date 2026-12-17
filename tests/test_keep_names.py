"""Names the user lists stay untranslated (issue #1: the RDR2 character Dutch became "Holandês")."""
import pytest

from lingolay.translation.base import TranslationResult
from lingolay.translation.names import KeepNamesTranslator, hide_names, parse_names, restore_names


class _Engine:
    is_ready = True

    def __init__(self, answers=None):
        self.answers, self.seen = answers or {}, []

    def translate(self, text):
        self.seen.append(text)
        return TranslationResult(text=self.answers.get(text, text))


class _BatchEngine(_Engine):
    def translate_many(self, texts):
        return [self.translate(text).text for text in texts]


def test_parse_names():
    assert parse_names(' Dutch, Arthur Morgan,, Dutch;Arthur\n') == ['Arthur Morgan', 'Arthur', 'Dutch']
    assert parse_names('') == parse_names(None) == []


def test_name_survives_translation():
    engine = _Engine({'I trust X1 with my life.': "Hayatımla X1'e güveniyorum."})
    translator = KeepNamesTranslator(engine, lambda: 'Dutch')
    assert translator.translate('I trust Dutch with my life.').text == "Hayatımla Dutch'e güveniyorum."


def test_without_names_the_engine_gets_the_original_text():
    engine = _BatchEngine()
    translator = KeepNamesTranslator(engine, lambda: '')
    translator.translate('  Dutch, X1 and X2!')
    translator.translate_many(['Dutch'])
    assert engine.seen == ['  Dutch, X1 and X2!', 'Dutch']
    assert translator.is_ready


def test_only_whole_words_and_capital_labels():
    hidden, found = hide_names("ROSE: The rose and Roses for Rose's Rosewood", ['Rose'])
    assert hidden == "X1: The rose and Roses for X2's Rosewood"
    assert restore_names(hidden, found).startswith('ROSE:')
    assert hide_names('アーサーは今どこ?', ['アーサー'])[0] == 'X1は今どこ?'


def test_codes_already_in_the_text_are_left_alone():
    hidden, found = hide_names('Dutch, take the X1 rifle.', ['Dutch'])
    assert hidden == 'X2, take the X1 rifle.'
    assert restore_names(hidden, found) == 'Dutch, take the X1 rifle.'


def test_dash_before_a_name_is_not_a_stutter():
    assert hide_names('-Dutch, run!', ['Dutch'])[0] == '- X1, run!'


@pytest.mark.parametrize('spelled', ['X1', 'x1', 'Х1', 'X 1', 'إكس 1', 'ایکس ۱', 'एक्स 1', 'এক্স-১', '엑스1', 'เอ็กซ์ 1'])
def test_codes_spelled_in_other_scripts(spelled):
    assert restore_names(f'({spelled})!', {1: 'Dutch'}) == '(Dutch)!'


def test_code_that_lost_its_number():
    assert restore_names('أنا أثق بـ (إكس) بحياتي', {1: 'Dutch'}) == 'أنا أثق بـ (Dutch) بحياتي'
    assert restore_names('X and Y', {1: 'Dutch', 2: 'Arthur'}) == 'X and Y'  # unclear which one: leave it


def test_a_lone_name_is_not_sent_to_the_engine():
    engine = _BatchEngine()
    translator = KeepNamesTranslator(engine, lambda: 'Dutch, Arthur')
    assert translator.translate('Dutch!').text == 'Dutch!'
    assert engine.seen == []
    assert translator.translate_many(['Arthur', 'Hello Dutch']) == ['Arthur', 'Hello Dutch']


def test_translate_many_only_when_the_engine_has_it():
    assert getattr(KeepNamesTranslator(_Engine(), lambda: ''), 'translate_many', None) is None


def test_names_are_saved_from_the_real_window(qtbot, monkeypatch):
    from lingolay.core.config import get_settings
    from lingolay.ui import main_window
    settings = get_settings()
    monkeypatch.setattr(settings, 'keep_names', '')
    saved = []
    monkeypatch.setattr(main_window, 'save_settings', lambda: saved.append(settings.keep_names))
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    reloads = []
    monkeypatch.setattr(window._pipeline, 'reload_translator', lambda: reloads.append(1))
    window._edit_keep_names.setText(' Dutch, Arthur ')
    window._apply_languages()
    assert saved == ['Dutch, Arthur'] and reloads == []
