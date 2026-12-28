"""i18n 与设备导入注册表测试。"""
from sleepscope.i18n import get_language, set_language, tr
from sleepscope.io.devices import DEVICE_IMPORTERS, implemented_devices, is_implemented


def test_default_language_is_english():
    assert get_language() == "en"
    assert tr("Open") == "Open"


def test_set_language_switches_translation():
    set_language("zh")
    try:
        assert tr("Open") == "打开"
    finally:
        set_language("en")  # 不影响其他测试


def test_save_and_load_language(tmp_path):
    from sleepscope.i18n import load_saved_language, save_language

    cfg = str(tmp_path / "settings.json")
    try:
        save_language("zh", settings_path=cfg)
        set_language("en")
        assert load_saved_language(settings_path=cfg) == "zh"
        assert get_language() == "zh"
        save_language("en", settings_path=cfg)
        set_language("zh")
        assert load_saved_language(settings_path=cfg) == "en"
    finally:
        set_language("en")


def test_missing_key_falls_back_to_key_text_not_blank():
    assert tr("Some key nobody translated") == "Some key nobody translated"


def test_tr_formats_placeholders():
    set_language("en")
    assert tr("Opened Nox recording: {n} channels, {m} Nox-scored events (set as reference scoring)",
              n=3, m=7) == "Opened Nox recording: 3 channels, 7 Nox-scored events (set as reference scoring)"


def test_device_registry_has_all_vendors():
    assert set(DEVICE_IMPORTERS) == {"sleepscreen", "nox", "compumedics", "philips", "somnomedics", "embla"}


def test_implemented_external_devices():
    for vendor in ("sleepscreen", "nox", "compumedics", "philips"):
        assert is_implemented(vendor) is True
    for vendor in ("somnomedics", "embla"):
        assert is_implemented(vendor) is False
    assert list(implemented_devices()) == ["sleepscreen", "nox", "compumedics", "philips"]
