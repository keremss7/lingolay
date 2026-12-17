"""Application entry point:  `python -m lingolay`  or  `lingolay`."""
import ctypes
import logging
import os
import sys

from lingolay import __app_name__, __version__

_main_window = None
_instance_mutex = None


def _acquire_single_instance():
    """
    Win32 named mutex — prevents a second instance from starting (Windows only).
    Returns True if we are the first instance.
    """
    global _instance_mutex
    if sys.platform != 'win32':
        return True
    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    _instance_mutex = kernel32.CreateMutexW(None, False, 'Local\\LingolaySingleton')
    return ctypes.GetLastError() != ERROR_ALREADY_EXISTS


def _install_excepthook(logger):
    """Log uncaught exceptions and show a visible error dialog."""
    def _hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.error('Uncaught exception', exc_info=(exc_type, exc_value, exc_tb))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            from lingolay.core.paths import LOG_FILE
            from lingolay.i18n import t
            if QApplication.instance() is not None:
                QMessageBox.critical(None, f'{__app_name__} — {t("Unexpected error")}',
                                     f'{exc_type.__name__}: {exc_value}\n\n{t("Details were written to the log file:")}\n{LOG_FILE}')
        except Exception:
            pass

    sys.excepthook = _hook


def _print(text):
    # Windowed (PyInstaller) builds have no console: sys.stdout may be None
    if sys.stdout is not None:
        print(text, flush=True)


def _run_cli(argv):
    """
    Headless commands. Returns an exit code, or None to start the GUI.

      lingolay --version
      lingolay --list-models
      lingolay --download fast            (fast | quality | voice:<lang> | <voice id>)
    """
    import argparse
    parser = argparse.ArgumentParser(prog='lingolay', description=f'{__app_name__} — real-time offline screen translator')
    parser.add_argument('--version', action='store_true', help='print version and exit')
    parser.add_argument('--selftest', action='store_true', help='check that all components load (used by CI on the packaged app)')
    parser.add_argument('--list-models', action='store_true', help='list downloadable models/voices and their status')
    parser.add_argument('--download', nargs='+', metavar='MODEL', help='download models: fast, quality, voice:<lang> (e.g. voice:tr)')
    parser.add_argument('--listen-test', nargs='?', const=15, type=int, metavar='SECONDS',
                        help='listen to system audio (without Lingolay) and report level and speaker gender')
    args, _qt_args = parser.parse_known_args(argv)
    if args.version:
        _print(f'{__app_name__} {__version__}')
        return 0
    if args.selftest:
        return _selftest()
    if args.listen_test:
        return _listen_test(args.listen_test)
    if not (args.list_models or args.download):
        return None

    from lingolay.core.paths import ensure_dirs
    from lingolay.models.manager import get_model_manager
    from lingolay.models.manifest import ALL_ASSETS, get_model, voice_for_language
    ensure_dirs()
    mgr = get_model_manager()
    if args.list_models:
        for mid, info in ALL_ASSETS.items():
            state = 'installed' if mgr.is_installed(mid) else '-'
            _print(f'{mid:<32} {info.approx_size_mb:>6} MB  {state:<9}  {info.license}')
        return 0

    exit_code = 0
    for name in args.download:
        model_id = voice_for_language(name.split(':', 1)[1]) if name.startswith('voice:') else name
        try:
            info = get_model(model_id)
        except KeyError:
            _print(f'Unknown model: {name}. Run --list-models to see the options.')
            exit_code = 2
            continue
        _print(f'Downloading {model_id} (~{info.approx_size_mb} MB) from huggingface.co/{info.repo} ...')
        last = [-1]

        def progress(done, total, last=last):
            pct = int(done * 100 / total) if total else 0
            if pct != last[0] and pct % 5 == 0:
                last[0] = pct
                _print(f'  {pct:3d}%  {done / 1048576:,.0f} / {total / 1048576:,.0f} MB')
        try:
            path = mgr.download(model_id, progress_cb=progress)
            if model_id in ('fast', 'quality'):
                mgr.set_active_model(model_id)
            _print(f'  ✓ installed at {path}')
        except Exception as e:
            _print(f'  ✗ failed: {e}')
            exit_code = 1
    return exit_code


def _listen_test(seconds):
    """Capture system audio (excluding Lingolay) and report level and detected speaker gender per second."""
    import time

    import numpy as np

    from lingolay.core.paths import LOG_FILE
    from lingolay.models.manager import get_model_manager
    from lingolay.tts.game_audio import GameAudioCapture, is_supported

    report_path = LOG_FILE.parent / 'listen-test.txt'
    lines = [f'Lingolay {__version__} listen test ({seconds} s). Play a game or video with people talking.', '']

    def finish(code):
        report = '\n'.join(lines)
        _print(report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report + '\n', encoding='utf-8')
        if sys.platform == 'win32' and getattr(sys, 'frozen', False):
            os.startfile(report_path)  # windowed build has no console
        return code

    if not is_supported():
        lines.append('FAIL  Windows 10 version 2004 or later is required.')
        return finish(1)
    detector = None
    manager = get_model_manager()
    try:
        if not manager.is_installed('gender'):
            lines.append('Downloading the speaker gender model (~59 MB)...')
            manager.download('gender')
        from lingolay.tts.speaker_gender import SpeakerGenderDetector
        detector = SpeakerGenderDetector(manager.get_model_path('gender') / 'gender_ecapa.onnx')
    except Exception as e:
        lines.append(f'WARN  Gender model unavailable: {e}')
    capture = GameAudioCapture()
    if not capture.start():
        lines.append(f'FAIL  Audio capture could not start: {capture.error}')
        return finish(1)
    lines.append('OK    Audio capture started')
    try:
        for second in range(1, seconds + 1):
            time.sleep(1.0)
            if capture.error:
                lines.append(f'FAIL  Capture stopped: {capture.error}')
                return finish(1)
            last = capture.recent(1.0)
            level = 20 * np.log10(float(np.sqrt(np.mean(last ** 2))) + 1e-9) if len(last) else -180
            verdict = ''
            if detector is not None:
                start = time.perf_counter()
                gender, confidence = detector.classify(capture.recent(2.0))
                verdict = f'  speaker: {gender or "not sure"} ({confidence:.2f}, {(time.perf_counter() - start) * 1000:.0f} ms)'
            lines.append(f'{second:3d}s  level {level:6.1f} dB{verdict}')
    finally:
        capture.stop()
    lines += ['', 'Tip: -60 dB or lower means silence. Lingolay\'s own dubbing is never captured.']
    return finish(0)


def _selftest():
    """Import every component and report availability. Exit 1 if a required one is missing."""
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    results = []

    def check(name, fn, required=True):
        try:
            ok, detail = fn()
        except Exception as e:  # pragma: no cover - diagnostic path
            ok, detail = False, f'{type(e).__name__}: {e}'
        results.append((name, ok, required, detail))

    def gui():
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from lingolay.ui.main_window import MainWindow
        w = MainWindow()
        w._hotkeys.stop()
        w.close()
        app.processEvents()
        return True, 'main window built'

    def ct2():
        from lingolay.translation import nllb
        return nllb.CT2_AVAILABLE and nllb.TOKENIZERS_AVAILABLE, nllb.CT2_IMPORT_ERROR or nllb.TOKENIZERS_IMPORT_ERROR or 'ok'

    def win_ocr():
        from lingolay.ocr.windows_ocr import WINDOWS_OCR_AVAILABLE, WINDOWS_OCR_IMPORT_ERROR, WindowsOCR
        if not WINDOWS_OCR_AVAILABLE:
            return False, WINDOWS_OCR_IMPORT_ERROR
        import numpy as np
        engine = WindowsOCR('en-US')
        engine.recognize(np.full((40, 200, 3), 255, dtype=np.uint8))
        return engine.is_available(), 'engine created'

    def capture():
        from lingolay.capture import screen
        return screen._DXCAM_AVAILABLE or screen._MSS_AVAILABLE, f'dxcam={screen._DXCAM_AVAILABLE} mss={screen._MSS_AVAILABLE}'

    def tts():
        from lingolay.tts import fast_dubbing, piper_engine
        return piper_engine.PIPER_AVAILABLE and fast_dubbing.PYGAME_AVAILABLE, piper_engine.PIPER_IMPORT_ERROR or 'ok'

    def speech_data():
        # Really phonemize: importing piper succeeds even when its espeak-ng data was not bundled
        from piper.phonemize_espeak import EspeakPhonemizer
        phonemizer = EspeakPhonemizer()
        empty = [v for v in ('en-us', 'tr', 'ru') if not any(phonemizer.phonemize(v, '1'))]
        return not empty, f'no phonemes for {empty}' if empty else 'ok'

    def japanese_voice():
        # Piper's Japanese voice needs pyopenjtalk and its bundled dictionary
        from piper.phonemize_japanese import JapanesePhonemizer

        from lingolay.tts.piper_engine import use_openjtalk_dictionary_only
        use_openjtalk_dictionary_only()
        phonemes = JapanesePhonemizer().phonemize('こんにちは')
        return bool(phonemes and phonemes[0]), 'ok'

    def voice_transform():
        from lingolay.tts import voice_transform as vt
        return vt.PARSELMOUTH_AVAILABLE, 'ok' if vt.PARSELMOUTH_AVAILABLE else 'praat-parselmouth is not installed'

    def system_audio():
        import time

        from lingolay.tts.game_audio import GameAudioCapture
        capture = GameAudioCapture()
        ok = capture.start()
        time.sleep(0.5)
        detail = f'capturing ({len(capture.recent(0.5))} samples in 0.5 s)' if ok else capture.error
        capture.stop()
        return ok, detail

    def ducking():
        from lingolay.tts import ducking as d
        return d.PYCAW_AVAILABLE, d.PYCAW_IMPORT_ERROR or 'ok'

    def locales():
        from lingolay.i18n import available_languages
        langs = available_languages()
        return 'tr' in langs, ', '.join(langs)

    check('GUI (PySide6)', gui)
    check('CTranslate2 + tokenizers', ct2)
    check('Screen capture', capture)
    check('Locales', locales)
    check('Windows OCR', win_ocr, required=sys.platform == 'win32')
    check('Audio ducking (pycaw)', ducking, required=False)
    check('Dubbing (piper + pygame)', tts, required=False)
    check('Speech data (espeak-ng)', speech_data, required=sys.platform == 'win32')
    check('Japanese voice (pyopenjtalk)', japanese_voice, required=sys.platform == 'win32')
    check('Voice transform (parselmouth)', voice_transform, required=False)
    check('System audio capture', system_audio, required=False)
    failed = False
    lines = []
    for name, ok, required, detail in results:
        lines.append(f"{'OK  ' if ok else ('FAIL' if required else 'WARN')}  {name:<28} {detail}")
        failed |= required and not ok
    report = '\n'.join(lines)
    _print(report)
    # Windowed builds have no stdout — optionally write the report to a file
    report_path = os.environ.get('LINGOLAY_SELFTEST_REPORT')
    if report_path:
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(report + '\n')
    return 1 if failed else 0


def main(argv=None):
    code = _run_cli(sys.argv[1:] if argv is None else argv)
    if code is not None:
        sys.exit(code)

    from lingolay.core.logging_setup import init_logging
    init_logging(dev_mode=bool(os.environ.get('LINGOLAY_DEV')))
    logger = logging.getLogger(__name__)
    logger.info('=' * 60)
    logger.info('%s %s starting (Python %s, %s)', __app_name__, __version__, sys.version.split()[0], sys.platform)
    logger.info('=' * 60)
    _install_excepthook(logger)

    from lingolay.core.paths import ensure_dirs
    ensure_dirs()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance()
    created_app = app is None
    if created_app:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(sys.argv)
        app.setApplicationName(__app_name__)
        app.setApplicationVersion(__version__)

    from lingolay.core.config import get_settings
    from lingolay.i18n import set_language, t
    set_language(get_settings().ui_language)

    if not _acquire_single_instance():
        logger.warning('[Bootstrap] Another instance is already running — exiting')
        QMessageBox.information(None, __app_name__, t('Lingolay is already running.'))
        sys.exit(0)

    from lingolay.ui.main_window import _asset_path
    icon_path = _asset_path('icon.png')
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    from lingolay.models.manager import get_model_manager
    from lingolay.ui.setup_wizard import should_show_wizard
    _auto_configure_model(get_model_manager(), logger)
    need_wizard = should_show_wizard()
    logger.info('[Bootstrap] model_installed=%s need_wizard=%s', get_model_manager().any_model_installed(), need_wizard)

    if need_wizard:
        from lingolay.ui.setup_wizard import SetupWizard
        wizard = SetupWizard()
        wizard.exec()  # modal; skip / launch / close all continue to the main window
    _show_main_window()

    if created_app:
        sys.exit(app.exec())


def _auto_configure_model(model_mgr, logger):
    """If a model is installed but settings point to a missing path, fix the setting automatically."""
    from lingolay.core.config import get_settings
    s = get_settings()
    if s.translation_engine == 'deepl':
        return
    if (s.get_nllb_model_path() / 'model.bin').exists():
        return
    preferred = 'quality' if s.translation_engine == 'nllb_quality' else 'fast'
    for model_id in (preferred, 'fast', 'quality'):
        if model_mgr.is_installed(model_id):
            model_mgr.set_active_model(model_id)
            logger.info('[Bootstrap] Auto-configured model: %s', model_id)
            return
    logger.info('[Bootstrap] No installed translation model found')


def _show_main_window():
    """
    Create and show the MainWindow. If construction fails, tear down child components such as
    the overlay and hotkeys (otherwise a lone overlay would stay on screen) and re-raise.
    """
    global _main_window
    logger = logging.getLogger(__name__)
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from lingolay.ui.main_window import MainWindow
    win = None
    try:
        win = MainWindow()
        _main_window = win
        screens = QApplication.screens()
        if screens:
            avail = QApplication.primaryScreen().availableGeometry()
            win.move(avail.center() - win.rect().center())
        win.show()
        win.setWindowState((win.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        win.raise_()
        win.activateWindow()
        logger.info('[Bootstrap] MainWindow shown')
    except Exception as e:
        logger.exception('[Bootstrap] MainWindow init failed: %s', e)
        if win:
            ov = getattr(win, '_overlay', None)
            if ov:
                ov.close()
                ov.deleteLater()
            hk = getattr(win, '_hotkeys', None)
            if hk:
                hk.stop()
        raise


if __name__ == '__main__':
    main()
